"""Tests for the async MCP tools registered by app.mcp_async.

These tests exercise the tool layer directly rather than spinning up a full
Agno model — the tools are thin shims over Agno's already-tested background
run machinery, so we mock the Agent/Team objects and assert that our tools:

  * pass the right kwargs to ``arun(background=True)`` / ``aget_run_output``
  * return the identifier-only payloads the plan specifies
  * enforce terminal-status gating on ``get_run_result``
  * surface PAUSED-run requirements in the shape ``continue_run`` expects
  * refuse to leak content via the poll endpoint
  * register through agno's custom-tool path (``MCPConfig(tools=...)``
    delegates to ``_register_custom_tool``), which hides ``user_id`` from
    the client-facing schema
  * apply the gates agno's built-in run tools apply, which agno does not add
    to a custom tool: the REST route's scopes, a per-request copy, a minted
    session that no other user owns, and runs read as the caller
  * leave each gate's decision on agno's decision trail, as agno's own tools do
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock

import pytest
from agno.agent import Agent
from agno.models.response import ToolExecution
from agno.os.mcp import _register_custom_tool
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from agno.run.requirement import RunRequirement
from agno.team import Team
from fastmcp import FastMCP
from fastmcp.server.http import _current_http_request
from starlette.requests import Request

from app.mcp_async import build_async_tools
from tests.fakes.audit_sink import RecordingSink

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_agent_mock(agent_id: str = "agent-1") -> MagicMock:
    """A MagicMock that satisfies isinstance(obj, Agent). agno resolves a
    per-request ``deep_copy()``; the mock returns itself so the tests see the
    calls, except where a test gives it a distinct copy."""
    agent = MagicMock(spec=Agent)
    agent.id = agent_id
    agent.db = None
    agent.arun = AsyncMock()
    agent.aget_run_output = AsyncMock()
    agent.deep_copy.return_value = agent
    return agent


def _make_team_mock(team_id: str = "team-1") -> MagicMock:
    team = MagicMock(spec=Team)
    team.id = team_id
    team.db = None
    team.arun = AsyncMock()
    team.aget_run_output = AsyncMock()
    team.deep_copy.return_value = team
    return team


def _make_os(agents=None, teams=None) -> SimpleNamespace:
    """A minimal object shaped like AgentOS for the tools' purposes: the
    component rosters, plus the db and registry agno's resolvers read."""
    return SimpleNamespace(
        agents=list(agents or []), teams=list(teams or []), db=None, registry=None
    )


@contextmanager
def _caller(
    scopes: List[str],
    user_id: str = "bob",
    isolation: bool = True,
    sink: Optional[RecordingSink] = None,
) -> Iterator[None]:
    """An authenticated /mcp request in flight, as agno's AuthMiddleware leaves
    ``request.state`` in token mode, where ``get_http_request()`` finds it.
    ``sink`` is the decision trail's sink, on the app's state as AgentOS puts
    it there."""
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": [],
            "app": SimpleNamespace(state=SimpleNamespace(authz_audit=sink)),
            "state": {
                "authenticated": True,
                "authorization_enabled": True,
                "user_isolation_enabled": isolation,
                "admin_scope": "agent_os:admin",
                "scopes": scopes,
                "user_id": user_id,
                "claims": {"jti": "key-1.abc123abc123"},
            },
        }
    )
    token = _current_http_request.set(request)
    try:
        yield
    finally:
        _current_http_request.reset(token)


def _build_server(os_obj: SimpleNamespace) -> FastMCP:
    """Register the tools exactly the way AgentOS does for
    ``MCPConfig(tools=...)`` — through ``_register_custom_tool`` — so
    the schema the client sees (``user_id`` hidden) matches production."""
    tools, bind = build_async_tools()
    server: FastMCP = FastMCP("test-os")
    for fn in tools:
        _register_custom_tool(server, fn)
    bind(os_obj)  # type: ignore[arg-type]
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


