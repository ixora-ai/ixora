"""Unit coverage for ``migrate_databases()``'s two load-bearing properties.

Both exist because of how the helper is *called*, not what it migrates, so
neither is visible to the integration tier:

1. **It must survive being called from inside a running event loop.** Entry
   points invoke it at module import, and uvicorn imports the ASGI app from
   within its own loop, where a bare ``asyncio.run`` raises ``RuntimeError``.
   The helper escapes to a worker thread to get a fresh loop. A later
   "simplification" back to ``asyncio.run(...)`` would leave every test green
   and break every container boot.

2. **A migration failure must propagate.** The whole point of migrating at boot
   is to stop a database in an unknown shape from serving 500s behind a green
   ``/health``; a swallowed exception restores exactly the failure this was
   written to prevent.

``MigrationManager`` and ``create_knowledge_entries`` are patched out, so no
database is touched.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest


class _RecordingManager:
    """Stand-in for ``agno.db.migrations.manager.MigrationManager``."""

    calls: list[tuple[Any, dict[str, Any]]] = []
    raises: Exception | None = None

    def __init__(self, db: Any) -> None:
        self._db = db

    async def up(self, **kwargs: Any) -> None:
        type(self).calls.append((self._db, kwargs))
        exc = type(self).raises
        if exc is not None:
            raise exc


@pytest.fixture
def patched(monkeypatch: pytest.MonkeyPatch):
    """Patch the helper's collaborators; yield the recording manager."""
    import db.migrate as migrate
    import filesystems.stores
    import registry.databases
    import skills.store

    _RecordingManager.calls = []
    _RecordingManager.raises = None
    monkeypatch.setattr(migrate, "MigrationManager", _RecordingManager)
    monkeypatch.setattr(migrate, "get_postgres_db", lambda: "main-db")
    # The learning namespace rename, right after agno's migrations.
    monkeypatch.setattr(
        migrate,
        "rename_learning_namespace",
        lambda db=None: _RecordingManager.calls.append(("learning", {})),
    )
    # agno's authorization tables, created after its migrations.
    monkeypatch.setattr(
        migrate,
        "ensure_authz_tables",
        lambda db=None: _RecordingManager.calls.append(("authz", {})),
    )
    # agno 3.2's metrics tables, created after the authz tables.
    monkeypatch.setattr(
        migrate,
        "ensure_metrics_tables",
        lambda db=None: _RecordingManager.calls.append(("metrics", {})),
    )
    # agno 3.2's Company, job-queue and file-store tables, after the metrics.
    monkeypatch.setattr(
        migrate,
        "ensure_company_tables",
        lambda db=None: _RecordingManager.calls.append(("company", {})),
    )
    # Ixora-owned DDL runs after the agno migrations on a real engine; this
    # tier has no Postgres, so stub it out (skills.store is imported lazily).
    monkeypatch.setattr(migrate, "ensure_ixora_tables", lambda engine: None)
    monkeypatch.setattr(skills.store, "migrate_skills_table", lambda engine: None)
    monkeypatch.setattr(filesystems.stores, "ensure_reserved", lambda: None)
    # ``_migrate_databases`` imports this lazily, so patch it at the source.
    monkeypatch.setattr(registry.databases, "create_knowledge_entries", lambda: [])
    return _RecordingManager


def test_runs_from_inside_a_running_event_loop(patched) -> None:
    """The uvicorn case: called from a coroutine, it must still complete.

    ``asyncio.run`` raises ``RuntimeError: asyncio.run() cannot be called from a
    running event loop`` here, so this fails the moment the thread-pool escape
    in ``migrate_databases`` is removed.
    """
    from db.migrate import migrate_databases

    async def _boot() -> None:
        migrate_databases()

    asyncio.run(_boot())

    assert patched.calls == [
        ("main-db", {}),
        ("learning", {}),
        ("authz", {}),
        ("metrics", {}),
        ("company", {}),
    ]


def test_runs_without_a_loop(patched) -> None:
    """Booting with no running event loop (a plain import of ``app.main``) still
    works."""
    from db.migrate import migrate_databases

    migrate_databases()

    assert patched.calls == [
        ("main-db", {}),
        ("learning", {}),
        ("authz", {}),
        ("metrics", {}),
        ("company", {}),
    ]


def test_migration_failure_stops_boot(patched) -> None:
    """A failing migration must reach the caller, not be swallowed.

    Raised inside the worker thread, so this also pins that the thread's
    exception is re-raised by ``Future.result()`` rather than lost.
    """
    from db.migrate import migrate_databases

    patched.raises = RuntimeError("schema is in an unknown shape")

    with pytest.raises(RuntimeError, match="unknown shape"):
        migrate_databases()


