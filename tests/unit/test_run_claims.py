"""``app.run_claims``: claims take connections from a capped pool of their
own, never the request pool, and a claim over the cap is refused at once
(503 ``run_continue_busy`` on the continue routes); one person's claims are
capped below the pool (429 ``run_continue_limit``); a claim the same task
already holds is the held one.

The Postgres path runs on a SQLite file presented as the claims pool, with
the advisory-lock statements replaced by a no-op query.
"""

from __future__ import annotations

import asyncio
from contextvars import Context
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import app.run_claims as run_claims
from app.run_claims import (
    ClaimsBusy,
    ContinueClaimMiddleware,
    RunClaim,
    RunClaimed,
    TooManyClaims,
)

CAP = 2


@pytest.fixture
def main_engine() -> Engine:
    """The request pool: a Postgres engine (no connection is ever made)."""
    return create_engine(
        "postgresql+psycopg://user:secret@db.invalid/ixora",
        pool_size=CAP,
        max_overflow=0,
    )


@pytest.fixture
def claims_engine(
    tmp_path: Path, main_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Engine:
    small = create_engine(
        f"sqlite:///{tmp_path / 'claims.db'}",
        pool_size=CAP,
        max_overflow=0,
        pool_timeout=0.2,
    )
    monkeypatch.setattr(
        run_claims, "get_postgres_db", lambda: SimpleNamespace(db_engine=main_engine)
    )
    monkeypatch.setattr(run_claims, "_claims_engine", lambda engine: small)
    monkeypatch.setattr(run_claims, "_LOCK", text("SELECT 1"))
    monkeypatch.setattr(run_claims, "_UNLOCK", text("SELECT 1"))
    return small


def test_the_claims_pool_is_its_own_and_capped(main_engine: Engine) -> None:
    claims = run_claims._claims_engine(main_engine)

    assert claims is not main_engine
    assert claims is run_claims._claims_engine(main_engine)
    assert claims.url == main_engine.url
    assert claims.url.password == "secret"
    assert claims.pool.size() == run_claims.CLAIM_CONNECTIONS  # type: ignore[attr-defined]
    assert claims.pool._max_overflow == 0  # type: ignore[attr-defined]
    assert claims.pool._timeout == run_claims._CLAIM_WAIT_SECONDS  # type: ignore[attr-defined]


def test_claims_over_the_cap_are_refused_and_leave_the_request_pool_alone(
    main_engine: Engine, claims_engine: Engine
) -> None:
    async def scenario() -> None:
        held = [RunClaim(f"run-{i}") for i in range(CAP)]
        for claim in held:
            await claim.acquire()
        assert claims_engine.pool.checkedout() == CAP  # type: ignore[attr-defined]
        assert main_engine.pool.checkedout() == 0  # type: ignore[attr-defined]

        with pytest.raises(ClaimsBusy):
            await RunClaim("one-more").acquire()

        await held[0].release()
        await (await _claimed("one-more")).release()
        for claim in held[1:]:
            await claim.release()
        assert claims_engine.pool.checkedout() == 0  # type: ignore[attr-defined]

    asyncio.run(scenario())


async def _claimed(run_id: str, user_id: str | None = None) -> RunClaim:
    claim = RunClaim(run_id, user_id)
    await claim.acquire()
    return claim


def test_a_continue_over_the_cap_gets_503(
    claims_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        run_claims, "_readable_run", lambda run_id, request: {"status": "PAUSED"}
    )

    async def continued(request: Request) -> PlainTextResponse:
        return PlainTextResponse("continued")

    app = ContinueClaimMiddleware(
        Starlette(
            routes=[
                Route("/agents/a/runs/{run_id}/continue", continued, methods=["POST"])
            ]
        )
    )
    held = [run_claims._lock(claims_engine, f"run-{i}") for i in range(CAP)]
    try:
        response = TestClient(app).post(
            "/agents/a/runs/r/continue", data={"tools": "[]"}
        )
    finally:
        for connection in held:
            run_claims._unlock(connection, "")

    assert response.status_code == 503, response.text
    assert response.json()["error_id"] == "run_continue_busy"
    assert response.headers["retry-after"] == "1"
    assert TestClient(app).post("/agents/a/runs/r/continue").text == "continued"


def test_a_claim_the_task_holds_is_the_held_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ixora Assistant claims the child run, then continues it through agno's
    claimed service: the inner claim is the held one, and its release does
    not give the outer one back. Another request is still refused."""
    monkeypatch.setattr(
        run_claims, "get_postgres_db", lambda: SimpleNamespace(db_engine=None)
    )

    async def another_request() -> None:
        await RunClaim("child").acquire()

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        async with RunClaim("child"):
            async with RunClaim("child"):
                pass
            with pytest.raises(RunClaimed):
                await loop.create_task(another_request(), context=Context())
        await (await _claimed("child")).release()

    asyncio.run(scenario())


def test_one_person_holds_at_most_their_cap_of_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A person at the cap is refused before a pool connection is taken;
    another person still claims, and a released claim frees a slot."""
    monkeypatch.setattr(
        run_claims, "get_postgres_db", lambda: SimpleNamespace(db_engine=None)
    )
    cap = run_claims.CLAIMS_PER_PERSON
    assert 2 <= cap < run_claims.CLAIM_CONNECTIONS / 2

    async def scenario() -> None:
        held = [RunClaim(f"run-{i}", "mallory") for i in range(cap)]
        for claim in held:
            await claim.acquire()
        with pytest.raises(TooManyClaims):
            await RunClaim("one-more", "mallory").acquire()
        await (await _claimed("theirs", "alice")).release()
        await held[0].release()
        await (await _claimed("one-more", "mallory")).release()
        for claim in held[1:]:
            await claim.release()
        assert not run_claims._HELD_BY_PERSON

    asyncio.run(scenario())


def test_a_continue_over_the_persons_cap_gets_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        run_claims, "get_postgres_db", lambda: SimpleNamespace(db_engine=None)
    )
    monkeypatch.setattr(
        run_claims, "_readable_run", lambda run_id, request: {"status": "PAUSED"}
    )

    async def continued(request: Request) -> PlainTextResponse:
        return PlainTextResponse("continued")

    class AsMallory:
        def __init__(self, app: ContinueClaimMiddleware) -> None:
            self.app = app

        async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
            scope.setdefault("state", {})["user_id"] = "mallory"
            await self.app(scope, receive, send)

    app = AsMallory(
        ContinueClaimMiddleware(
            Starlette(
                routes=[
                    Route(
                        "/agents/a/runs/{run_id}/continue", continued, methods=["POST"]
                    )
                ]
            )
        )
    )

    async def hold() -> list[RunClaim]:
        return [
            await _claimed(f"run-{i}", "mallory")
            for i in range(run_claims.CLAIMS_PER_PERSON)
        ]

    held = asyncio.run(hold())
    try:
        response = TestClient(app).post("/agents/a/runs/r/continue")
    finally:
        for claim in held:
            asyncio.run(claim.release())

    assert response.status_code == 429, response.text
    assert response.json()["error_id"] == "run_continue_limit"
    assert response.headers["retry-after"] == "1"
    assert TestClient(app).post("/agents/a/runs/r/continue").text == "continued"