def _paused_run(run_id: str = "r1", session_id: str = "s1") -> RunOutput:
    """A PAUSED RunOutput carrying one unresolved confirmation requirement."""
    requirement = RunRequirement(
        tool_execution=ToolExecution(
            tool_call_id="tc1",
            tool_name="validate_and_run_sql",
            tool_args={"sql": "DELETE FROM SAMPLE.T"},
            requires_confirmation=True,
        )
    )
    return RunOutput(
        run_id=run_id,
        session_id=session_id,
        status=RunStatus.paused,
        requirements=[requirement],
    )


# ---------------------------------------------------------------------------
# Registration / surface
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_four_tools_registered_and_no_cancel_run():
    server = _build_server(_make_os())
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert {
        "run_agent_async",
        "run_team_async",
        "get_run_status",
        "get_run_result",
    }.issubset(names)
    # cancel_run is agno's built-in (with ownership checks) — we must not
    # shadow it with a custom tool.
    assert "cancel_run" not in names


@pytest.mark.asyncio
async def test_user_id_hidden_from_client_schema():
    """Agno's custom-tool identity injection strips ``user_id`` from the
    client-facing schema so callers cannot pass or spoof it."""
    server = _build_server(_make_os())
    tools = await server.list_tools()
    kickoff = next(t for t in tools if t.name == "run_agent_async")
    assert "user_id" not in kickoff.parameters.get("properties", {})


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
    # No HTTP identity in unit tests — injection resolves to None.
    assert kwargs["user_id"] is None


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
    as_dict = result if isinstance(result, dict) else result.__dict__
    assert as_dict.get("run_id") == "r1"
    assert as_dict.get("content") == "the answer"


@pytest.mark.asyncio
async def test_get_run_result_leaves_out_the_server_only_resume_state():
    """A tool call's resume_state stays in storage, as in agno's run routes."""
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1",
        session_id="s1",
        status=RunStatus.cancelled,
        tools=[
            ToolExecution(
                tool_call_id="c1",
                tool_name="ask",
                resume_state={"request_state": "sealed"},
                pause_source="mcp_elicitation",
            )
        ],
    )
    server = _build_server(_make_os(agents=[agent]))

    result = _unwrap(await _call(server, "get_run_result", _POLL_ARGS))

    (tool,) = result["tools"]
    assert tool["tool_name"] == "ask"
    assert "resume_state" not in tool
    assert "sealed" not in str(result)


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


@pytest.mark.asyncio
async def test_get_run_result_paused_returns_requirements_for_continue_run():
    """A PAUSED run must surface its unresolved requirements in exactly the
    shape the built-in ``continue_run`` tool accepts (requirement.to_dict())."""
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = _paused_run()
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

    assert result["status"] == "PAUSED"
    assert result["run_id"] == "r1"
    assert result["session_id"] == "s1"
    assert result["component_type"] == "agent"
    assert result["component_id"] == "a"
    assert "hint" not in result
    (req,) = result["requirements"]
    exec_ = req["tool_execution"]
    assert exec_["tool_name"] == "validate_and_run_sql"
    assert exec_["requires_confirmation"] is True
    assert exec_["confirmed"] is None
    # agno's paused notice opens the content (a paused run has no words of
    # its own yet): the waiting call, that it has not run, and the
    # continue_run call that answers it.
    assert result["content"].startswith(
        "This run is paused and waits for a yes or a no to: "
    )
    assert "validate_and_run_sql" in result["content"]
    assert "not been made yet" in result["content"]
    assert 'continue_run with run_id "r1", session_id "s1"' in result["content"]


# ---------------------------------------------------------------------------
# Gates: the REST route's scopes, a per-request copy, session ownership
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "component_id", "scopes"),
    [
        # A service account for one product, and one that only reads sessions.
        ("run_agent_async", "ibmi-agent", ["agents:order-status:run"]),
        ("run_agent_async", "ibmi-agent", ["sessions:read"]),
        ("run_team_async", "ops-team", ["agents:run", "sessions:read"]),
    ],
)
async def test_kickoff_refuses_a_caller_without_the_run_scope(
    tool: str, component_id: str, scopes: List[str]
) -> None:
    agent = _make_agent_mock("ibmi-agent")
    team = _make_team_mock("ops-team")
    server = _build_server(_make_os(agents=[agent], teams=[team]))
    key = "agent_id" if tool == "run_agent_async" else "team_id"

    with _caller(scopes, user_id="sa:orders-portal"):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(server, tool, {key: component_id, "message": "hi"})

    agent.arun.assert_not_awaited()
    team.arun.assert_not_awaited()


