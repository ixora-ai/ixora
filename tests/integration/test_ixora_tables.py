"""``db.tables.ensure_ixora_tables`` upgrades an existing ``ixora`` schema in place.

Here the test database is put back into the shape an older build left it in —
none of the principals' sign-in columns, the ``access_tokens`` table sign-in
keys replaced, toolkits with a ``shared`` flag and one name per instance
instead of scopes, untyped connections, and profile-slot bindings with default
connections — with rows in it and no stored fingerprint, and boot's call must
bring it current without losing them.
The gate and the sync themselves are covered in ``test_schema_sync.py``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import inspect, insert, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from db.tables import (
    agent_sources,
    connections,
    ensure_ixora_tables,
    model_providers,
    principals,
    toolkits,
    vault_secrets,
)
from tests.integration.conftest import add_principal


def _columns(engine: Engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table, schema="ixora")}


@pytest.fixture
def older_schema(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """The ``ixora`` tables as a sandbox created them before the late columns,
    holding one principal's connection."""
    owner, secret, connection = uuid4(), uuid4(), uuid4()
    with test_engine.begin() as tx:
        add_principal(tx, owner, "adam", "member")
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
                port=8076,
                user_profile="ADAM",
                options={"access": "read call"},
                tls_fingerprint="sha256:" + "a" * 64,
                password_secret_id=secret,
            )
        )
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
    ensure_ixora_tables(older_schema)
    ensure_ixora_tables(older_schema)  # idempotent

    assert {"password_hash", "activated_at", "created_by"} <= _columns(
        older_schema, "principals"
    )
    assert "via" in _columns(older_schema, "vault_audit")
    assert not inspect(older_schema).has_table("access_tokens", schema="ixora")
    assert inspect(older_schema).has_table("sign_in_keys", schema="ixora")
    with older_schema.connect() as db:
        assert db.execute(select(connections.c.name)).scalars().all() == [
            "adam@acmedev"
        ]


@pytest.fixture
def unscoped_toolkits(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """``ixora.toolkits`` as the first toolkits build created it: a ``shared``
    flag and a name unique on the instance; alice's toolkit and a shared one
    an admin added."""
    alice, admin = uuid4(), uuid4()
    with test_engine.begin() as tx:
        add_principal(tx, alice, "alice", "member")
        add_principal(tx, admin, "admin", "admin")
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


# ---------------------------------------------------------------------------
# typed connections (SYNC_STEPS 3): main's shape, phase 1's shape, synced
# ---------------------------------------------------------------------------


def _untyped_connections(tx: Connection) -> None:
    """``ixora.connections`` as main left it: IBM i columns required, one
    name per owner, no type, scope, access, config or secret ids."""
    for column in ("type", "scope", "access", "config", "secret_ids"):
        # Drops the checks and the per-scope name indexes with them.
        tx.execute(text(f"ALTER TABLE ixora.connections DROP COLUMN {column}"))
    for column in ("host", "port", "user_profile", "tls_fingerprint"):
        tx.execute(
            text(f"ALTER TABLE ixora.connections ALTER COLUMN {column} SET NOT NULL")
        )
    tx.execute(
        text(
            "ALTER TABLE ixora.connections "
            "ALTER COLUMN password_secret_id SET NOT NULL, "
            "ALTER COLUMN port SET DEFAULT 8076, "
            "ALTER COLUMN options DROP DEFAULT, "
            "ADD CONSTRAINT connections_owner_name_key UNIQUE (owner_id, name)"
        )
    )


def _ibmi_row(tx: Connection, owner: object, name: str, access: str) -> object:
    secret, connection = uuid4(), uuid4()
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
        text(
            "INSERT INTO ixora.connections (id, owner_id, name, host, port, "
            "user_profile, options, tls_fingerprint, password_secret_id) "
            "VALUES (:id, :owner, :name, 'acmedev.example.com', 8076, 'DEVUSER', "
            "CAST(:options AS jsonb), :pin, :secret)"
        ),
        {
            "id": connection,
            "owner": owner,
            "name": name,
            "options": f'{{"access": "{access}"}}',
            "pin": "sha256:" + "a" * 64,
            "secret": secret,
        },
    )
    return connection


