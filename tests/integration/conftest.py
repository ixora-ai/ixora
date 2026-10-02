"""Integration-tier fixtures: real Postgres.

This conftest stands up a dedicated test database (``agentos_test`` by
default), runs schema DDL once per session, and provides a
SAVEPOINT/ROLLBACK fixture so each test gets a clean slate without
TRUNCATE.

DB selection:
- ``IXORA_TEST_DATABASE_URL`` overrides everything
- Otherwise, the same ``DB_HOST/DB_PORT/DB_USER/DB_PASS`` env vars used in
  production are read; the database name defaults to ``agentos_test``
  (overridable via ``IXORA_TEST_DB_NAME``).

The fixtures auto-create the database (and the ``vector`` extension) on
first run; they do not drop it on teardown — fast reruns over many
sessions outweigh the few MB of disk.

Roles live in agno's role store: ``db_conn`` empties it with the rest and
brings the shipped roles back (``auth.roles.reconcile_templates``), and
:func:`add_principal` writes a principal with its role.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from os import getenv

from uuid import UUID

import pytest
from sqlalchemy import insert, text
from sqlalchemy.engine import Connection, Engine, create_engine

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# DB URL construction & auto-create
# ---------------------------------------------------------------------------


def _build_admin_url() -> str:
    """Connection string to the ``postgres`` admin DB on the same server."""
    user = getenv("DB_USER", "ai")
    password = getenv("DB_PASS", "ai")
    host = getenv("DB_HOST", "localhost")
    port = getenv("DB_PORT", "5432")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/postgres"


def _build_test_url() -> str:
    """Connection string to the test database."""
    override = getenv("IXORA_TEST_DATABASE_URL")
    if override:
        return override
    user = getenv("DB_USER", "ai")
    password = getenv("DB_PASS", "ai")
    host = getenv("DB_HOST", "localhost")
    port = getenv("DB_PORT", "5432")
    db_name = getenv("IXORA_TEST_DB_NAME", "agentos_test")
    return f"postgresql+psycopg://{user}:{password}@{host}:{port}/{db_name}"


def _postgres_reachable(admin_url: str) -> bool:
    """Quick TCP/auth probe against the admin DB — used to skip integration tier."""
    try:
        eng = create_engine(admin_url, pool_pre_ping=True)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception as exc:
        logger.info("Postgres unreachable for integration tests: %s", exc)
        return False


def _ensure_test_db_and_extensions(admin_url: str, test_db_name: str) -> None:
    """Create the test database and ``vector`` extension if missing."""
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"),
                {"n": test_db_name},
            ).fetchone()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{test_db_name}"'))
                logger.info("Created test database: %s", test_db_name)
    finally:
        admin_engine.dispose()

    # Ensure pgvector extension on the test DB
    test_engine = create_engine(_build_test_url(), isolation_level="AUTOCOMMIT")
    try:
        with test_engine.connect() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    finally:
        test_engine.dispose()


# ---------------------------------------------------------------------------
# Skip the whole tier if Postgres isn't reachable
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def _postgres_url() -> str:
    admin_url = _build_admin_url()
    if not _postgres_reachable(admin_url):
        pytest.skip(
            "Postgres not reachable on configured DB_HOST/DB_PORT — "
            "skipping integration tier. Run `docker compose up -d agentos-db` to enable."
        )
    test_db_name = getenv("IXORA_TEST_DB_NAME", "agentos_test")
    _ensure_test_db_and_extensions(admin_url, test_db_name)
    return _build_test_url()


# ---------------------------------------------------------------------------
# Session-scoped engine + DDL bootstrap
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def test_engine(_postgres_url: str) -> Iterator[Engine]:
    """Engine pointed at the test DB, with prod ``db.engine`` cache invalidated."""
    import db.engine
    import db.session
    import db.url

    db.url.db_url = _postgres_url
    # ``db.engine`` bound its own ``db_url`` global at import; without rebinding
    # it too, ``get_engine()`` — and everything downstream of
    # ``get_postgres_db()`` — reopens the developer's live stack database.
    db.engine.db_url = _postgres_url
    db.engine.get_engine.cache_clear()
    # ``get_postgres_db()`` memoizes its wrappers on the engine they were built
    # with; any built at collection time still hold the live-stack engine.
    db.session._postgres_db.cache_clear()
    os.environ["DATABASE_URL"] = _postgres_url

    eng = create_engine(_postgres_url, pool_pre_ping=True)
    _bootstrap_ddl(eng)
    yield eng
    eng.dispose()
    db.session._postgres_db.cache_clear()
    db.engine.get_engine.cache_clear()


_TRUNCATE_TABLES = (
    "ixora_skills",
    "ixora.principals",
    "ixora.sign_in_keys",
    "ixora.one_time_codes",
    "ixora.vault_secrets",
    "ixora.vault_audit",
    "ixora.auth_audit",
    "ixora.connections",
    "ixora.toolkits",
    "ixora.agent_bindings",
    "ixora.agent_wiring",
    "ixora.model_providers",
    "ixora.model_catalog",
    "ixora.runtime_settings",
    "ixora.role_templates",
    "ixora.service_account_roles",
    # agno's role store and audit trails: their writes commit on their own
    # connections.
    "ai.agno_authz_policy",
    "ai.agno_authz_grouping",
    "ai.agno_authz_roles",
    "ai.agno_authz_users",
    "ai.agno_authz_audit",
    "ai.agno_authz_decisions",
)


def _bootstrap_ddl(engine: Engine) -> None:
    """Pre-create all tables that integration tests touch."""
    import asyncio

    from agno.db.migrations.manager import MigrationManager
    from agno.db.postgres import PostgresDb

    from db.migrate import ensure_authz_tables
    from db.tables import ensure_ixora_tables
    from skills.store import migrate_skills_table

    # The boot's own upgrade steps, so a test database carried over from an
    # older shape is brought current as a stack's would be.
    ensure_authz_tables(PostgresDb(db_engine=engine))
    ensure_ixora_tables(engine)
    migrate_skills_table(engine)

    # Bring agno's own tables up to the running agno version. Bound to
    # ``engine`` explicitly, never ``get_postgres_db()`` — the test tier must
    # not migrate the developer's stack database. On a fresh test DB every step
    # is a no-op; on one carried over from an older agno it is what keeps
    # PostgresDb from refusing to open the table.
    asyncio.run(MigrationManager(PostgresDb(db_engine=engine)).up())


def _truncate_all(engine: Engine) -> None:
    """Wipe per-test DML — run between tests to guarantee isolation.

    The TRUNCATE+RESTART IDENTITY+CASCADE form clears auto-increment counters
    and dependent rows in one round-trip; faster than DELETE for tables with
    foreign keys.
    """
    if not _TRUNCATE_TABLES:
        return
    table_list = ", ".join(_TRUNCATE_TABLES)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"))


# ---------------------------------------------------------------------------
# Per-test fixture: clean DB before each test, expose engine for direct use
# ---------------------------------------------------------------------------


@pytest.fixture
def db_conn(test_engine: Engine) -> Iterator[Connection]:
    """Yield a Connection on the test DB; tables are wiped before each test.

    We TRUNCATE before yielding (not after) so a failing test leaves data
    inspectable until the next run. The schema itself is preserved across
    the whole session by the bootstrap DDL fixture.
    """
    from auth.roles import reconcile_templates

    _truncate_all(test_engine)
    reconcile_templates(test_engine)
    with test_engine.connect() as conn:
        yield conn


@pytest.fixture
def bound_engine(test_engine: Engine, db_conn: Connection) -> Engine:
    """Alias for ``test_engine`` — kept for naming symmetry with services that
    take an ``engine=`` kwarg. The TRUNCATE in ``db_conn`` already isolates.
    """
    _ = db_conn  # keep dependency on db_conn so TRUNCATE runs first
    return test_engine


def add_principal(conn: Connection, id: UUID, name: str, role: str | None) -> None:
    """Insert principal ``name`` and, unless ``role`` is ``None``, their
    assignment to role ``role`` in agno's role store, on ``conn``."""
    from auth.roles import grouping, role_slug
    from db.tables import principals

    conn.execute(insert(principals).values(id=id, name=name))
    if role is not None:
        conn.execute(insert(grouping()).values(subject=name, role=role_slug(role)))
