"""``app._boot.warn_pinned_jobs`` against agno's jobs table.

agno's worker claims only jobs stamped with its own ``deployment_id`` or none,
so once ``IXORA_SYSTEM_ID`` changes on a database the old id's queued and
paused jobs wait forever. The boot names them. The rows live in a schema of
their own, dropped afterwards.
"""

from __future__ import annotations

from collections.abc import Iterator
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from sqlalchemy import text
from sqlalchemy.engine import Engine

import app._boot as boot_module


@pytest.fixture
def db(test_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[PostgresDb]:
    schema = f"pinned_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    db.ensure_jobs_table()
    monkeypatch.setattr(boot_module, "get_postgres_db", lambda: db)
    monkeypatch.setattr(boot_module, "get_engine", lambda: test_engine)
    try:
        yield db
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def _job(db: PostgresDb, status: str, deployment_id: str | None) -> None:
    db.enqueue_job(
        {
            "id": uuid4().hex,
            "component_type": "agent",
            "job_type": "run",
            "deployment_id": deployment_id,
            "component_id": "probe",
            "session_id": uuid4().hex,
            "payload": {},
            "status": status,
            "attempt": 0,
            "max_attempts": 1,
            "available_at": 0,
            "created_at": 0,
        }
    )


def test_jobs_pinned_to_another_instance_id_are_named(
    db: PostgresDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    warned: list[str] = []
    monkeypatch.setattr(boot_module, "log_warning", warned.append)
    _job(db, "queued", "queue-ops-a")
    _job(db, "queued", "queue-ops-b")  # this instance's own
    _job(db, "queued", None)  # every worker claims it
    _job(db, "completed", "queue-ops-a")  # not waiting

    boot_module.warn_pinned_jobs("queue-ops-b")
    [warning] = warned
    assert warning.startswith(
        "1 queued or paused background run(s) are pinned to instance id "
        "'queue-ops-a', and this instance (queue-ops-b) does not claim them"
    )

    warned.clear()
    boot_module.warn_pinned_jobs(None)  # IXORA_SYSTEM_ID unset
    assert [w.split(",")[0] for w in warned] == [
        "1 queued or paused background run(s) are pinned to instance id 'queue-ops-a'",
        "1 queued or paused background run(s) are pinned to instance id 'queue-ops-b'",
    ]


def test_no_jobs_table_warns_nothing(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = PostgresDb(db_engine=test_engine, db_schema=f"absent_{uuid4().hex[:8]}")
    warned: list[str] = []
    monkeypatch.setattr(boot_module, "get_postgres_db", lambda: db)
    monkeypatch.setattr(boot_module, "get_engine", lambda: test_engine)
    monkeypatch.setattr(boot_module, "log_warning", warned.append)
    boot_module.warn_pinned_jobs("queue-ops-b")
    assert warned == []
