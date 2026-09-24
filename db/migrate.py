"""
Boot-Time Schema Migrations
===========================

agno 3.0 restructures its Postgres schema — run history moves into its own
``agno_runs`` table, several tables gain a ``user_id`` column, and metrics and
schedules get new keys. A 3.0 ``PostgresDb`` refuses to touch a table still in
the 2.x shape, but nothing applies the migration on its own: AgentOS boot only
logs a warning, and agno's ``POST /databases/all/migrate`` walks only the
session databases (``os.dbs``), never the knowledge contents databases, so it
never reaches the per-knowledge ``*_contents`` tables. agno leaves PgVector
tables to the operator entirely.

:func:`migrate_databases` closes both gaps. Entry points call it once, before the
first ``create_agent_os``, so every table is current before AgentOS opens it.

Every metadata table migrated is stamped in ``ai.agno_schema_versions`` and the
vector DDL is ``IF NOT EXISTS``, so the call is a no-op on an already-migrated
stack and re-runs only what previously failed. Ixora's own tables — the
``ixora_skills`` store and the ``ixora`` schema (:mod:`db.tables`) — are created
here too, only where missing; the ``ixora`` schema's later columns are
added to existing tables in place, and skills and toolkits from before scopes
move to them (``skills.store.migrate_skills_table``,
``db.tables.ensure_ixora_tables``).

Not done here: ``PostgresDb.cleanup_legacy_runs_column()``. The v3.0.0 migration
keeps the legacy ``agno_sessions.runs`` column as a backup on purpose — drop it
by hand once ``ai.agno_runs`` looks right.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from agno.db.migrations.manager import MigrationManager
from agno.utils.log import log_info
from agno.vectordb.pgvector import PgVector
from sqlalchemy import text

from db.engine import get_engine
from db.session import get_postgres_db
from db.tables import ensure_ixora_tables


def migrate_databases() -> None:
    """Migrate every Ixora Postgres schema to the agno 3.0 shape.

    Runs agno's ``MigrationManager`` over the main database, then over each
    knowledge base's ``*_contents`` database, then adds the ``user_id`` column
    agno 3.0's per-user isolation needs to each knowledge vector table.

    Exceptions propagate: a database in an unknown shape must stop the boot
    rather than serve 500s from ``/metrics``, ``/knowledge/content`` and
    ``/schedules`` behind a green ``/health``.
    """
    # ``MigrationManager`` is async-only, and entry points import under uvicorn,
    # which loads the ASGI app from inside its own running loop — ``asyncio.run``
    # raises there. A worker thread always gets a fresh loop. Everything the
    # manager does against a sync ``PostgresDb`` is blocking SQLAlchemy anyway.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, _migrate_databases()).result()

    # Imported here, not at module scope: ``skills.store`` imports the ``db``
    # package, so a top-level import would close a cycle.
    from skills.store import migrate_skills_table

    engine = get_engine()
    migrate_skills_table(engine)
    ensure_ixora_tables(engine)


async def _migrate_databases() -> None:
    """Body of :func:`migrate_databases`, on a loop of its own."""
    await MigrationManager(get_postgres_db()).up()

    # Imported here, not at module scope: ``registry.databases`` imports the
    # ``db`` package, so a top-level import would close a cycle.
    from registry.databases import create_knowledge_entries

    for knowledge in create_knowledge_entries():
        contents_db = knowledge.contents_db
        if contents_db is not None:
            # A contents wrapper only exposes ``knowledge_table``; without the
            # explicit table type the manager would look for tables it lacks.
            await MigrationManager(contents_db).up(table_type="knowledge")

        vector_db = knowledge.vector_db
        if isinstance(vector_db, PgVector):
            migrate_vector_user_id(vector_db)


def migrate_vector_user_id(vector_db: PgVector) -> None:
    """Add agno 3.0's ``user_id`` column and index to an existing PgVector table.

    ``PgVector.create()`` only ever declares the column on a brand-new table, and
    a scoped search or insert against a table without it raises ``ValueError``
    instead of falling back to unscoped results. Existing rows are left
    ``user_id IS NULL`` — the shared bucket, which every scoped search matches.

    Ported from ``libs/agno/migrations/v2_to_v3/migrate_sql_vectordbs.py``.
    """
    if not vector_db.table_exists():
        return

    schema = vector_db.schema
    table = vector_db.table_name
    index = f"idx_{table}_user_id"
    with vector_db.Session() as sess, sess.begin():
        log_info(f"Ensuring user_id column and index on vector table {schema}.{table}")
        sess.execute(
            text(
                f'ALTER TABLE "{schema}"."{table}" ADD COLUMN IF NOT EXISTS user_id VARCHAR;'
            )
        )
        sess.execute(
            text(
                f'CREATE INDEX IF NOT EXISTS "{index}" ON "{schema}"."{table}" (user_id);'
            )
        )
