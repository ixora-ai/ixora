"""Two boots against one database (``IXORA_DB_ISOLATION=shared``) run one at a
time: ``app._boot.boot`` holds a Postgres advisory lock around the schema DDL,
auth setup and builtin-skill seeding.

The first case runs stand-in steps that record whether two boots ever overlap.
The second runs the real ``ixora`` table DDL and skill seeding concurrently
from a dropped schema, the race the lock exists for.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

import app._boot as boot_module


def _twice_at_once(fn: Callable[[], None]) -> None:
    start = threading.Barrier(2)

    def run() -> None:
        start.wait()
        fn()

    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(run), pool.submit(run)]:
            future.result()


def test_concurrent_boots_do_not_overlap(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    inside = 0
    most = 0
    guard = threading.Lock()

    def step() -> None:
        nonlocal inside, most
        with guard:
            inside += 1
            most = max(most, inside)
        time.sleep(0.2)
        with guard:
            inside -= 1

    class Store:
        def seed_builtin(self, skills_dir: Path) -> int:
            return 0

    monkeypatch.setattr(boot_module, "migrate_databases", step)
    monkeypatch.setattr(boot_module, "refuse_default_db_password", lambda: None)
    monkeypatch.setattr(boot_module, "check_vault_on_boot", lambda: None)
    monkeypatch.setattr(boot_module, "bootstrap_auth", lambda: None)
    monkeypatch.setattr(boot_module, "get_skills_store", Store)

    _twice_at_once(boot_module.boot)

    assert most == 1


def test_concurrent_boots_create_the_tables_and_seed_once(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from db.tables import ensure_ixora_tables
    from skills.store import SkillsStore

    with test_engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS ixora CASCADE"))
        conn.execute(text("DELETE FROM ixora_skills WHERE scope = 'builtin'"))

    def migrate() -> None:
        ensure_ixora_tables(boot_module.get_engine())

    monkeypatch.setattr(boot_module, "migrate_databases", migrate)
    monkeypatch.setattr(boot_module, "refuse_default_db_password", lambda: None)
    monkeypatch.setattr(boot_module, "check_vault_on_boot", lambda: None)
    monkeypatch.setattr(boot_module, "bootstrap_auth", lambda: None)
    monkeypatch.setattr(
        boot_module, "get_skills_store", lambda: SkillsStore(boot_module.get_engine())
    )

    _twice_at_once(boot_module.boot)

    with test_engine.connect() as conn:
        tables = conn.execute(
            text("SELECT count(*) FROM pg_tables WHERE schemaname = 'ixora'")
        ).scalar_one()
        seeded = conn.execute(
            text(
                "SELECT name, count(*) FROM ixora_skills WHERE scope = 'builtin' GROUP BY name"
            )
        ).all()
    assert tables > 0
    assert seeded
    assert all(count == 1 for _, count in seeded)
