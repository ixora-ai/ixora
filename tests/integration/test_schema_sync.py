"""The ``ixora`` schema's boot gate and sync (``db.tables``).

A boot reads the fingerprint the last sync stored. When it is current, that one
SELECT is all; when it is stale or missing, the boot syncs under an advisory
lock, in one transaction, and stores the new fingerprint. ``python -m
db.migrate [--check]`` syncs, or prints a sync, by hand.

Each test starts from a freshly created schema and may leave it in any shape:
the fixture drops and re-creates it afterwards.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, func, insert, inspect, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from db import tables
from db.tables import (
    ensure_ixora_tables,
    model_providers,
    runtime_settings,
    schema_fingerprint,
    schema_version,
    vault_secrets,
)


def _recreate(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS ixora CASCADE"))
    ensure_ixora_tables(engine)


@pytest.fixture
def fresh_schema(test_engine: Engine) -> Iterator[Engine]:
    _recreate(test_engine)
    try:
        yield test_engine
    finally:
        _recreate(test_engine)


def _catalog(engine: Engine) -> dict[str, set[tuple[Any, ...]]]:
    """The schema as Postgres has it: columns (not their order), indexes, and
    every constraint's definition."""
    queries = {
        "columns": "SELECT table_name, column_name, udt_name, is_nullable, "
        "column_default FROM information_schema.columns "
        "WHERE table_schema = 'ixora'",
        "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes "
        "WHERE schemaname = 'ixora'",
        "constraints": "SELECT conrelid::regclass::text, conname, "
        "pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE connamespace = 'ixora'::regnamespace",
    }
    with engine.connect() as conn:
        return {
            name: {tuple(row) for row in conn.execute(text(sql))}
            for name, sql in queries.items()
        }


def _checks(engine: Engine, table: str) -> dict[str, str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = CAST(:table AS regclass) AND contype = 'c'"
            ),
            {"table": f"ixora.{table}"},
        )
        return dict(rows.tuples().all())


def _stored(engine: Engine) -> list[str]:
    with engine.connect() as conn:
        return list(conn.scalars(select(schema_version.c.fingerprint)))


def _syncs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("ixora schema: syncing")
    ]


def _secret(tx: Connection, name: str) -> UUID:
    secret = uuid4()
    tx.execute(
        insert(vault_secrets).values(
            id=secret,
            kind="model.credential",
            name=name,
            ciphertext=b"sealed",
            key_id="k1",
        )
    )
    return secret


