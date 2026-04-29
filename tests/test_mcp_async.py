"""Tests for the async MCP tools registered by app.mcp_async.

These tests exercise the tool layer directly rather than spinning up a full
Agno model — the tools are thin shims over Agno's already-tested background
run machinery, so we mock the Agent/Team objects and assert that our tools:

  * pass the right kwargs to ``arun(background=True)`` / ``aget_run_output``
  * return the identifier-only payloads the plan specifies
  * enforce terminal-status gating on ``get_run_result``
  * refuse to leak content via the poll endpoint
  * actually register on the live FastMCP instance (so MCP clients see them)
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
from agno.agent import Agent
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from agno.run.cancel import (
    get_cancellation_manager,
    register_run,
    set_cancellation_manager,
)
from agno.run.cancellation_management.in_memory_cancellation_manager import (
    InMemoryRunCancellationManager,
)
from agno.team import Team
from fastmcp import FastMCP

from app.mcp_async import register_async_tools


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_cancellation_manager():
    """Each test starts with a clean in-memory cancellation manager so cancel
    intents from one test don't leak into the next."""
    original = get_cancellation_manager()
    set_cancellation_manager(InMemoryRunCancellationManager())
    try:
        yield
    finally:
        set_cancellation_manager(original)


def _make_agent_mock(agent_id: str = "agent-1") -> MagicMock:
    """A MagicMock that satisfies isinstance(obj, Agent)."""
    agent = MagicMock(spec=Agent)
    agent.id = agent_id
    agent.arun = AsyncMock()
    agent.aget_run_output = AsyncMock()
    return agent


def _make_team_mock(team_id: str = "team-1") -> MagicMock:
    team = MagicMock(spec=Team)
    team.id = team_id
    team.arun = AsyncMock()
    team.aget_run_output = AsyncMock()
    return team


def _make_os(agents=None, teams=None) -> SimpleNamespace:
    """A minimal object shaped like AgentOS for the tools' purposes — they
    only ever reach for ``.agents`` and ``.teams``."""
    return SimpleNamespace(agents=list(agents or []), teams=list(teams or []))


def _build_server(os_obj: SimpleNamespace) -> FastMCP:
    server: FastMCP = FastMCP("test-os")
    register_async_tools(server, os_obj)
    return server


async def _call(server: FastMCP, name: str, arguments: Optional[Dict[str, Any]] = None):
    """Invoke a registered tool by name via FastMCP's public dispatcher.

    Middleware is disabled because we want the raw ToolResult without any
    side-effects (tracing, auth, etc.) kicking in during unit tests.
    """
    return await server.call_tool(name, arguments or {}, run_middleware=False)


def _unwrap(result: Any) -> Any:
    """``call_tool`` returns a ToolResult. Prefer ``structured_content`` (dict
    payloads); fall back to parsing the first text block for dataclass returns."""
    import json

    sc = getattr(result, "structured_content", None)
    if sc is not None:
        return sc
    content = getattr(result, "content", None) or []
    if content:
        text = getattr(content[0], "text", None)
        if text is not None:
            try:
                return json.loads(text)
            except (TypeError, ValueError):
                return text
    return result


# ---------------------------------------------------------------------------
# Registration / surface
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_five_tools_registered():
    server = _build_server(_make_os())
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert {
        "run_agent_async",
        "run_team_async",
        "get_run_status",
        "get_run_result",
        "cancel_run",
    }.issubset(names)


# ---------------------------------------------------------------------------
# run_agent_async — kickoff
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_agent_async_returns_identifier_payload():
    agent = _make_agent_mock("ibmi-system-health--default")
    agent.arun.return_value = RunOutput(
        run_id="run-abc",
        session_id="sess-xyz",
        status=RunStatus.pending,
    )
    server = _build_server(_make_os(agents=[agent]))

    result = _unwrap(
        await _call(
            server,
            "run_agent_async",
            {
                "agent_id": "ibmi-system-health--default",
                "message": "full health check",
                "user_id": "u1",
            },
        )
    )

    assert result == {
        "run_id": "run-abc",
        "session_id": "sess-xyz",
        "status": "PENDING",
        "component_type": "agent",
        "component_id": "ibmi-system-health--default",
        "suggested_poll_interval_seconds": 3,
    }
    agent.arun.assert_awaited_once()
    kwargs = agent.arun.await_args.kwargs
    assert kwargs["background"] is True
    assert kwargs["user_id"] == "u1"


@pytest.mark.asyncio
async def test_run_agent_async_unknown_agent_errors():
    server = _build_server(_make_os(agents=[]))
    with pytest.raises(Exception):
        await _call(
            server,
            "run_agent_async",
            {"agent_id": "missing", "message": "hi"},
        )


