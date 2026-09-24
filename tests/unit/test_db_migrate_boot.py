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
    import registry.databases
    import skills.store

    _RecordingManager.calls = []
    _RecordingManager.raises = None
    monkeypatch.setattr(migrate, "MigrationManager", _RecordingManager)
    monkeypatch.setattr(migrate, "get_postgres_db", lambda: "main-db")
    # Ixora-owned DDL runs after the agno migrations on a real engine; this
    # tier has no Postgres, so stub it out (skills.store is imported lazily).
    monkeypatch.setattr(migrate, "ensure_ixora_tables", lambda engine: None)
    monkeypatch.setattr(skills.store, "migrate_skills_table", lambda engine: None)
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

    assert patched.calls == [("main-db", {})]


def test_runs_without_a_loop(patched) -> None:
    """Booting with no running event loop (a plain import of ``app.main``) still
    works."""
    from db.migrate import migrate_databases

    migrate_databases()

    assert patched.calls == [("main-db", {})]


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
