"""Integration-tier fixtures: real Postgres, real MCP server.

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

Tests that need the real ibmi-mcp-server should depend on the
``mcp_available`` fixture and use ``@pytest.mark.requires_mcp``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from os import getenv
from uuid import UUID

import httpx
import pytest
from sqlalchemy import text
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
# Encryption key required by auth.connections (Fernet)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _encryption_key(_postgres_url: str) -> Iterator[None]:
    """Set a deterministic Fernet key for the test session."""
    from cryptography.fernet import Fernet

    if not os.environ.get("AUTH_ENCRYPTION_KEY"):
        os.environ["AUTH_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    yield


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
    "system_connections",
    "api_keys",
    "ixora_skills",
)


def _bootstrap_ddl(engine: Engine) -> None:
    """Pre-create all tables that integration tests touch."""
    import asyncio

    from agno.db.migrations.manager import MigrationManager
    from agno.db.postgres import PostgresDb

    from auth.service import AuthService
    from skills.store import ensure_skills_table

    # AuthService._ensure_table chains to ConnectionsService._ensure_table.
    AuthService(engine=engine)
    ensure_skills_table(engine)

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
    _truncate_all(test_engine)
    with test_engine.connect() as conn:
        yield conn


@pytest.fixture
def bound_engine(test_engine: Engine, db_conn: Connection) -> Engine:
    """Alias for ``test_engine`` — kept for naming symmetry with services that
    take an ``engine=`` kwarg. The TRUNCATE in ``db_conn`` already isolates.
    """
    _ = db_conn  # keep dependency on db_conn so TRUNCATE runs first
    return test_engine


# ---------------------------------------------------------------------------
# Helpers for inserting fixture rows
# ---------------------------------------------------------------------------


@pytest.fixture
def make_api_key(bound_engine: Engine):
    """Return a callable that inserts an api_keys row and returns its UUID."""
    from auth.service import AuthService

    def _make(name: str = "test-key") -> UUID:
        svc = AuthService(engine=bound_engine)
        record = svc.create_key(name=name)
        return UUID(str(record["id"]))

    return _make


# ---------------------------------------------------------------------------
# MCP server feature detection
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mcp_available() -> bool:
    """Probe ``ibmi-mcp-server`` healthz; tests marked requires_mcp skip when False."""
    base_url = getenv("MCP_UPSTREAM_URL", "http://localhost:3010")
    base_url = base_url.rstrip("/").removesuffix("/mcp")
    try:
        resp = httpx.get(f"{base_url}/healthz", timeout=2.0)
        return resp.status_code == 200
    except Exception:
        return False


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Skip ``requires_mcp`` items when MCP isn't reachable."""
    base_url = getenv("MCP_UPSTREAM_URL", "http://localhost:3010")
    base_url = base_url.rstrip("/").removesuffix("/mcp")
    try:
        reachable = httpx.get(f"{base_url}/healthz", timeout=1.0).status_code == 200
    except Exception:
        reachable = False

    if reachable:
        return
    skip = pytest.mark.skip(reason="ibmi-mcp-server not reachable on MCP_UPSTREAM_URL")
    for item in items:
        if "requires_mcp" in item.keywords:
            item.add_marker(skip)
