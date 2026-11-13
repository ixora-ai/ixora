"""``app.run_claims.RunClaim`` on Postgres: an advisory lock keyed on the run
id, held outside any transaction, that two engines (two API processes) cannot
both take, and that Postgres drops with the session that holds it."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Coroutine, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, create_engine

import app.run_claims as run_claims
from app.run_claims import RunClaim, RunClaimed


@pytest.fixture
def engines(test_engine: Engine) -> Iterator[tuple[Engine, Engine]]:
    """Two engines on the test database, as two API processes have."""
    first = create_engine(test_engine.url)
    second = create_engine(test_engine.url)
    yield first, second
    first.dispose()
    second.dispose()


def _on(monkeypatch: pytest.MonkeyPatch, engine: Engine) -> None:
    monkeypatch.setattr(
        run_claims, "get_postgres_db", lambda: SimpleNamespace(db_engine=engine)
    )


async def _claim(
    monkeypatch: pytest.MonkeyPatch, engine: Engine, run_id: str
) -> RunClaim:
    _on(monkeypatch, engine)
    claim = RunClaim(run_id)
    await claim.acquire()
    return claim


async def _as_another_request[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run ``coro`` as its own request: a claim is re-entrant within the task
    that holds it, so a competing continue starts with no claims held."""
    return await asyncio.create_task(coro, context=contextvars.Context())


def test_two_processes_cannot_both_claim_a_run(
    engines: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = engines
    run_id, other_run = str(uuid4()), str(uuid4())

    async def scenario() -> None:
        held = await _claim(monkeypatch, first, run_id)
        with pytest.raises(RunClaimed):
            await _as_another_request(_claim(monkeypatch, second, run_id))
        # Another run is claimed independently.
        await (await _claim(monkeypatch, second, other_run)).release()
        await held.release()
        await (await _claim(monkeypatch, second, run_id)).release()

    asyncio.run(scenario())


def test_a_claim_holds_no_transaction_open(
    engines: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A continue can run for minutes; its connection waits idle, not idle in
    a transaction."""
    first, second = engines
    run_id = str(uuid4())

    async def scenario() -> None:
        held = await _claim(monkeypatch, first, run_id)
        assert held._connection is not None
        pid = held._connection.execute(text("SELECT pg_backend_pid()")).scalar()
        with second.connect() as watcher:
            state = watcher.execute(
                text("SELECT state FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar()
        assert state == "idle"
        await held.release()

    asyncio.run(scenario())


def test_a_claim_ends_with_the_session_that_holds_it(
    engines: tuple[Engine, Engine], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process that dies mid-continue leaves no claim behind."""
    first, second = engines
    run_id = str(uuid4())

    async def scenario() -> None:
        held = await _claim(monkeypatch, first, run_id)
        assert held._connection is not None
        pid = held._connection.execute(text("SELECT pg_backend_pid()")).scalar()
        with second.connect() as killer:
            killer.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": pid})
            killer.commit()
        for _ in range(50):
            try:
                claim = await _as_another_request(_claim(monkeypatch, second, run_id))
            except RunClaimed:
                await asyncio.sleep(0.05)
                continue
            await claim.release()
            break
        else:
            raise AssertionError("the dead session's claim was never released")
        await held.release()  # its connection is gone: logged, invalidated

    asyncio.run(scenario())
