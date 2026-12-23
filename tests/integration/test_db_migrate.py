"""Integration tests for ``db.migrate.migrate_vector_user_id`` and
``db.migrate.ensure_metrics_tables``.

agno 3.0's PgVector declares ``user_id`` only on a table it creates itself, and
a scoped call against a table without the column raises instead of falling back
to unscoped results. These tests build a pre-3.0 shaped table on the test
database (create it through PgVector, then drop the 3.0-only column and index)
and check that the boot helper restores it.

``migrate_databases()`` itself is not exercised here. ``get_postgres_db()`` *is*
redirected by the ``test_engine`` fixture, but the knowledge singletons the
helper walks are not: ``knowledge/factory.py`` binds ``db_url`` at import and
hands it to ``PgVector(db_url=...)``, which opens its own engine, so those
vector tables still point at the developer's live stack whatever the conftest
rebinds. Its loop-escape and fail-boot semantics are pinned in
``tests/unit/test_db_migrate_boot.py``; the end-to-end upgrade is verified by
booting the API against a cloned pre-3.0 volume.
"""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine

PROBE_TABLE = "migrate_probe_knowledge"


def _pgvector(engine: Engine, table_name: str = PROBE_TABLE):
    """A PgVector on the test engine with a fresh column-existence cache."""
    from agno.knowledge.embedder.openai import OpenAIEmbedder
    from agno.vectordb.pgvector import PgVector, SearchType

    return PgVector(
        db_engine=engine,
        table_name=table_name,
        search_type=SearchType.hybrid,
        embedder=OpenAIEmbedder(),
    )


def _columns(engine: Engine, table_name: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table_name, schema="ai")}


def _indexes(engine: Engine, table_name: str) -> set[str]:
    return {i["name"] for i in inspect(engine).get_indexes(table_name, schema="ai")}


@pytest.fixture
def legacy_vector_table(test_engine: Engine):
    """Create ``ai.migrate_probe_knowledge`` in its pre-3.0 shape."""
    _pgvector(test_engine).create()
    with test_engine.begin() as conn:
        conn.execute(text(f'DROP INDEX IF EXISTS ai."idx_{PROBE_TABLE}_user_id"'))
        conn.execute(
            text(f'ALTER TABLE ai."{PROBE_TABLE}" DROP COLUMN IF EXISTS user_id')
        )
    yield PROBE_TABLE
    with test_engine.begin() as conn:
        conn.execute(text(f'DROP TABLE IF EXISTS ai."{PROBE_TABLE}"'))


def test_adds_user_id_column_and_index(
    test_engine: Engine, legacy_vector_table: str
) -> None:
    from db.migrate import migrate_vector_user_id

    assert "user_id" not in _columns(test_engine, legacy_vector_table)

    migrate_vector_user_id(_pgvector(test_engine))

    assert "user_id" in _columns(test_engine, legacy_vector_table)
    assert f"idx_{legacy_vector_table}_user_id" in _indexes(
        test_engine, legacy_vector_table
    )


def test_scoped_lookup_recovers(test_engine: Engine, legacy_vector_table: str) -> None:
    """A user-scoped call raises on the legacy table and succeeds after migrating."""
    from db.migrate import migrate_vector_user_id

    with pytest.raises(ValueError, match="user_id"):
        _pgvector(test_engine).content_hash_exists("nope", user_id="alice")

    migrate_vector_user_id(_pgvector(test_engine))

    assert _pgvector(test_engine).content_hash_exists("nope", user_id="alice") is False


def test_is_idempotent(test_engine: Engine, legacy_vector_table: str) -> None:
    from db.migrate import migrate_vector_user_id

    migrate_vector_user_id(_pgvector(test_engine))
    migrate_vector_user_id(_pgvector(test_engine))

    assert "user_id" in _columns(test_engine, legacy_vector_table)


def test_a_current_table_gets_no_ddl(
    test_engine: Engine, legacy_vector_table: str
) -> None:
    """A no-op ALTER or CREATE INDEX still locks the table, on every boot."""
    from db.migrate import migrate_vector_user_id

    migrate_vector_user_id(_pgvector(test_engine))
    vector_db = _pgvector(test_engine)
    statements: list[str] = []

    def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        statements.append(statement)

    event.listen(test_engine, "before_cursor_execute", record)
    try:
        migrate_vector_user_id(vector_db)
    finally:
        event.remove(test_engine, "before_cursor_execute", record)

    assert statements
    ddl = re.compile(r"\s*(CREATE|ALTER|DROP)\b", re.IGNORECASE)
    assert [s for s in statements if ddl.match(s)] == []


def test_missing_table_is_a_noop(test_engine: Engine) -> None:
    """A fresh install has no table yet — the helper must not create one."""
    from db.migrate import migrate_vector_user_id

    absent = "migrate_probe_absent"
    migrate_vector_user_id(_pgvector(test_engine, absent))

    assert not inspect(test_engine).has_table(absent, schema="ai")


def test_ensure_metrics_tables_creates_agnos_metrics_tables(
    test_engine: Engine,
) -> None:
    """agno 3.2's three metrics tables, which it otherwise creates on first
    use and its migrations do not cover."""
    from agno.db.postgres import PostgresDb

    from db.migrate import ensure_metrics_tables

    schema = f"metrics_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    try:
        ensure_metrics_tables(db)
        ensure_metrics_tables(db)  # idempotent
        tables = set(inspect(test_engine).get_table_names(schema=schema))
        # agno stamps each table it creates in its versions table.
        assert tables == {
            "agno_component_metrics",
            "agno_aggregate_metrics",
            "agno_metrics_refreshes",
            "agno_schema_versions",
        }
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_ensure_company_tables_creates_company_queue_and_file_tables(
    test_engine: Engine,
) -> None:
    """agno 3.2's Company, job-queue and file-store tables, which it otherwise
    creates on first use or at worker start. The file store keeps its own
    schema, ``fs``."""
    from agno.db.postgres import PostgresDb

    from db.migrate import ensure_company_tables

    schema = f"company_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    try:
        ensure_company_tables(db)
        ensure_company_tables(db)  # idempotent
        tables = set(inspect(test_engine).get_table_names(schema=schema))
        assert tables == {
            "agno_company_goals_details",
            "agno_company_goals",
            "agno_company_sources",
            "agno_company_projects",
            "agno_company_tasks",
            "agno_jobs",
            "agno_schema_versions",
            "agno_tool_results",
        }
        assert inspect(test_engine).has_table("agno_fs", schema="fs")
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


def test_ensure_findings_index_adds_the_index_to_an_older_table(
    test_engine: Engine,
) -> None:
    """agno 3.3.5 declares the index only on a Findings table it creates."""
    from agno.db.postgres import PostgresDb

    from db.migrate import ensure_findings_index

    schema = f"findings_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    table = db.findings_table_name
    index = f"idx_{table}_goal_id"

    def definition() -> str | None:
        with test_engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE schemaname = :schema AND indexname = :index"
                ),
                {"schema": schema, "index": index},
            ).scalar()

    try:
        ensure_findings_index(db)  # no table: nothing to do
        db._get_table(table_type="findings", create_table_if_not_found=True)
        by_agno = definition()
        assert by_agno is not None
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP INDEX "{schema}"."{index}"'))
        ensure_findings_index(db)
        ensure_findings_index(db)  # idempotent
        assert definition() == by_agno
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