def _bindings(tx: Connection, rows: list[tuple[str, str, object]]) -> None:
    """``ixora.agent_bindings`` and the default connection, as main and phase
    1 left them, holding ``rows`` (agent, slot, connection); the first
    connection bound is its owner's default."""
    tx.execute(
        text(
            "CREATE TABLE ixora.agent_bindings ("
            "agent_id text NOT NULL, slot text NOT NULL, "
            "connection_id uuid NOT NULL REFERENCES ixora.connections (id), "
            "bound_by uuid REFERENCES ixora.principals (id), surface text, "
            "allow_override boolean NOT NULL DEFAULT false, "
            "created_at timestamptz NOT NULL DEFAULT now(), "
            "PRIMARY KEY (agent_id, slot))"
        )
    )
    tx.execute(
        text(
            "ALTER TABLE ixora.connections "
            "ADD COLUMN is_default boolean NOT NULL DEFAULT false"
        )
    )
    tx.execute(
        text(
            "CREATE UNIQUE INDEX connections_owner_default_key "
            "ON ixora.connections (owner_id) WHERE is_default"
        )
    )
    for agent_id, slot, connection in rows:
        tx.execute(
            text(
                "INSERT INTO ixora.agent_bindings (agent_id, slot, connection_id) "
                "VALUES (:agent, :slot, :connection)"
            ),
            {"agent": agent_id, "slot": slot, "connection": connection},
        )
    if rows:
        tx.execute(
            text("UPDATE ixora.connections SET is_default = true WHERE id = :id"),
            {"id": rows[0][2]},
        )


def _assert_bindings_dropped(
    engine: Engine, caplog: pytest.LogCaptureFixture, lines: list[str]
) -> None:
    """The bindings step ran: one log line per binding, no table, no column,
    no index."""
    dropped = [
        r.getMessage() for r in caplog.records if "binding dropped" in r.getMessage()
    ]
    assert dropped == lines
    inspector = inspect(engine)
    assert not inspector.has_table("agent_bindings", schema="ixora")
    assert "is_default" not in _columns(engine, "connections")
    assert "connections_owner_default_key" not in {
        i["name"] for i in inspector.get_indexes("connections", schema="ixora")
    }


@pytest.fixture
def main_schema(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """main's ``ixora`` schema: untyped connections, no ``agent_sources``,
    and profile-slot bindings; devuser holds a read-call and an all
    connection, and agent order-holds is bound to both."""
    owner = uuid4()
    with test_engine.begin() as tx:
        tx.execute(text("DROP TABLE ixora.agent_sources"))
        tx.execute(text("ALTER TABLE ixora.connections DROP COLUMN agent_id"))
        tx.execute(text("ALTER TABLE ixora.connections DROP COLUMN agent_source"))
        _untyped_connections(tx)
        add_principal(tx, owner, "devuser", "member")
        read = _ibmi_row(tx, owner, "devuser@acmedev", "read call")
        ops = _ibmi_row(tx, owner, "ops@acmedev", "all")
        _bindings(
            tx, [("order-holds", "inspect", read), ("order-holds", "release", ops)]
        )
        tx.execute(text("DELETE FROM ixora.schema_version"))
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)


