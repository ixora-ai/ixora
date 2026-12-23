"""Unit tests of the MCP run tools (``app.mcp_runs``), over mock agents and
teams: the schema a client sees, the gates and the decisions they write, the
errors, and the boot checks. The runs themselves are in
``tests/integration/test_mcp_runs.py``.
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
from agno.os import mcp as agno_mcp
from agno.os import mcp_elicitation, mcp_results
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from agno.team import Team
from fastmcp import FastMCP
from fastmcp.server.http import _current_http_request
from starlette.requests import Request

from app import mcp_runs, queued_runs
from tests.fakes.audit_sink import RecordingSink

RUN = RunOutput(
    run_id="r1", session_id="s1", content="done", status=RunStatus.completed
)


def _component(cls: type, component_id: str) -> MagicMock:
    """A mock that satisfies isinstance(obj, cls). agno resolves a per-request
    ``deep_copy()``; the mock returns itself so the tests see the calls,
    except where a test gives it a distinct copy."""
    component = MagicMock(spec=cls)
    component.id = component.name = component_id
    component.db = SimpleNamespace(get_session=lambda **_: None)
    component.arun = AsyncMock(return_value=RUN)
    component.aget_run_output = AsyncMock(return_value=RUN)
    component.deep_copy.return_value = component
    return component


def _agent(agent_id: str = "a") -> MagicMock:
    return _component(Agent, agent_id)


def _team(team_id: str = "t") -> MagicMock:
    return _component(Team, team_id)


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


def _server(*agents: Any, teams: Any = ()) -> FastMCP:
    """The run tools on a server of their own, for an AgentOS without a
    database, a durable queue or MCP Tasks."""
    server: FastMCP = FastMCP("test-os")
    agent_os: Any = SimpleNamespace(
        agents=list(agents), teams=list(teams), db=None, registry=None, mcp_config=None
    )
    mcp_runs._add_tools(server, agent_os)
    return server


async def _call(server: FastMCP, name: str, arguments: Optional[Dict[str, Any]] = None):
    return await server.call_tool(name, arguments or {}, run_middleware=False)


async def test_the_schema_a_client_sees() -> None:
    tools = {t.name: t for t in await _server().list_tools()}

    assert list(tools) == ["run_agent", "run_team", "get_run"]
    for name, own in (("run_agent", "agent_id"), ("run_team", "team_id")):
        schema = tools[name].parameters
        # No user_id: a run is the caller's.
        assert set(schema["properties"]) == {own, "message", "background", "session_id"}
        assert schema["required"] == [own, "message"]
        background = schema["properties"]["background"]
        assert background["default"] is True
        assert background["description"] == mcp_runs.BACKGROUND_DESCRIPTION


async def test_a_run_still_going_returns_its_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(queued_runs, "WAIT_SECONDS", 0.0)
    team = _team()
    team.arun.return_value = team.aget_run_output.return_value = RunOutput(
        run_id="r1", session_id="s1", status=RunStatus.running
    )

    result = await _call(
        _server(teams=[team]),
        "run_team",
        {"team_id": "t", "message": "hi", "session_id": "s1"},
    )

    run = result.structured_content
    content = run.pop("content")
    assert run == {
        "run_id": "r1",
        "session_id": "s1",
        "team_id": "t",
        "status": "RUNNING",
    }
    assert 'get_run with run_id "r1", session_id "s1", team_id "t"' in content


async def test_an_agent_that_stores_no_runs_needs_background_false() -> None:
    agent = _agent()
    agent.db = None

    with pytest.raises(Exception, match="background=false"):
        await _call(_server(agent), "run_agent", {"agent_id": "a", "message": "hi"})

    agent.arun.assert_not_awaited()


async def test_a_full_queue_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    full = AsyncMock(return_value={"accepted": False, "reason": "queue_full"})
    monkeypatch.setattr(mcp_runs, "get_active_queue_worker", object)
    monkeypatch.setattr(mcp_runs, "aaccept_queued_run", full)
    agent = _agent()

    with pytest.raises(Exception, match="not started: the job queue is full"):
        await _call(_server(agent), "run_agent", {"agent_id": "a", "message": "hi"})

    full.assert_awaited_once()
    agent.arun.assert_not_awaited()


# ---------------------------------------------------------------------------
# Boot checks
# ---------------------------------------------------------------------------


def test_the_boot_stops_when_agno_cuts_an_approval_elsewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(mcp_elicitation, "_ARGS_LIMIT")
    with pytest.raises(RuntimeError, match="_ARGS_LIMIT is gone"):
        mcp_runs.install()


def test_the_boot_stops_when_agno_builds_its_server_another_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mcp_elicitation, "_ARGS_LIMIT", 300)
    monkeypatch.setattr(mcp_results, "_WAITING_ARGS_LIMIT", 300)
    monkeypatch.setattr(agno_mcp, "build_mcp_server", lambda os: None)
    monkeypatch.setattr(agno_mcp, "get_mcp_server", lambda os: None)
    with pytest.raises(RuntimeError, match="built another way"):
        mcp_runs.install()


# ---------------------------------------------------------------------------
# Gates: the REST route's scopes, a per-request copy, session ownership
# ---------------------------------------------------------------------------

_READ = {"run_id": "r1", "session_id": "s1", "agent_id": "a"}


@pytest.mark.parametrize(
    ("tool", "component_id", "scopes"),
    [
        # A service account for one product, and one that only reads sessions.
        ("run_agent", "ibmi-agent", ["agents:order-status:run"]),
        ("run_agent", "ibmi-agent", ["sessions:read"]),
        ("run_team", "ops-team", ["agents:run", "sessions:read"]),
    ],
)
async def test_a_run_refuses_a_caller_without_the_run_scope(
    tool: str, component_id: str, scopes: List[str]
) -> None:
    agent = _agent("ibmi-agent")
    team = _team("ops-team")
    server = _server(agent, teams=[team])
    key = "agent_id" if tool == "run_agent" else "team_id"

    with _caller(scopes, user_id="sa:orders-portal"):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(server, tool, {key: component_id, "message": "hi"})

    agent.arun.assert_not_awaited()
    team.arun.assert_not_awaited()


async def test_a_run_uses_a_copy_in_a_new_session_as_the_caller() -> None:
    shared = _agent("order-status")
    copy = _agent("order-status")
    shared.deep_copy.return_value = copy
    server = _server(shared)

    with _caller(["agents:order-status:run"], user_id="sa:orders-portal"):
        await _call(server, "run_agent", {"agent_id": "order-status", "message": "hi"})

    shared.arun.assert_not_awaited()
    kwargs = copy.arun.await_args.kwargs
    assert kwargs["user_id"] == "sa:orders-portal"
    assert kwargs["session_id"]  # minted, never agno's sticky per-instance session
    assert kwargs["background"] is True


async def test_a_run_refuses_a_session_another_user_owns() -> None:
    agent = _agent("order-status")
    agent.db = SimpleNamespace(get_session=lambda **_: {"user_id": "alice"})
    server = _server(agent)

    with _caller(["agents:run"], user_id="bob"):
        with pytest.raises(Exception, match="not found"):
            await _call(
                server,
                "run_agent",
                {"agent_id": "order-status", "message": "hi", "session_id": "s-alice"},
            )

    agent.arun.assert_not_awaited()


@pytest.mark.parametrize(
    "scopes",
    [["agents:run"], ["agents:read"], ["sessions:read"]],
)
async def test_get_run_requires_the_read_and_run_scopes(scopes: List[str]) -> None:
    agent = _agent("a")
    server = _server(agent)

    with _caller(scopes):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(server, "get_run", _READ)

    agent.aget_run_output.assert_not_awaited()


# ---------------------------------------------------------------------------
# Decision trail: each gate writes the decision of the REST route it stands for
# ---------------------------------------------------------------------------


async def test_a_run_writes_the_decision_of_the_run_route() -> None:
    agent = _agent("order-status")
    server = _server(agent)
    sink = RecordingSink()

    with _caller(["agents:order-status:run"], user_id="sa:ci", sink=sink):
        await _call(server, "run_agent", {"agent_id": "order-status", "message": "hi"})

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


async def test_a_refused_run_writes_a_denied_decision() -> None:
    agent = _agent("order-status")
    server = _server(agent)
    sink = RecordingSink()

    with _caller(["sessions:read"], user_id="sa:ci", sink=sink):
        with pytest.raises(Exception, match="Insufficient permissions"):
            await _call(
                server,
                "run_agent",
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


async def test_a_read_writes_the_decisions_of_both_routes_it_stands_for() -> None:
    agent = _agent("a")
    server = _server(agent)
    sink = RecordingSink()

    with _caller(["agents:read", "agents:run"], isolation=False, sink=sink):
        await _call(
            server,
            "get_run",
            _READ,
        )

    assert [(d[0], d[2]) for d in sink.decisions()] == [
        ("access.allowed", "GET /agents/a/runs/r1"),
        ("access.allowed", "POST /agents/a/runs"),
    ]


# ---------------------------------------------------------------------------
# Logs: a scope denial is one WARNING line; any other tool error keeps its
# ERROR traceback (app.factory.configure_logging)
# ---------------------------------------------------------------------------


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


@pytest.mark.parametrize(
    ("tool", "arguments", "required"),
    [
        ("run_agent", {"agent_id": "a", "message": "hi"}, "agents:run"),
        ("get_run", _READ, "agents:read"),
    ],
)
async def test_a_refused_call_logs_one_warning_line(
    logged: Dict[str, List[logging.LogRecord]],
    tool: str,
    arguments: Dict[str, Any],
    required: str,
) -> None:
    server = _server(_agent("a"))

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


async def test_any_other_tool_error_keeps_its_error_traceback(
    logged: Dict[str, List[logging.LogRecord]],
) -> None:
    agent = _agent("a")
    agent.aget_run_output.return_value = None
    server = _server(agent)

    with _caller(["agents:read", "agents:run"], isolation=False):
        with pytest.raises(Exception, match="not found"):
            await _call(server, "get_run", _READ)

    assert _lines(logged["fastmcp"]) == [
        ("ERROR", "Error calling tool 'get_run'", True)
    ]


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
