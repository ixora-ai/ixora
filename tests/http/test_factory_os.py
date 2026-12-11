"""What ``app.factory.create_agent_os`` configures on AgentOS itself: the
version ``GET /info`` reports and the MCP server (``/mcp``): which hosts it
answers to and the tool surface, name and instructions a client sees.

Built with no components and an in-memory database, under ``IXORA_AUTH=none``
so requests reach the routes without a credential.
"""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from agno.db.in_memory import InMemoryDb
from agno.os import AgentOS
from agno.os.mcp import build_mcp_server
from agno.registry import Registry
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastmcp import Client

import app.factory as factory
from app.packs import Deployment

_INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
_MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def boot() -> list[str]:
    """What ``create_agent_os`` applies at boot, in order."""
    return []


@pytest.fixture
def build_os(
    monkeypatch: pytest.MonkeyPatch, boot: list[str]
) -> Callable[[str], AgentOS]:
    monkeypatch.setenv("IXORA_AUTH", "none")
    empty = Deployment([], [], [], [], {}, [])
    monkeypatch.setattr(factory, "load_deployment", lambda path: empty)
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: boot.append("overrides")),
    )
    monkeypatch.setattr(
        factory, "sync_default_model", lambda fresh: boot.append(f"default {fresh}")
    )
    monkeypatch.setattr(factory, "create_registry", Registry)
    monkeypatch.setattr(factory, "get_postgres_db", InMemoryDb)

    def _build_os(name: str = "os") -> AgentOS:
        agent_os, _ = factory.create_agent_os(name=name, deployment_config_path=None)
        return agent_os

    return _build_os


@pytest.fixture
def build(build_os: Callable[[str], AgentOS]) -> Callable[[], FastAPI]:
    return lambda: build_os("os").get_app()


def test_boot_applies_the_overrides_then_the_stored_default(
    build: Callable[[], FastAPI], boot: list[str]
) -> None:
    build()

    assert boot == ["overrides", "default True"]