def test_migration_failure_propagates_out_of_a_running_loop(patched) -> None:
    """Same, on the path deployments actually take."""
    from db.migrate import migrate_databases

    patched.raises = RuntimeError("schema is in an unknown shape")

    async def _boot() -> None:
        migrate_databases()

    with pytest.raises(RuntimeError, match="unknown shape"):
        asyncio.run(_boot())


def test_contents_db_is_migrated_as_knowledge(
    patched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each knowledge base's contents DB is migrated with ``table_type='knowledge'``.

    A contents wrapper exposes only ``knowledge_table``; without the explicit
    table type the manager looks for tables it does not have.
    """
    import registry.databases
    from db.migrate import migrate_databases

    class _Knowledge:
        contents_db = "contents-db"
        vector_db = None  # not a PgVector, so the vector DDL is skipped

    monkeypatch.setattr(
        registry.databases, "create_knowledge_entries", lambda: [_Knowledge()]
    )

    migrate_databases()

    assert patched.calls == [
        ("main-db", {}),
        ("contents-db", {"table_type": "knowledge"}),
        ("learning", {}),
        ("authz", {}),
        ("metrics", {}),
        ("company", {}),
    ]


def test_skills_table_is_migrated_at_boot(patched, monkeypatch) -> None:
    """The one-time skills upgrade (rows to scopes, the per-namespace unique
    index) runs here, under the boot lock, not each time a store is built."""
    import db.migrate as migrate
    import skills.store
    from db.migrate import migrate_databases

    migrated: list[object] = []
    monkeypatch.setattr(migrate, "get_engine", lambda: "engine")
    monkeypatch.setattr(skills.store, "migrate_skills_table", migrated.append)

    migrate_databases()

    assert migrated == ["engine"]


def test_authz_tables_come_before_the_ixora_schema(
    patched, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``ixora`` sync's role move writes to agno's grouping and audit
    tables, so they exist first."""
    import db.migrate as migrate
    import filesystems.stores
    from db.migrate import migrate_databases

    monkeypatch.setattr(
        migrate,
        "ensure_ixora_tables",
        lambda engine: patched.calls.append(("ixora", {})),
    )
    monkeypatch.setattr(
        filesystems.stores,
        "ensure_reserved",
        lambda: patched.calls.append(("notes", {})),
    )

    migrate_databases()

    # The instance's notes store is made once its table exists.
    assert patched.calls[-6:] == [
        ("learning", {}),
        ("authz", {}),
        ("metrics", {}),
        ("company", {}),
        ("ixora", {}),
        ("notes", {}),
    ]


def test_ensure_authz_tables_touches_each_table_under_the_sync_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two processes booting against one fresh database would both create
    them; the lock is held around every call."""
    from contextlib import contextmanager

    from db.migrate import ensure_authz_tables
    from db.tables import SYNC_LOCK_KEY

    class Db:
        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []
            self.db_engine = self

        @contextmanager
        def begin(self) -> Any:
            yield self
            self.calls.append(("commit", {}))

        def execute(self, statement: Any) -> None:
            self.calls.append(("lock", statement.compile().params))

        def __getattr__(self, name: str) -> object:
            return lambda *args, **kwargs: self.calls.append((name, kwargs))

    db = Db()
    ensure_authz_tables(db)  # type: ignore[arg-type]

    [(_, params)] = [call for call in db.calls if call[0] == "lock"]
    assert list(params.values()) == [SYNC_LOCK_KEY]
    assert db.calls[1:] == [
        ("authz_name_is_role", {}),
        ("list_authz_role_meta", {}),
        ("count_authz_users", {}),
        ("count_authz_audit_events", {}),
        ("count_authz_audit_events", {"decisions": True}),
        (
            "_get_table",
            {"table_type": "service_accounts", "create_table_if_not_found": True},
        ),
        ("commit", {}),
    ]


def test_ensure_metrics_tables_creates_each_table_under_the_sync_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno 3.2 creates its metrics tables on first use; boot creates them
    first, under the same lock as the authz tables."""
    from contextlib import contextmanager

    from db.migrate import ensure_metrics_tables
    from db.tables import SYNC_LOCK_KEY

    class Db:
        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []
            self.db_engine = self

        @contextmanager
        def begin(self) -> Any:
            yield self
            self.calls.append(("commit", {}))

        def execute(self, statement: Any) -> None:
            self.calls.append(("lock", statement.compile().params))

        def _get_table(self, **kwargs: Any) -> None:
            self.calls.append(("_get_table", kwargs))

    db = Db()
    ensure_metrics_tables(db)  # type: ignore[arg-type]

    [(_, params)] = [call for call in db.calls if call[0] == "lock"]
    assert list(params.values()) == [SYNC_LOCK_KEY]
    assert db.calls[1:] == [
        *(
            ("_get_table", {"table_type": t, "create_table_if_not_found": True})
            for t in ("component_metrics", "aggregate_metrics", "metrics_refreshes")
        ),
        ("commit", {}),
    ]


def test_ensure_company_tables_creates_each_table_under_the_sync_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno 3.2 creates its Company, job-queue and file-store tables on first
    use; boot creates them first, under the same lock."""
    from contextlib import contextmanager

    import agno.fs.db

    from db.migrate import ensure_company_tables
    from db.tables import SYNC_LOCK_KEY

    class Db:
        def __init__(self) -> None:
            self.calls: list[tuple[str, object]] = []
            self.db_engine = self

        @contextmanager
        def begin(self) -> Any:
            yield self
            self.calls.append(("commit", {}))

        def execute(self, statement: Any) -> None:
            self.calls.append(("lock", statement.compile().params))

        def _get_table(self, **kwargs: Any) -> None:
            self.calls.append(("_get_table", kwargs))

        def ensure_jobs_table(self) -> None:
            self.calls.append(("jobs", {}))

    db = Db()

    class FileSystem:
        def __init__(self, db: Db) -> None:
            self.db = db

        def _ensure_table(self) -> None:
            self.db.calls.append(("fs", {}))

    monkeypatch.setattr(agno.fs.db, "DbFileSystem", FileSystem)
    # It reads the catalog of a real database (tests/integration/test_db_migrate.py).
    monkeypatch.setattr("db.migrate.ensure_findings_index", lambda db: None)
    ensure_company_tables(db)  # type: ignore[arg-type]

    [(_, params)] = [call for call in db.calls if call[0] == "lock"]
    assert list(params.values()) == [SYNC_LOCK_KEY]
    assert db.calls[1:] == [
        *(
            ("_get_table", {"table_type": t, "create_table_if_not_found": True})
            for t in (
                "company",
                "goals",
                "sources",
                "projects",
                "tasks",
                "tool_results",
            )
        ),
        ("jobs", {}),
        ("fs", {}),
        ("commit", {}),
    ]


@pytest.mark.parametrize(
    "ensure",
    ["ensure_authz_tables", "ensure_metrics_tables", "ensure_company_tables"],
)
def test_boot_asks_agno_only_for_table_types_it_has(
    ensure: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``PostgresDb._get_table`` raises ``ValueError`` for a table type it
    does not know, after ``MigrationManager`` has committed: agno 3.3 renamed
    ``products`` to ``goals``. The fake databases above accept any name, so
    this reads the names out of agno's own ``_get_table``."""
    import inspect
    from contextlib import contextmanager

    import agno.fs.db
    from agno.db.postgres import PostgresDb

    import db.migrate as migrate

    known = inspect.getsource(PostgresDb._get_table)

    class Db:
        db_engine: Any = None

        def __init__(self) -> None:
            self.asked: list[str] = []
            self.db_engine = self

        @contextmanager
        def begin(self) -> Any:
            yield self

        def execute(self, statement: Any) -> None:
            pass

        def _get_table(self, table_type: str, **kwargs: Any) -> None:
            self.asked.append(table_type)

        def __getattr__(self, name: str) -> Any:
            return lambda *args, **kwargs: None

    monkeypatch.setattr(
        agno.fs.db,
        "DbFileSystem",
        lambda db: SimpleNamespace(_ensure_table=lambda: None),
    )
    monkeypatch.setattr(migrate, "ensure_findings_index", lambda db: None)
    db = Db()
    getattr(migrate, ensure)(db)
    assert db.asked
    for table_type in db.asked:
        assert f'table_type == "{table_type}"' in known, table_type


@pytest.mark.parametrize(("argv", "created"), [(["--check"], 0), ([], 1)])
def test_the_command_creates_the_authz_tables_unless_checking(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], created: int
) -> None:
    import db.migrate as migrate

    calls: list[object] = []
    monkeypatch.setattr(migrate, "get_engine", lambda: "engine")
    monkeypatch.setattr(
        migrate, "ensure_authz_tables", lambda db=None: calls.append(db)
    )
    monkeypatch.setattr(migrate, "ensure_company_tables", lambda db=None: None)
    monkeypatch.setattr(migrate, "ixora_schema_drift", lambda engine: [])
    monkeypatch.setattr(migrate, "sync_ixora_tables", lambda engine: None)

    assert migrate.main(argv) == 0
    assert len(calls) == created
