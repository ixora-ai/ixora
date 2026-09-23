"""``db.tables.ensure_ixora_tables`` upgrades an existing ``ixora`` schema in place.

``create_all`` creates missing tables but never alters an existing one, so a
column added after a table's first release is added by an idempotent
``ALTER TABLE … ADD COLUMN IF NOT EXISTS`` (and its index by ``CREATE INDEX IF
NOT EXISTS``). Here the test database is put back into the older shape — no
``agent_bindings.surface``, no ``connections.is_default``, none of the
principals' sign-in columns, and the ``access_tokens`` table sign-in keys
replaced — with rows in it, and boot's call must bring it current without
losing them.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import inspect, insert, select, text
from sqlalchemy.engine import Connection, Engine

from db.tables import (
    agent_bindings,
    connections,
    ensure_ixora_tables,
    principals,
    vault_secrets,
)


def _columns(engine: Engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table, schema="ixora")}


@pytest.fixture
def older_schema(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """The ``ixora`` tables as a sandbox created them before the late columns,
    holding one principal's connection and a binding."""
    owner, secret, connection = uuid4(), uuid4(), uuid4()
    with test_engine.begin() as tx:
        tx.execute(insert(principals).values(id=owner, name="adam", role="member"))
        tx.execute(
            insert(vault_secrets).values(
                id=secret,
                owner_id=owner,
                kind="connection.password",
                name=str(connection),
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
        tx.execute(
            insert(connections).values(
                id=connection,
                owner_id=owner,
                name="adam@acmedev",
                host="acmedev.example.com",
                user_profile="ADAM",
                options={"access": "read call"},
                tls_fingerprint="sha256:" + "a" * 64,
                password_secret_id=secret,
            )
        )
        tx.execute(
            insert(agent_bindings).values(
                agent_id="order-holds", slot="inspect", connection_id=connection
            )
        )
        tx.execute(text("ALTER TABLE ixora.agent_bindings DROP COLUMN surface"))
        # Drops the partial unique index on it too.
        tx.execute(text("ALTER TABLE ixora.connections DROP COLUMN is_default"))
        for column in ("password_hash", "activated_at", "created_by"):
            tx.execute(text(f"ALTER TABLE ixora.principals DROP COLUMN {column}"))
        tx.execute(text("ALTER TABLE ixora.vault_audit DROP COLUMN via"))
        # The table sign-in keys replaced.
        tx.execute(text("CREATE TABLE ixora.access_tokens (id uuid PRIMARY KEY)"))
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)  # never leave the shared schema behind


def test_late_columns_are_added_in_place(older_schema: Engine) -> None:
    assert "is_default" not in _columns(older_schema, "connections")
    assert "surface" not in _columns(older_schema, "agent_bindings")

    ensure_ixora_tables(older_schema)
    ensure_ixora_tables(older_schema)  # idempotent

    assert "is_default" in _columns(older_schema, "connections")
    assert "surface" in _columns(older_schema, "agent_bindings")
    assert {"password_hash", "activated_at", "created_by"} <= _columns(
        older_schema, "principals"
    )
    assert "via" in _columns(older_schema, "vault_audit")
    assert not inspect(older_schema).has_table("access_tokens", schema="ixora")
    assert inspect(older_schema).has_table("sign_in_keys", schema="ixora")
    with older_schema.connect() as db:
        assert db.execute(
            select(connections.c.name, connections.c.is_default)
        ).all() == [("adam@acmedev", False)]
        assert db.execute(
            select(agent_bindings.c.slot, agent_bindings.c.surface)
        ).all() == [("inspect", None)]
    [index] = [
        i
        for i in inspect(older_schema).get_indexes("connections", schema="ixora")
        if i["name"] == "connections_owner_default_key"
    ]
    assert (index["column_names"], index["unique"]) == (["owner_id"], True)
    assert "is_default" in str(index["dialect_options"]["postgresql_where"])