def test_main_connections_become_typed_ibmi_connections(
    main_schema: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="db.tables"):
        ensure_ixora_tables(main_schema)
        ensure_ixora_tables(main_schema)  # idempotent

    with main_schema.connect() as db:
        rows = db.execute(
            select(
                connections.c.name,
                connections.c.type,
                connections.c.scope,
                connections.c.access,
                connections.c.config,
                connections.c.agent_id,
            ).order_by(connections.c.name)
        ).all()
    assert [tuple(r) for r in rows] == [
        ("devuser@acmedev", "ibmi", "personal", "read_only", {}, None),
        ("ops@acmedev", "ibmi", "personal", "read_write", {}, None),
    ]
    inspector = inspect(main_schema)
    assert inspector.has_table("agent_sources", schema="ixora")
    assert "connections_owner_name_key" not in {
        u["name"] for u in inspector.get_unique_constraints("connections", "ixora")
    }
    assert {"connections_personal_name_key", "connections_instance_name_key"} <= {
        i["name"] for i in inspector.get_indexes("connections", schema="ixora")
    }
    _assert_bindings_dropped(
        main_schema,
        caplog,
        [
            "binding dropped: agent order-holds slot inspect was bound to "
            "devuser/devuser@acmedev",
            "binding dropped: agent order-holds slot release was bound to "
            "devuser/ops@acmedev",
        ],
    )