def test_a_changed_check_reaches_an_existing_database(
    fresh_schema: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """The case that asked for syncs: be9ae7e changed two checks on
    ``model_providers``, and a database created before it kept the old ones."""
    current = _checks(fresh_schema, "model_providers")
    with fresh_schema.begin() as tx:
        # The definitions as `git show be9ae7e^:db/tables.py` has them.
        tx.execute(
            text(
                "ALTER TABLE ixora.model_providers "
                "DROP CONSTRAINT model_providers_base_url_check, "
                "DROP CONSTRAINT model_providers_key_check, "
                "ADD CONSTRAINT model_providers_base_url_check CHECK "
                "((name IN ('anthropic', 'openai', 'google')) = (base_url IS NULL)), "
                "ADD CONSTRAINT model_providers_key_check CHECK "
                "(name NOT IN ('anthropic', 'openai', 'google') "
                "OR key_secret_id IS NOT NULL)"
            )
        )
        tx.execute(text("DROP TABLE ixora.schema_version"))  # before this feature
        tx.execute(
            insert(model_providers).values(
                id=uuid4(), name="openai", key_secret_id=_secret(tx, "openai")
            )
        )

    def add_custom() -> None:
        with fresh_schema.begin() as tx:
            tx.execute(
                insert(model_providers).values(
                    id=uuid4(), name="deepseek", key_secret_id=_secret(tx, "deepseek")
                )
            )

    with pytest.raises(IntegrityError, match="model_providers_base_url_check"):
        add_custom()

    with caplog.at_level(logging.INFO, logger="db.tables"):
        ensure_ixora_tables(fresh_schema)

    assert len(_syncs(caplog)) == 1
    assert _checks(fresh_schema, "model_providers") == current
    add_custom()
    with fresh_schema.connect() as db:
        names = db.scalars(select(model_providers.c.name).order_by("name")).all()
    assert names == ["deepseek", "openai"]
    assert _stored(fresh_schema) == [schema_fingerprint()]


def test_a_current_database_gets_one_select(
    fresh_schema: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    event.listen(fresh_schema, "before_cursor_execute", record)
    try:
        with caplog.at_level(logging.INFO, logger="db.tables"):
            ensure_ixora_tables(fresh_schema)
    finally:
        event.remove(fresh_schema, "before_cursor_execute", record)

    fingerprint_select = select(schema_version.c.fingerprint)
    assert statements == [str(fingerprint_select.compile(dialect=fresh_schema.dialect))]
    assert [r for r in caplog.records if r.name == "db.tables"] == []


def test_a_new_fingerprint_syncs_once(
    fresh_schema: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = schema_fingerprint()
    monkeypatch.setattr(tables, "SYNC_STEPS", tables.SYNC_STEPS + 1)
    assert schema_fingerprint() != before

    with caplog.at_level(logging.INFO, logger="db.tables"):
        ensure_ixora_tables(fresh_schema)
        ensure_ixora_tables(fresh_schema)

    assert _syncs(caplog) == [
        f"ixora schema: syncing, fingerprint {before} -> {schema_fingerprint()}"
    ]
    assert _stored(fresh_schema) == [schema_fingerprint()]


def test_an_older_build_converges(fresh_schema: Engine) -> None:
    fresh = _catalog(fresh_schema)
    with fresh_schema.begin() as tx:
        for statement in (
            "DROP TABLE ixora.model_catalog",
            # Nullable, with a foreign key an older build's ADD COLUMN lacked.
            "ALTER TABLE ixora.principals DROP COLUMN created_by",
            "DROP INDEX ixora.toolkits_instance_name_key",
            "ALTER TABLE ixora.model_providers DROP CONSTRAINT model_providers_name_key",
            # A column's unique=True: a constraint without a name in db/tables.py.
            "ALTER TABLE ixora.principals DROP CONSTRAINT principals_name_key",
            "ALTER TABLE ixora.sign_in_keys DROP CONSTRAINT sign_in_keys_kind_check, "
            "ADD CONSTRAINT sign_in_keys_kind_check CHECK (kind IN ('cli'))",
            "ALTER TABLE ixora.runtime_settings "
            "ADD CONSTRAINT runtime_settings_key_check CHECK (key <> '')",
            "DELETE FROM ixora.schema_version",
        ):
            tx.execute(text(statement))
    assert _catalog(fresh_schema) != fresh

    ensure_ixora_tables(fresh_schema)

    assert _catalog(fresh_schema) == fresh
    assert _stored(fresh_schema) == [schema_fingerprint()]


def test_two_boots_on_a_stale_database_sync_once(
    fresh_schema: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with fresh_schema.begin() as tx:
        tx.execute(text("DROP TABLE ixora.schema_version"))
    plan = tables._plan

    def slow_plan(conn: Connection, *, full: bool) -> list[Any]:
        changes = plan(conn, full=full)
        time.sleep(0.5)  # hold the lock while the other boot reads
        return changes

    monkeypatch.setattr(tables, "_plan", slow_plan)
    locks: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if "pg_advisory_xact_lock" in statement:
            locks.append(statement)

    start = threading.Barrier(2)

    def boot() -> None:
        start.wait()
        ensure_ixora_tables(fresh_schema)

    event.listen(fresh_schema, "before_cursor_execute", record)
    try:
        with (
            caplog.at_level(logging.INFO, logger="db.tables"),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            for future in [pool.submit(boot), pool.submit(boot)]:
                future.result()
    finally:
        event.remove(fresh_schema, "before_cursor_execute", record)

    assert len(_syncs(caplog)) == 1
    # Both found it stale; the second took the lock after the first committed.
    assert len(locks) == 2
    assert _stored(fresh_schema) == [schema_fingerprint()]


def test_the_command(fresh_schema: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    from db.migrate import main

    assert main(["--check"]) == 0
    assert capsys.readouterr().out == "ixora schema: in sync\n"

    def indexes() -> set[str]:
        found = inspect(fresh_schema).get_indexes("toolkits", schema="ixora")
        return {str(i["name"]) for i in found}

    with fresh_schema.begin() as tx:
        tx.execute(text("DROP INDEX ixora.toolkits_instance_name_key"))
    # The fingerprint is current: only the index, and nothing is stored.
    assert main(["--check"]) == 1
    assert capsys.readouterr().out == (
        "-- created index toolkits_instance_name_key on ixora.toolkits\n"
        "CREATE UNIQUE INDEX toolkits_instance_name_key ON ixora.toolkits (name) "
        "WHERE scope = 'instance';\n"
    )
    assert "toolkits_instance_name_key" not in indexes()  # a dry run

    with fresh_schema.begin() as tx:
        tx.execute(text("DELETE FROM ixora.schema_version"))
    # A stale fingerprint: the full sync.
    assert main(["--check"]) == 1
    out = capsys.readouterr().out
    assert "-- replaced check constraints on ixora.toolkits:" in out
    assert f"-- stored fingerprint {schema_fingerprint()}\n" in out

    assert main([]) == 0
    assert "toolkits_instance_name_key" in indexes()
    assert _stored(fresh_schema) == [schema_fingerprint()]
    assert main(["--check"]) == 0


def test_a_not_null_column_without_a_default_stops_the_sync(
    fresh_schema: Engine,
) -> None:
    with fresh_schema.begin() as tx:
        tx.execute(
            insert(runtime_settings).values(
                key="default_model", value={"model": "acme:model-a"}
            )
        )
        tx.execute(text("ALTER TABLE ixora.runtime_settings DROP COLUMN value"))
        tx.execute(text("DELETE FROM ixora.schema_version"))

    with pytest.raises(
        RuntimeError,
        match=r"cannot add NOT NULL column value to ixora\.runtime_settings",
    ):
        ensure_ixora_tables(fresh_schema)

    assert _stored(fresh_schema) == []
    columns = inspect(fresh_schema).get_columns("runtime_settings", schema="ixora")
    assert "value" not in {c["name"] for c in columns}


def test_a_failed_sync_changes_nothing(fresh_schema: Engine) -> None:
    """A row the new definitions refuse fails the sync part-way: everything
    before it is rolled back, and nothing is stored."""
    with fresh_schema.begin() as tx:
        tx.execute(text("DROP INDEX ixora.toolkits_instance_name_key"))
        tx.execute(
            text(
                "ALTER TABLE ixora.model_providers "
                "DROP CONSTRAINT model_providers_name_check"
            )
        )
        tx.execute(
            insert(model_providers).values(
                id=uuid4(), name="Not A Name", base_url="http://gpu:8000/v1"
            )
        )
        tx.execute(text("DELETE FROM ixora.schema_version"))
    before = _catalog(fresh_schema)

    with pytest.raises(IntegrityError, match="model_providers_name_check"):
        ensure_ixora_tables(fresh_schema)

    assert _catalog(fresh_schema) == before
    assert _stored(fresh_schema) == []
    with fresh_schema.connect() as db:
        assert db.scalar(select(func.count()).select_from(model_providers)) == 1