@pytest.mark.asyncio
async def test_kickoff_runs_a_copy_in_a_new_session_as_the_caller() -> None:
    shared = _make_agent_mock("order-status")
    copy = _make_agent_mock("order-status")
    shared.deep_copy.return_value = copy
    copy.arun.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.pending
    )
    server = _build_server(_make_os(agents=[shared]))

    with _caller(["agents:order-status:run"], user_id="sa:orders-portal"):
        await _call(
            server, "run_agent_async", {"agent_id": "order-status", "message": "hi"}
        )

    shared.arun.assert_not_awaited()
    kwargs = copy.arun.await_args.kwargs
    assert kwargs["user_id"] == "sa:orders-portal"
    assert kwargs["session_id"]  # minted, never agno's sticky per-instance session
    assert kwargs["background"] is True


@pytest.mark.asyncio
async def test_kickoff_refuses_a_session_another_user_owns() -> None:
    agent = _make_agent_mock("order-status")
    agent.db = SimpleNamespace(get_session=lambda **_: {"user_id": "alice"})
    server = _build_server(_make_os(agents=[agent]))

    with _caller(["agents:run"], user_id="bob"):
        with pytest.raises(Exception, match="not found"):
            await _call(
                server,
                "run_agent_async",
                {"agent_id": "order-status", "message": "hi", "session_id": "s-alice"},
            )

    agent.arun.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["get_run_status", "get_run_result"])
@pytest.mark.parametrize(
    "scopes",
    [["agents:run"], ["agents:read"], ["sessions:read"]],
)
async def test_poll_requires_the_read_and_run_scopes(
    tool: str, scopes: List[str]
) -> None:
    agent = _make_agent_mock("a")
    server = _build_server(_make_os(agents=[agent]))

    with _caller(scopes):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(
                server,
                tool,
                {
                    "run_id": "r1",
                    "session_id": "s1",
                    "component_type": "agent",
                    "component_id": "a",
                },
            )

    agent.aget_run_output.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scopes", "user_id", "read_as"),
    [
        (["agents:read", "agents:run"], "bob", "bob"),
        (["agents:a:read", "agents:a:run"], "sa:orders-portal", "sa:orders-portal"),
        (["agent_os:admin"], "admin", None),
    ],
)
async def test_poll_reads_the_run_as_the_caller(
    scopes: List[str], user_id: str, read_as: Optional[str]
) -> None:
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.running
    )
    server = _build_server(_make_os(agents=[agent]))

    with _caller(scopes, user_id=user_id):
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

    assert agent.aget_run_output.await_args.kwargs == {
        "run_id": "r1",
        "session_id": "s1",
        "user_id": read_as,
    }


# ---------------------------------------------------------------------------
# Decision trail: each gate writes the decision of the REST route it stands for
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_kickoff_writes_the_decision_of_the_run_route() -> None:
    agent = _make_agent_mock("order-status")
    agent.arun.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.pending
    )
    server = _build_server(_make_os(agents=[agent]))
    sink = RecordingSink()

    with _caller(["agents:order-status:run"], user_id="sa:ci", sink=sink):
        await _call(
            server, "run_agent_async", {"agent_id": "order-status", "message": "hi"}
        )

    assert sink.decisions() == [
        (
            "access.allowed",
            "sa:ci",
            "POST /agents/order-status/runs",
            ["agents:run"],
            None,
        )
    ]
    # The token reference is the caller's jti.
    assert sink.events[0].metadata["token"] == "key-1.abc123abc123"


@pytest.mark.asyncio
async def test_a_refused_kickoff_writes_a_denied_decision() -> None:
    agent = _make_agent_mock("order-status")
    server = _build_server(_make_os(agents=[agent]))
    sink = RecordingSink()

    with _caller(["sessions:read"], user_id="sa:ci", sink=sink):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(
                server,
                "run_agent_async",
                {"agent_id": "order-status", "message": "hi"},
            )

    assert sink.decisions() == [
        (
            "access.denied",
            "sa:ci",
            "POST /agents/order-status/runs",
            ["agents:run"],
            "mcp_tool_scope_denied",
        )
    ]


