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

:func:`migrate_databases` closes both gaps. The boot (``app._boot``) calls it
once, before the first ``create_agent_os``, so every table is current before AgentOS opens it.

Every metadata table migrated is stamped in ``ai.agno_schema_versions``, so the
call re-runs only what previously failed. agno's six authorization tables (the
role store and the audit trails) and its service-accounts table are created
next (:func:`ensure_authz_tables`): agno creates them lazily or in its
lifespan, and ixora writes to them first. agno 3.2's three metrics tables
follow (:func:`ensure_metrics_tables`): agno creates them in its lifespan, or
on first use where no lifespan runs, and its migrations do not cover them.
The Company tables come last (:func:`ensure_company_tables`), after the
manager: agno 3.3's migration renames the 3.2 Products tables to Goals, and
agno refuses to create a Goals table while that rename is pending.
It also adds the index agno 3.3.5 declares only on a new Findings table
(:func:`ensure_findings_index`).
Ixora's own tables are brought current here too: the ``ixora_skills`` store
(``skills.store.migrate_skills_table``) and the ``ixora`` schema, which syncs
only when its stored fingerprint is stale (``db.tables.ensure_ixora_tables``).
The vector and skills steps read the catalog first, so an already-migrated
stack boots without DDL.

``python -m db.migrate`` creates agno's authorization and Company tables and syncs the
``ixora`` schema by hand, whatever its fingerprint; ``--check`` prints the
statements a sync would run and exits 1 if there are any, and creates nothing.
Both use the app's database settings.

After agno's migrations, :func:`rename_learning_namespace` moves the
learnings of the one namespace every agent shared before learning modes,
``ibmi``, to the instance base, ``shared``.

Not done here: ``PostgresDb.cleanup_legacy_runs_column()``. The v3.0.0 migration
keeps the legacy ``agno_sessions.runs`` column as a backup on purpose — drop it
by hand once ``ai.agno_runs`` looks right.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from concurrent.futures import ThreadPoolExecutor

from agno.db.migrations.manager import MigrationManager
from agno.db.postgres import PostgresDb
from agno.db.utils import bound_index_name
from agno.utils.log import log_info
from agno.vectordb.pgvector import PgVector
from sqlalchemy import func, select, text

from db.engine import get_engine
from db.session import get_postgres_db
from db.tables import (
    SYNC_LOCK_KEY,
    ensure_ixora_tables,
    ixora_schema_drift,
    sync_ixora_tables,
)

logger = logging.getLogger(__name__)


def migrate_databases() -> None:
    """Migrate every Ixora Postgres schema to the agno 3.0 shape.

    Runs agno's ``MigrationManager`` over the main database, then over each
    knowledge base's ``*_contents`` database, then adds the ``user_id`` column
    agno 3.0's per-user isolation needs to each knowledge vector table.

    Exceptions propagate: a database in an unknown shape must stop the boot
    rather than serve 500s from ``/metrics``, ``/knowledge/content`` and
    ``/schedules`` behind a green ``/health``.
    """
    # ``MigrationManager`` is async-only, and ``app.main`` imports under uvicorn,
    # which loads the ASGI app from inside its own running loop — ``asyncio.run``
    # raises there. A worker thread always gets a fresh loop. Everything the
    # manager does against a sync ``PostgresDb`` is blocking SQLAlchemy anyway.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, _migrate_databases()).result()
    rename_learning_namespace()
    ensure_authz_tables()
    ensure_metrics_tables()
    ensure_company_tables()

    # Imported here, not at module scope: ``skills.store`` imports the ``db``
    # package, so a top-level import would close a cycle.
    from skills.store import migrate_skills_table

    engine = get_engine()
    migrate_skills_table(engine)
    ensure_ixora_tables(engine)

    # The shared store every manifest agent attaches by default.
    from filesystems.stores import ensure_reserved

    ensure_reserved()