def test_dropped_bindings_are_logged_only_once_the_sync_commits(
    main_schema: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--check names the bindings it would drop and logs nothing; a sync that
    rolls back logs no binding as dropped and keeps the table."""
    import db.tables as tables_mod
    from db.tables import ixora_schema_drift

    with caplog.at_level(logging.WARNING, logger="db.tables"):
        drift = "\n".join(ixora_schema_drift(main_schema))
        assert (
            "-- would drop binding: agent order-holds slot inspect was bound to "
            "devuser/devuser@acmedev"
        ) in drift
        plan = tables_mod._plan
        # Undone here: main_schema's teardown syncs with the real plan.
        with monkeypatch.context() as patch:
            patch.setattr(
                tables_mod,
                "_plan",
                lambda conn, full: [
                    *plan(conn, full=full),
                    ("boom", [text("SELECT 1/0")]),
                ],
            )
            with pytest.raises(Exception, match="division by zero"):
                ensure_ixora_tables(main_schema)
    assert not [r for r in caplog.records if "binding" in r.getMessage()]
    assert inspect(main_schema).has_table("agent_bindings", schema="ixora")


@pytest.fixture
def phase1_schema(test_engine: Engine, db_conn: Connection) -> Iterator[Engine]:
    """phase 1's ``ixora`` schema: untyped connections with managed columns,
    and ``agent_sources`` holding each source's document and secret ids.
    devuser applied agent sales: a Postgres source with no connection yet,
    and an ibmi source on its managed connection; agent orphan's applier is
    gone. Agent sales's v2 slot fin is bound to the managed connection."""
    owner, secret = uuid4(), uuid4()
    with test_engine.begin() as tx:
        tx.execute(text("DELETE FROM ixora.agent_sources"))
        tx.execute(
            text(
                "ALTER TABLE ixora.connections "
                "RENAME COLUMN agent_id TO managed_agent_id"
            )
        )
        tx.execute(
            text(
                "ALTER TABLE ixora.connections "
                "RENAME COLUMN agent_source TO managed_source"
            )
        )
        _untyped_connections(tx)
        tx.execute(
            text(
                "ALTER TABLE ixora.agent_sources DROP COLUMN access, "
                "ADD COLUMN config jsonb NOT NULL, "
                "ADD COLUMN secret_ids jsonb NOT NULL DEFAULT '{}'::jsonb, "
                "ALTER COLUMN connection_id DROP NOT NULL, "
                "DROP CONSTRAINT agent_sources_connection_id_fkey, "
                "ADD CONSTRAINT agent_sources_connection_id_fkey FOREIGN KEY "
                "(connection_id) REFERENCES ixora.connections (id) "
                "ON DELETE SET NULL"
            )
        )
        add_principal(tx, owner, "devuser", "member")
        managed = _ibmi_row(tx, owner, "sales.fin", "read call")
        tx.execute(
            text(
                "UPDATE ixora.connections SET managed_agent_id = 'sales', "
                "managed_source = 'fin' WHERE id = :id"
            ),
            {"id": managed},
        )
        _bindings(tx, [("sales", "fin", managed)])
        tx.execute(
            insert(vault_secrets).values(
                id=secret,
                owner_id=owner,
                kind="agent.source.secret",
                name="sales/SHOP_PASSWORD",
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
        rows = [
            (
                "sales",
                "shop",
                "postgres",
                None,
                owner,
                {
                    "type": "postgres",
                    "host": "db.acmedev.example.com",
                    "password": "${SHOP_PASSWORD}",
                    "access": "read_write",
                },
                {"SHOP_PASSWORD": str(secret)},
            ),
            (
                "sales",
                "fin",
                "ibmi",
                managed,
                owner,
                {"type": "ibmi", "host": "acmedev.example.com", "user": "devuser"},
                {},
            ),
            ("orphan", "shop", "postgres", None, None, {"type": "postgres"}, {}),
        ]
        for agent, source, type_, connection, by, config, secret_ids in rows:
            tx.execute(
                text(
                    "INSERT INTO ixora.agent_sources (agent_id, source, type, "
                    "connection_id, applied_by, config, secret_ids) VALUES "
                    "(:agent, :source, :type, :connection, :by, "
                    "CAST(:config AS jsonb), CAST(:secret_ids AS jsonb))"
                ),
                {
                    "agent": agent,
                    "source": source,
                    "type": type_,
                    "connection": connection,
                    "by": by,
                    "config": json.dumps(config),
                    "secret_ids": json.dumps(secret_ids),
                },
            )
        tx.execute(text("DELETE FROM ixora.schema_version"))
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)


def test_phase1_source_documents_move_onto_connections(
    phase1_schema: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="db.tables"):
        ensure_ixora_tables(phase1_schema)
        ensure_ixora_tables(phase1_schema)  # idempotent

    with phase1_schema.connect() as db:
        owned = {
            r.agent_source: r
            for r in db.execute(
                select(connections).where(connections.c.agent_id == "sales")
            )
        }
        sources = db.execute(
            select(
                agent_sources.c.agent_id,
                agent_sources.c.source,
                agent_sources.c.connection_id,
                agent_sources.c.access,
            ).order_by(agent_sources.c.source)
        ).all()
        restrict = db.scalar(
            text(
                "SELECT confdeltype FROM pg_constraint "
                "WHERE conname = 'agent_sources_connection_id_fkey'"
            )
        )
    shop, fin = owned["shop"], owned["fin"]
    assert (shop.type, shop.scope, shop.name, shop.access) == (
        "postgres",
        "personal",
        "sales.shop",
        "read_write",
    )
    assert shop.config == {
        "host": "db.acmedev.example.com",
        "password": "${SHOP_PASSWORD}",
    }
    assert set(shop.secret_ids) == {"SHOP_PASSWORD"}
    assert (fin.type, fin.access) == ("ibmi", "read_only")
    assert fin.config == {"host": "acmedev.example.com", "user": "devuser"}
    # orphan had no applier: its row is deleted, its agent needs an apply.
    assert [tuple(r) for r in sources] == [
        ("sales", "fin", fin.id, "read_only"),
        ("sales", "shop", shop.id, "read_write"),
    ]
    assert restrict == "r"
    columns = _columns(phase1_schema, "agent_sources")
    assert not {"config", "secret_ids"} & columns
    assert not {"managed_agent_id", "managed_source"} & _columns(
        phase1_schema, "connections"
    )
    _assert_bindings_dropped(
        phase1_schema,
        caplog,
        ["binding dropped: agent sales slot fin was bound to devuser/sales.fin"],
    )


def test_a_synced_schema_plans_no_step(
    test_engine: Engine, db_conn: Connection
) -> None:
    from db.tables import _plan

    ensure_ixora_tables(test_engine)
    with test_engine.connect() as db:
        assert _plan(db, full=False) == []
    # Nothing is left for the bindings step either.
    assert not inspect(test_engine).has_table("agent_bindings", schema="ixora")
    assert "is_default" not in _columns(test_engine, "connections")
