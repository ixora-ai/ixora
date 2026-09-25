"""``db.tables.ensure_ixora_tables`` upgrades an existing ``ixora`` schema in place.

Here the test database is put back into the shape an older build left it in —
no ``agent_bindings.surface`` or ``allow_override``, no
``connections.is_default``, none of the principals' sign-in columns, the
``access_tokens`` table sign-in keys replaced, and toolkits with a ``shared``
flag and one name per instance instead of scopes — with rows in it and no
stored fingerprint, and boot's call must bring it current without losing them.
The gate and the sync themselves are covered in ``test_schema_sync.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import inspect, insert, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from db.tables import (
    agent_bindings,
    connections,
    ensure_ixora_tables,
    model_providers,
    principals,
    toolkits,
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
        tx.execute(text("ALTER TABLE ixora.agent_bindings DROP COLUMN allow_override"))
        # Drops the partial unique index on it too.
        tx.execute(text("ALTER TABLE ixora.connections DROP COLUMN is_default"))
        for column in ("password_hash", "activated_at", "created_by"):
            tx.execute(text(f"ALTER TABLE ixora.principals DROP COLUMN {column}"))
        tx.execute(text("ALTER TABLE ixora.vault_audit DROP COLUMN via"))
        # The table sign-in keys replaced.
        tx.execute(text("CREATE TABLE ixora.access_tokens (id uuid PRIMARY KEY)"))
        tx.execute(text("DELETE FROM ixora.schema_version"))  # an older build's
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)  # never leave the shared schema behind


def test_late_columns_are_added_in_place(older_schema: Engine) -> None:
    assert "is_default" not in _columns(older_schema, "connections")
    assert "surface" not in _columns(older_schema, "agent_bindings")
    assert "allow_override" not in _columns(older_schema, "agent_bindings")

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
            select(
                agent_bindings.c.slot,
                agent_bindings.c.surface,
                agent_bindings.c.allow_override,
            )
        ).all() == [("inspect", None, False)]
    [index] = [
        i
        for i in inspect(older_schema).get_indexes("connections", schema="ixora")
        if i["name"] == "connections_owner_default_key"
    ]
    assert (index["column_names"], index["unique"]) == (["owner_id"], True)
    assert "is_default" in str(index["dialect_options"]["postgresql_where"])


@pytest.fixture
def unscoped_toolkits(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """``ixora.toolkits`` as the first toolkits build created it: a ``shared``
    flag and a name unique on the instance; alice's toolkit and a shared one
    an admin added."""
    alice, admin = uuid4(), uuid4()
    with test_engine.begin() as tx:
        tx.execute(insert(principals).values(id=alice, name="alice", role="member"))
        tx.execute(insert(principals).values(id=admin, name="admin", role="admin"))
        # Drops the partial unique indexes and the check with it.
        tx.execute(text("ALTER TABLE ixora.toolkits DROP COLUMN scope"))
        tx.execute(
            text(
                "ALTER TABLE ixora.toolkits "
                "ADD COLUMN shared BOOLEAN NOT NULL DEFAULT false, "
                "ADD CONSTRAINT toolkits_name_key UNIQUE (name)"
            )
        )
        for name, owner, shared in (("github", alice, False), ("wiki", admin, True)):
            tx.execute(
                text(
                    "INSERT INTO ixora.toolkits (id, name, owner_id, url, shared) "
                    "VALUES (:id, :name, :owner, :url, :shared)"
                ),
                {
                    "id": uuid4(),
                    "name": name,
                    "owner": owner,
                    "url": f"https://{name}.acmedev.example.com/mcp",
                    "shared": shared,
                },
            )
        tx.execute(text("DELETE FROM ixora.schema_version"))  # an older build's
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)  # never leave the shared schema behind


def test_toolkits_move_to_scopes(unscoped_toolkits: Engine) -> None:
    ensure_ixora_tables(unscoped_toolkits)
    ensure_ixora_tables(unscoped_toolkits)  # idempotent

    columns = _columns(unscoped_toolkits, "toolkits")
    assert "scope" in columns and "shared" not in columns
    with unscoped_toolkits.connect() as db:
        rows = db.execute(
            select(toolkits.c.name, toolkits.c.scope, principals.c.name)
            .join(principals, toolkits.c.owner_id == principals.c.id)
            .order_by(toolkits.c.name)
        ).all()
    # A shared toolkit is an instance one; owner_id keeps who added it.
    assert [tuple(r) for r in rows] == [
        ("github", "personal", "alice"),
        ("wiki", "instance", "admin"),
    ]
    inspector = inspect(unscoped_toolkits)
    assert "toolkits_name_key" not in {
        c["name"] for c in inspector.get_unique_constraints("toolkits", schema="ixora")
    }
    indexes = {i["name"]: i for i in inspector.get_indexes("toolkits", schema="ixora")}
    assert indexes["toolkits_instance_name_key"]["column_names"] == ["name"]
    assert indexes["toolkits_personal_name_key"]["column_names"] == [
        "owner_id",
        "name",
    ]

    # Names are unique per scope now: alice may have her own wiki.
    with unscoped_toolkits.begin() as db:
        [alice] = db.execute(
            select(principals.c.id).where(principals.c.name == "alice")
        ).scalars()
        db.execute(
            insert(toolkits).values(
                id=uuid4(),
                name="wiki",
                scope="personal",
                owner_id=alice,
                url="https://mywiki.acmedev.example.com/mcp",
            )
        )


def test_the_model_tables_and_their_checks(
    test_engine: Engine, db_conn: Connection
) -> None:
    ensure_ixora_tables(test_engine)
    inspector = inspect(test_engine)

    assert inspector.has_table("model_providers", schema="ixora")
    assert inspector.has_table("model_catalog", schema="ixora")
    assert {
        c["name"]
        for c in inspector.get_check_constraints("model_providers", schema="ixora")
    } == {
        "model_providers_name_check",
        "model_providers_base_url_check",
        "model_providers_key_check",
    }
    assert {
        c["name"]
        for c in inspector.get_unique_constraints("model_providers", schema="ixora")
    } == {"model_providers_name_key"}
    assert inspector.get_pk_constraint("model_catalog", schema="ixora")[
        "constrained_columns"
    ] == ["model"]

    def _refused(values: dict[str, object], constraint: str) -> None:
        with pytest.raises(IntegrityError) as refused, test_engine.begin() as tx:
            tx.execute(insert(model_providers).values(id=uuid4(), **values))
        assert constraint in str(refused.value)

    _refused({"name": "Bad Name", "base_url": "http://x"}, "model_providers_name_check")
    # A built-in has no URL.
    _refused(
        {"name": "openai", "base_url": "http://x"}, "model_providers_base_url_check"
    )
    # A provider without its own URL (a built-in or custom one) needs a key.
    _refused({"name": "anthropic"}, "model_providers_key_check")
    _refused({"name": "deepseek"}, "model_providers_key_check")
    _refused({"name": "vllm-lab"}, "model_providers_key_check")
    with test_engine.begin() as tx:  # a keyless OpenAI-compatible provider is fine
        tx.execute(
            insert(model_providers).values(
                id=uuid4(), name="vllm-lab", base_url="http://gpu:8000/v1"
            )
        )