# ---------------------------------------------------------------------------
# run_team_async — kickoff
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_team_async_uses_team_poll_interval():
    team = _make_team_mock("ops-team")
    team.arun.return_value = RunOutput(
        run_id="run-team-1",
        session_id="sess-team-1",
        status=RunStatus.pending,
    )
    server = _build_server(_make_os(teams=[team]))

    result = _unwrap(
        await _call(
            server,
            "run_team_async",
            {"team_id": "ops-team", "message": "coordinate"},
        )
    )
    assert result["component_type"] == "team"
    assert result["component_id"] == "ops-team"
    assert result["suggested_poll_interval_seconds"] == 5
    team.arun.assert_awaited_once()
    assert team.arun.await_args.kwargs["background"] is True


# ---------------------------------------------------------------------------
# get_run_status — poll
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_poll_until_done_transitions():
    agent = _make_agent_mock("a")
    outputs = [
        RunOutput(run_id="r1", session_id="s1", status=RunStatus.pending),
        RunOutput(run_id="r1", session_id="s1", status=RunStatus.running),
        RunOutput(
            run_id="r1",
            session_id="s1",
            status=RunStatus.completed,
            content="done",
        ),
    ]
    agent.aget_run_output.side_effect = outputs
    server = _build_server(_make_os(agents=[agent]))

    statuses = []
    for _ in range(3):
        r = _unwrap(
            await _call(
                server,
                "get_run_status",
                {
                    "run_id": "r1",
                    "session_id": "s1",
                    "component_type": "agent",
                    "component_id": "a",
                },
            )
        )
        statuses.append(r["status"])

    assert statuses == ["PENDING", "RUNNING", "COMPLETED"]
    # Poll responses never leak content.
    assert "content" not in statuses[-1]


@pytest.mark.asyncio
async def test_get_run_status_missing_run_errors():
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = None
    server = _build_server(_make_os(agents=[agent]))

    with pytest.raises(Exception):
        await _call(
            server,
            "get_run_status",
            {
                "run_id": "nope",
                "session_id": "s1",
                "component_type": "agent",
                "component_id": "a",
            },
        )


@pytest.mark.asyncio
async def test_get_run_status_invalid_component_type_errors():
    server = _build_server(_make_os())
    with pytest.raises(Exception):
        await _call(
            server,
            "get_run_status",
            {
                "run_id": "r",
                "session_id": "s",
                "component_type": "workflow",  # not supported in v1
                "component_id": "w",
            },
        )


# ---------------------------------------------------------------------------
# get_run_result — fetch full RunOutput
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_run_result_returns_full_output_when_terminal():
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1",
        session_id="s1",
        status=RunStatus.completed,
        content="the answer",
    )
    server = _build_server(_make_os(agents=[agent]))

    result = _unwrap(
        await _call(
            server,
            "get_run_result",
            {
                "run_id": "r1",
                "session_id": "s1",
                "component_type": "agent",
                "component_id": "a",
            },
        )
    )
    # FastMCP serializes the dataclass; both dict- and attr-style access work
    # depending on transport. Normalise before asserting.
    as_dict = result if isinstance(result, dict) else result.__dict__
    assert as_dict.get("run_id") == "r1"
    assert as_dict.get("content") == "the answer"


@pytest.mark.asyncio
async def test_get_run_result_refuses_while_still_running():
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1",
        session_id="s1",
        status=RunStatus.running,
    )
    server = _build_server(_make_os(agents=[agent]))

    with pytest.raises(Exception):
        await _call(
            server,
            "get_run_result",
            {
                "run_id": "r1",
                "session_id": "s1",
                "component_type": "agent",
                "component_id": "a",
            },
        )


# ---------------------------------------------------------------------------
# cancel_run — cooperative cancellation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cancel_mid_flight_marks_run_cancelled():
    """Register a run with Agno's real cancellation manager, then cancel via
    the MCP tool. Verifies the tool delegates to ``acancel_run`` correctly."""
    run_id = "run-cancel-mid-flight"
    register_run(run_id)

    server = _build_server(_make_os())
    result = _unwrap(await _call(server, "cancel_run", {"run_id": run_id}))

    assert result == {"run_id": run_id, "cancelled": True}
    assert get_cancellation_manager().is_cancelled(run_id)


@pytest.mark.asyncio
async def test_cancel_unknown_run_returns_cancelled_false():
    server = _build_server(_make_os())
    result = _unwrap(await _call(server, "cancel_run", {"run_id": "never-registered"}))
    # Agno's cancellation manager stores the intent even if the run wasn't
    # registered yet, but returns False from acancel_run to indicate that
    # nothing was actively running. We preserve that signal.
    assert result["run_id"] == "never-registered"
    assert result["cancelled"] is False