def ensure_authz_tables(db: PostgresDb | None = None) -> None:
    """Create agno's six authorization tables and its service-accounts table
    in ``db`` (default: the main database) when they are missing: the role
    store's policy, grouping, roles and users tables, and the change and
    decision trails.

    agno's ``PostgresDb`` creates the authorization tables on first use, not
    with its other tables, and the ``ixora`` schema sync writes to the
    grouping and change-trail tables, so every boot path runs this before its
    first sync: the instance secrets export (``vault.env``),
    :func:`migrate_databases`, and ``python -m db.migrate``. Each call below
    is one cheap read that creates its table first.

    agno creates the service-accounts table in its lifespan, which does not
    run when the app is mounted under a parent app (Starlette skips a mounted
    app's lifespan), and ixora's mint inserts into it directly
    (``auth.service_accounts``).

    The calls run under :data:`~db.tables.SYNC_LOCK_KEY`: two processes booting
    against one fresh database would both create these tables, and agno
    re-raises the loser's ``DuplicateTable``. The instance-secrets export runs
    this before ``app._boot`` takes its own lock, which :func:`migrate_databases`
    then holds on another connection, so it is not that lock.
    """
    db = db or get_postgres_db()
    with db.db_engine.begin() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))
        db.authz_name_is_role("_")  # policy and grouping
        db.list_authz_role_meta()
        db.count_authz_users()
        db.count_authz_audit_events()
        db.count_authz_audit_events(decisions=True)
        db._get_table(table_type="service_accounts", create_table_if_not_found=True)


def ensure_metrics_tables(db: PostgresDb | None = None) -> None:
    """Create agno 3.2's metrics tables in ``db`` (default: the main database)
    when they are missing: per-component metrics, aggregate metrics, and the
    refresh lock row.

    No ``MigrationManager`` version covers them. Under ``app.main`` agno
    creates them with its other tables when the AgentOS lifespan starts,
    without a lock; when the app is mounted under a parent app, whose mounted
    lifespans do not run, on first use (the first ``GET /metrics`` that
    calculates). Creating
    them here, under :data:`~db.tables.SYNC_LOCK_KEY` as in
    :func:`ensure_authz_tables`, keeps that DDL out of a running instance,
    where replicas booting against one database would race it.
    """
    db = db or get_postgres_db()
    with db.db_engine.begin() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))
        for table_type in (
            "component_metrics",
            "aggregate_metrics",
            "metrics_refreshes",
        ):
            db._get_table(table_type=table_type, create_table_if_not_found=True)


def ensure_findings_index(db: PostgresDb | None = None) -> None:
    """Create agno 3.3.5's index of the unacknowledged Findings of a Goal, on
    a Findings table an earlier agno created. agno counts them for each Goal
    it lists, and declares the index only on a new table. A table that has the
    index, or does not exist yet, gets no DDL.
    """
    db = db or get_postgres_db()
    schema, table = db.db_schema, db.findings_table_name
    index = bound_index_name("PostgresDb", f"idx_{table}_goal_id")
    with db.db_engine.begin() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))
        missing = conn.execute(
            text(
                "SELECT to_regclass(:table) IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM pg_indexes WHERE schemaname = :schema "
                "AND indexname = :index)"
            ),
            {"table": f'"{schema}"."{table}"', "schema": schema, "index": index},
        ).scalar_one()
        if not missing:
            return
        log_info(f"Creating index {index} on {schema}.{table}")
        conn.execute(
            text(
                f'CREATE INDEX IF NOT EXISTS "{index}" ON "{schema}"."{table}" '
                "(goal_id) WHERE acknowledged_at IS NULL"
            )
        )


