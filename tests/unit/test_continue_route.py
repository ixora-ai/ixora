"""The claim around agno's ``continue_paused_run`` (MCP ``continue_run``,
A2A) publishes the route a paused agent run was overridden on, as the REST
continue's guard does, and refuses the continue when the override's
connection is gone or its owner is disabled (no database: the claim, the
override row and the connections are fakes)."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent

import app.run_claims as run_claims
import connections.service as connections_mod
import runtime.guard as guard
import runtime.override as override
from auth.context import current_principal
from auth.principals import Principal

MINE = uuid4()
DEVUSER = Principal(uuid4(), "devuser", "member", False)


@pytest.fixture
def paused(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Run ``r1`` of ``sales`` paused with ``shop`` overridden to ``MINE``."""
    state: dict[str, Any] = {"owner_disabled": False, "known": True}

    @contextlib.asynccontextmanager
    async def no_claim(run_id: str, user_id: str | None = None) -> Any:
        yield None

    monkeypatch.setattr(run_claims, "RunClaim", no_claim)
    monkeypatch.setattr(
        override, "_read", lambda run_id: override._Row("sales", {"shop": MINE})
    )
    monkeypatch.setattr(
        guard,
        "_paused_run_metadata",
        lambda run_id, session_id, user_id: {override.OVERRIDE_MARKER: True},
    )

    def by_ids(ids: Any) -> dict[Any, Any]:
        if not state["known"]:
            return {}
        return {
            MINE: SimpleNamespace(
                scope="personal",
                owner_disabled=state["owner_disabled"],
                name="my_shop",
                owner="devuser",
            )
        }

    monkeypatch.setattr(
        connections_mod,
        "get_connections_service",
        lambda: SimpleNamespace(by_ids=by_ids),
    )
    token = current_principal.set(DEVUSER)
    yield state
    current_principal.reset(token)


async def test_an_mcp_continue_runs_on_the_route_it_paused_on(
    paused: dict[str, Any],
) -> None:
    seen: list[Any] = []

    async def continue_paused_run(component: Any, *, run_id: str, **_: Any) -> str:
        seen.append(override.run_route.get())
        return "done"

    wrapped = run_claims.claimed(continue_paused_run)
    agent = Agent(id="sales", name="Sales")
    assert await wrapped(agent, run_id="r1", session_id="s1", user_id="devuser") == (
        "done"
    )
    [route] = seen
    assert route is not None and route.agent_id == "sales"
    assert dict(route.overrides) == {"shop": MINE}
    assert override.run_route.get() is None  # reset after the continue


@pytest.mark.parametrize(
    ("change", "error_id"),
    [
        ({"known": False}, "override_connection_gone"),
        ({"owner_disabled": True}, "connection_owner_disabled"),
    ],
)
async def test_an_mcp_continue_is_refused_as_the_rest_one_is(
    paused: dict[str, Any], change: dict[str, Any], error_id: str
) -> None:
    paused.update(change)
    ran: list[int] = []

    async def continue_paused_run(component: Any, **_: Any) -> None:
        ran.append(1)

    wrapped = run_claims.claimed(continue_paused_run)
    with pytest.raises(run_claims.ContinueRefused, match=f"^{error_id}: "):
        await wrapped(Agent(id="sales"), run_id="r1", session_id="s1", user_id="u")
    assert ran == []