@pytest.mark.asyncio
async def test_a_poll_writes_the_decisions_of_both_routes_it_stands_for() -> None:
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.running
    )
    server = _build_server(_make_os(agents=[agent]))
    sink = RecordingSink()

    with _caller(["agents:read", "agents:run"], sink=sink):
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

    assert [(d[0], d[2]) for d in sink.decisions()] == [
        ("access.allowed", "GET /agents/a/runs/r1"),
        ("access.allowed", "POST /agents/a/runs"),
    ]


# ---------------------------------------------------------------------------
# Logs: a scope denial is one WARNING line; any other tool error keeps its
# ERROR traceback (app.factory.configure_logging)
# ---------------------------------------------------------------------------

_POLL_ARGS = {
    "run_id": "r1",
    "session_id": "s1",
    "component_type": "agent",
    "component_id": "a",
}


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: List[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[logging.LogRecord]]:
    """What fastmcp's and agno's loggers emit, under ixora's log config. The
    handlers replace fastmcp's console handler and agno's."""
    from agno.utils.log import logger as agno_logger

    from app.factory import configure_logging

    configure_logging("INFO")
    fastmcp, agno = _Records(), _Records()
    monkeypatch.setattr(logging.getLogger("fastmcp"), "handlers", [fastmcp])
    monkeypatch.setattr(agno_logger, "handlers", [agno])
    return {"fastmcp": fastmcp.records, "agno": agno.records}


def _lines(records: List[logging.LogRecord]) -> List[Tuple[str, str, bool]]:
    return [(r.levelname, r.getMessage(), r.exc_info is not None) for r in records]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "required"),
    [
        ("run_agent_async", {"agent_id": "a", "message": "hi"}, "agents:run"),
        ("get_run_status", _POLL_ARGS, "agents:read"),
    ],
)
async def test_a_refused_call_logs_one_warning_line(
    logged: Dict[str, List[logging.LogRecord]],
    tool: str,
    arguments: Dict[str, Any],
    required: str,
) -> None:
    server = _build_server(_make_os(agents=[_make_agent_mock("a")]))

    with _caller(["sessions:read"]):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(server, tool, arguments)

    assert _lines(logged["fastmcp"]) == [
        (
            "WARNING",
            f"Error calling tool {tool!r}: Insufficient permissions. "
            f"Required scope(s): {required}",
            False,
        )
    ]
    assert logged["agno"] == []


@pytest.mark.asyncio
async def test_any_other_tool_error_keeps_its_error_traceback(
    logged: Dict[str, List[logging.LogRecord]],
) -> None:
    agent = _make_agent_mock("a")
    agent.aget_run_output.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.running
    )
    server = _build_server(_make_os(agents=[agent]))

    with _caller(["agents:read", "agents:run"]):
        with pytest.raises(Exception, match="is RUNNING"):
            await _call(server, "get_run_result", _POLL_ARGS)

    assert _lines(logged["fastmcp"]) == [
        ("ERROR", "Error calling tool 'get_run_result'", True)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("raised", "line"),
    [
        (
            Exception("Insufficient permissions. Required scope(s): sessions:read"),
            (
                "WARNING",
                "Error calling tool 'list_sessions': Insufficient permissions. "
                "Required scope(s): sessions:read",
                False,
            ),
        ),
        (
            Exception("Session s1 not found"),
            ("ERROR", "Error calling tool 'list_sessions'", True),
        ),
        (
            PermissionError("Insufficient permissions"),
            ("ERROR", "Error calling tool 'list_sessions'", True),
        ),
    ],
)
async def test_only_agnos_scope_denial_is_shortened(
    logged: Dict[str, List[logging.LogRecord]],
    raised: Exception,
    line: Tuple[str, str, bool],
) -> None:
    """agno's built-in tools register as plain functions; its gate raises a
    bare ``Exception`` with its ``Insufficient permissions`` detail."""
    server: FastMCP = FastMCP("test-os")

    @server.tool(name="list_sessions")
    async def _tool() -> str:
        raise raised

    with pytest.raises(Exception):
        await _call(server, "list_sessions")

    assert _lines(logged["fastmcp"]) == [line]