def test_the_boot_stops_when_agno_no_longer_pins_team_members(
    build_os: Callable[[str], AgentOS], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boot runs the team manifests' check of agno's member link rows
    (``app.manifest.team.check_member_links``), so a moved agno stops the
    start, not the first team apply."""
    import agno.os.routers.components.components as components

    import app.manifest.team as team

    team.check_member_links()  # agno as installed passes
    monkeypatch.delattr(components, "_resolve_member_links")
    with pytest.raises(RuntimeError, match="_resolve_member_links"):
        build_os("os")


def test_the_check_refuses_link_rows_of_another_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agno.os.routers.components.components as components

    import app.manifest.team as team

    def _resolve_member_links(config: Any, db: Any, user_id: Any) -> Any:
        return [{"kind": "member", "child": "x"}], []

    monkeypatch.setattr(components, "_resolve_member_links", _resolve_member_links)
    with pytest.raises(RuntimeError, match="changed its signature or its link rows"):
        team.check_member_links()


def test_info_reports_the_configured_version(
    build: Callable[[], FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("IXORA_VERSION", "1.2.3")

    info = TestClient(build()).get("/info").json()

    assert info["os_version"] == "1.2.3"


def test_mcp_answers_localhost_and_refuses_a_foreign_host(
    build: Callable[[], FastAPI],
) -> None:
    """With no ``Host`` allow-list, an open server keeps agno's localhost-only
    guard. (Under ``IXORA_AUTH=token`` the bearer token protects ``/mcp`` on
    any host. The full app also has CallerMiddleware's loopback guard, which
    answers a foreign host 403 before agno's guard is reached.)"""
    with TestClient(build()) as client:

        def post(host: str) -> int:
            headers = {**_MCP_HEADERS, "Host": host}
            return client.post("/mcp", json=_INITIALIZE, headers=headers).status_code

        assert post("localhost:8000") == 200
        assert post("127.0.0.1:8000") == 200
        assert post("other.example.com") == 400


def test_mcp_server_card_names_the_server_and_trusts_no_forwarded_host(
    build: Callable[[], FastAPI],
) -> None:
    """The card's ``title`` is the MCP server name. With no ``Host`` allow-list
    agno ignores ``X-Forwarded-Host``, so the card's URL is the request's own
    host. Since agno 3.2 the scheme follows ``X-Forwarded-Proto``, as a
    TLS-terminating proxy reports it."""
    headers = {
        "Host": "localhost:8000",
        "X-Forwarded-Host": "other.example.com",
        "X-Forwarded-Proto": "https",
    }
    with TestClient(build()) as client:
        card = client.get("/mcp/server-card", headers=headers).json()

    assert card["title"] == "ixora-os"
    assert [remote["url"] for remote in card["remotes"]] == [
        "https://localhost:8000/mcp"
    ]


# The tool surface /mcp serves: agno's 8 default tools plus ixora's 4 async ones.
_DEFAULT_TOOLS = {
    "get_agentos_config",
    "run_agent",
    "run_team",
    "run_workflow",
    "continue_run",
    "cancel_run",
    "get_sessions",
    "get_session_runs",
}
_KICKOFF_TOOLS = {"run_agent_async", "run_team_async"}
_POLL_TOOLS = {"get_run_status", "get_run_result"}
_KICKOFF_HINTS = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "openWorldHint": True,
}
_POLL_HINTS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


async def _mcp_client_view(agent_os: AgentOS) -> tuple[str, str, dict[str, Any]]:
    """The server name, instructions and tools an MCP client sees, read through
    an in-memory client: no host guard, no session handshake over HTTP."""
    async with Client(build_mcp_server(agent_os)) as client:
        tools = {tool.name: tool for tool in await client.list_tools()}
        assert client.server_info is not None
        return client.server_info.name, client.instructions or "", tools


def _hints(tool: Any) -> dict[str, bool]:
    """The hints a tool publishes in ``tools/list``, as they go on the wire."""
    assert tool.annotations is not None, tool.name
    return tool.annotations.model_dump(mode="json", by_alias=True, exclude_none=True)


async def test_mcp_serves_the_twelve_tools_with_annotations(
    build_os: Callable[[str], AgentOS],
) -> None:
    _, _, tools = await _mcp_client_view(build_os("AgentOS"))

    assert set(tools) == _DEFAULT_TOOLS | _KICKOFF_TOOLS | _POLL_TOOLS
    assert len(tools) == 12
    for name in _KICKOFF_TOOLS:
        assert _hints(tools[name]) == _KICKOFF_HINTS, name
    for name in _POLL_TOOLS:
        assert _hints(tools[name]) == _POLL_HINTS, name
    # A hint left unset reads as the protocol default, which for a tool that
    # can write is "destructive but not read-only": every tool states them all.
    for name, tool in tools.items():
        missing = {"readOnlyHint", "destructiveHint", "openWorldHint"} - set(
            _hints(tool)
        )
        assert not missing, f"{name} leaves {sorted(missing)} unset"


async def test_mcp_instructions_name_tools_the_server_serves(
    build_os: Callable[[str], AgentOS],
) -> None:
    _, instructions, tools = await _mcp_client_view(build_os("AgentOS"))

    assert instructions == factory.MCP_INSTRUCTIONS
    for name in (
        "get_agentos_config",
        "run_agent",
        "run_team",
        "run_agent_async",
        "run_team_async",
        "get_run_status",
        "get_run_result",
        "continue_run",
    ):
        assert name in instructions
        assert name in tools


@pytest.mark.parametrize(
    ("os_name", "server_name"), [("AgentOS", "ixora"), ("orders", "ixora-orders")]
)
async def test_mcp_server_name_derives_from_the_agentos_name(
    build_os: Callable[[str], AgentOS], os_name: str, server_name: str
) -> None:
    agent_os = build_os(os_name)

    name, _, _ = await _mcp_client_view(agent_os)

    assert name == server_name
    # The name is set on MCPConfig: renaming the AgentOS would change its os_id.
    assert agent_os.name == os_name


async def test_two_instances_serve_distinct_mcp_server_names(
    build_os: Callable[[str], AgentOS],
) -> None:
    first, _, _ = await _mcp_client_view(build_os("orders"))
    second, _, _ = await _mcp_client_view(build_os("billing"))

    assert {first, second} == {"ixora-orders", "ixora-billing"}