def ensure_company_tables(db: PostgresDb | None = None) -> None:
    """Create the tables agno's Company OS, its durable run queue and its
    file store use in ``db`` (default: the main database) when they are
    missing: the Company details, Goals, Sources, Projects and Tasks
    (``ai.agno_company_*``), the job queue (``ai.agno_jobs``), and the file
    store (``fs.agno_fs``, in a schema of its own, which the database role
    must be able to create): the Company files of the wiki, each Goal and
    each Task, each person's Ixora Assistant notes, the manifest agents'
    stores and their offloaded tool results, whose index is
    ``ai.agno_tool_results`` (:mod:`filesystems.offload`).

    agno creates each on first use, or the jobs table when the queue worker
    starts (a failure there is only a warning), and no ``MigrationManager``
    version creates them. Created here, under
    :data:`~db.tables.SYNC_LOCK_KEY` as in :func:`ensure_authz_tables`, so a
    replica's first request never races the DDL. They have no foreign keys
    between them.

    Runs after ``MigrationManager``. On a database last booted on agno 3.2,
    agno 3.3's migration renames ``agno_company_products*`` to
    ``agno_company_goals*`` and reshapes the other Company tables; until it
    has, agno refuses to create a Goals table (``MigrationRequiredError``),
    which is also what ``python -m db.migrate`` answers on such a database:
    boot the API once first.
    """
    from agno.fs.db import DbFileSystem

    db = db or get_postgres_db()
    with db.db_engine.begin() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))
        for table_type in (
            "company",
            "goals",
            "sources",
            "projects",
            "tasks",
            "tool_results",
        ):
            db._get_table(table_type=table_type, create_table_if_not_found=True)
        db.ensure_jobs_table()
        DbFileSystem(db=db)._ensure_table()
    ensure_findings_index(db)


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
    A table that has both gets no DDL.

    Ported from ``libs/agno/migrations/v2_to_v3/migrate_sql_vectordbs.py``.
    """
    if not vector_db.table_exists():
        return

    schema = vector_db.schema
    table = vector_db.table_name
    index = f"idx_{table}_user_id"
    with vector_db.Session() as sess, sess.begin():
        current = sess.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = :table "
                "AND column_name = 'user_id') AND EXISTS (SELECT 1 FROM pg_indexes "
                "WHERE schemaname = :schema AND indexname = :index)"
            ),
            {"schema": schema, "table": table, "index": index},
        ).scalar_one()
        if current:
            return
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


# The namespace every agent shared before learning modes, and the instance
# base it becomes (learning.namespaces.SHARED_NAMESPACE, not imported: the
# learning package imports this one's).
OLD_LEARNING_NAMESPACE = "ibmi"
SHARED_LEARNING_NAMESPACE = "shared"
# The learned-knowledge tables (learning.knowledge), in the database's schema.
LEARNED_KNOWLEDGE_TABLE = "learned_knowledge"


def rename_learning_namespace(db: PostgresDb | None = None) -> dict[str, int]:
    """Move every learning in namespace ``ibmi`` to ``shared``, in the seven
    places agno keeps the namespace, and return the counts.

    - ``agno_learnings``: the ``namespace`` column, ``content.namespace``, and
      the ``learning_id``, which for an entity embeds the namespace
      (``build_learning_id``). A row whose new id is already taken stays and is
      logged as a conflict.
    - ``learned_knowledge``: ``meta_data``, ``filters``, and the JSON text
      in ``content`` when it is valid JSON (a long learning's chunks are not).
    - ``learned_knowledge_contents``: ``metadata``.

    ``content_hash`` and the contents id stay as they were, so a learning
    saved again after the rename can be stored a second time. Idempotent, and
    a table that does not exist is skipped.
    """
    from agno.learn.utils import build_learning_id

    db = db or get_postgres_db()
    schema = db.db_schema
    old, new = OLD_LEARNING_NAMESPACE, SHARED_LEARNING_NAMESPACE
    counts = {"learnings": 0, "conflicts": 0, "vectors": 0, "contents": 0}
    with db.db_engine.begin() as conn:
        # As in ensure_authz_tables: two processes booting together.
        conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))
        exists = {
            table: conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"{schema}.{table}"}
            ).scalar_one()
            for table in (
                db.learnings_table_name,
                LEARNED_KNOWLEDGE_TABLE,
                f"{LEARNED_KNOWLEDGE_TABLE}_contents",
            )
        }
        if exists[db.learnings_table_name]:
            learnings = f'"{schema}"."{db.learnings_table_name}"'
            rows = conn.execute(
                text(
                    "SELECT learning_id, learning_type, user_id, session_id, "
                    f"entity_id, entity_type FROM {learnings} WHERE namespace = :old"
                ),
                {"old": old},
            ).all()
            for row in rows:
                new_id = (
                    build_learning_id(
                        row.learning_type,
                        user_id=row.user_id,
                        session_id=row.session_id,
                        entity_id=row.entity_id,
                        entity_type=row.entity_type,
                        namespace=new,
                    )
                    or row.learning_id
                )
                if (
                    new_id != row.learning_id
                    and conn.execute(
                        text(f"SELECT 1 FROM {learnings} WHERE learning_id = :id"),
                        {"id": new_id},
                    ).first()
                ):
                    logger.warning(
                        "learning %s stays in namespace %r: %s is already in %r",
                        row.learning_id,
                        old,
                        new_id,
                        new,
                    )
                    counts["conflicts"] += 1
                    continue
                conn.execute(
                    text(
                        f"UPDATE {learnings} SET learning_id = :new_id, "
                        "namespace = CAST(:new AS varchar), content = CASE WHEN content ? 'namespace' "
                        "THEN jsonb_set(content, '{namespace}', to_jsonb(CAST(:new AS text))) "
                        "ELSE content END WHERE learning_id = :id"
                    ),
                    {"new_id": new_id, "new": new, "id": row.learning_id},
                )
                counts["learnings"] += 1
        if exists[LEARNED_KNOWLEDGE_TABLE]:
            counts["vectors"] = conn.execute(
                text(
                    f'UPDATE "{schema}"."{LEARNED_KNOWLEDGE_TABLE}" SET '
                    "meta_data = jsonb_set(meta_data, '{namespace}', to_jsonb(CAST(:new AS text))), "
                    "filters = CASE WHEN filters ? 'namespace' THEN "
                    "jsonb_set(filters, '{namespace}', to_jsonb(CAST(:new AS text))) "
                    "ELSE filters END, "
                    "content = CASE WHEN pg_input_is_valid(content, 'jsonb') "
                    "AND jsonb_typeof(content::jsonb) = 'object' THEN "
                    "(content::jsonb || jsonb_build_object('namespace', CAST(:new AS text)))::text "
                    "ELSE content END "
                    "WHERE meta_data->>'namespace' = :old"
                ),
                {"new": new, "old": old},
            ).rowcount
        if exists[f"{LEARNED_KNOWLEDGE_TABLE}_contents"]:
            counts["contents"] = conn.execute(
                text(
                    f'UPDATE "{schema}"."{LEARNED_KNOWLEDGE_TABLE}_contents" SET '
                    "metadata = jsonb_set(metadata, '{namespace}', to_jsonb(CAST(:new AS text))) "
                    "WHERE metadata->>'namespace' = :old"
                ),
                {"new": new, "old": old},
            ).rowcount
    if any(counts.values()):
        log_info(f"Learning namespace {old!r} renamed to {new!r}: {counts}")
    return counts


def main(argv: list[str] | None = None) -> int:
    """``python -m db.migrate [--check]``."""
    parser = argparse.ArgumentParser(
        prog="python -m db.migrate",
        description="Sync the ixora schema to db/tables.py now, whatever "
        "fingerprint the database stores.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="print the statements a sync would run, and exit 1 if there are any",
    )
    args = parser.parse_args(argv)
    engine = get_engine()
    if args.check:
        drift = ixora_schema_drift(engine)
        print("\n".join(drift) if drift else "ixora schema: in sync")
        return 1 if drift else 0
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    ensure_authz_tables()
    ensure_company_tables()
    sync_ixora_tables(engine)
    return 0


if __name__ == "__main__":
    sys.exit(main())
