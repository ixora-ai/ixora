"""``IxoraMCPTools`` through agno's real MCP lifecycle, with no server.

agno builds every connection with ``_build_fastmcp_client``; a fake stands in
for it and records the URL and headers each session opened with and whether it
was closed. What is pinned: ``connect`` refuses a URL the owner may not reach
before anything is sent (agno then runs without the toolkit); the owner's
header values are revealed once per run and reach both the handshake session
and agno's per-run session, both to the checked URL and both closed at run end;
filters, confirmation, and the prefix become agno's. ``builtin:slack`` becomes
agno's ``SlackTools`` narrowed by the marker, and is skipped once
``SLACK_TOKEN`` is gone. Describing an agent or team for a listing (agno's
``AgentResponse.from_agent`` / ``TeamResponse.from_team``) opens no session and
reveals nothing; a run still connects.
"""

from __future__ import annotations

import asyncio
import gc
import socket
import time
import weakref
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpcore2
import pytest
from agno.agent import _init
from agno.tools.slack import SlackTools
from mcp.types import Tool
from pydantic import SecretStr

import agno.tools.mcp.mcp as agno_mcp
import app._describe_no_connect  # noqa: F401  — installs the describe guard
from agno.agent import Agent
from agno.os.routers.agents.schema import AgentResponse
from agno.os.routers.teams.schema import TeamResponse
from agno.run.agent import RunOutput
from agno.run.base import RunContext
from agno.session import AgentSession
from agno.team import Team
import hostlookup
from config import settings
from tests.fixtures.dns import DEADLINE, silent_dns
from toolkits.runtime import IxoraMCPTools, toolkits_for_refs
from toolkits.service import WEB_TOOLKIT, StoredToolkit
from toolkits.ssrf import UrlRefused
from mapepire import MapepireConnection
from tests.fakes.mapepire_daemon import SelfSigned
from tests.unit.test_mapepire_tls import (  # noqa: F401  (fixtures)
    Daemon,
    _named,
    _names,
    self_signed,
    tls_daemon,
)

URL = "https://mcp.acmedev.example.com/mcp"
# agno's connection builder as ixora patches it (app._pin_toolkit_connect),
# before the autouse ``fake_mcp`` replaces it.
_REAL_BUILD = agno_mcp._build_fastmcp_client
_TOOLS = [
    Tool(name=name, description=f"{name} tool", input_schema={"type": "object"})
    for name in ("search_issues", "create_issue", "delete_repo")
]


class FakeClient:
    """One fastmcp ``Client``: its own session."""

    opened: list[FakeClient] = []

    def __init__(self, params: dict[str, Any]) -> None:
        self.url = params["url"]
        self.headers = dict(params.get("headers") or {})
        self.closed = False

    async def __aenter__(self) -> FakeClient:
        FakeClient.opened.append(self)
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.closed = True

    async def initialize(self) -> None:
        pass

    async def list_tools(self) -> list[Tool]:
        return list(_TOOLS)

    async def call_tool(self, name: str, arguments: dict[str, Any], **_: Any) -> Any:
        return SimpleNamespace(content=[], structured_content=None, is_error=False)


@pytest.fixture(autouse=True)
def fake_mcp(monkeypatch: pytest.MonkeyPatch) -> list[FakeClient]:
    FakeClient.opened = []
    monkeypatch.setattr(
        agno_mcp,
        "_build_fastmcp_client",
        lambda transport, params, *args, **kwargs: FakeClient(params),
    )
    return FakeClient.opened


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    table = {"mcp.acmedev.example.com": "93.184.216.34"}
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], port))
        ],
    )
    return table


def _stored(owner_is_admin: bool = False, **fields: Any) -> StoredToolkit:
    values: dict[str, Any] = {
        "id": uuid4(),
        "name": "github",
        "scope": "personal",
        "owner": "alice",
        "builtin": False,
        "url": URL,
        "host": "mcp.acmedev.example.com",
        "tool_name_prefix": "github",
        "timeout_seconds": 30,
        "header_names": ["Authorization"],
    }
    toolkit = replace(WEB_TOOLKIT, **(values | fields))
    return StoredToolkit(toolkit, uuid4(), owner_is_admin, owner_disabled=False)


class Reveals:
    """A header source that counts its calls (each would be one vault reveal)."""

    def __init__(self) -> None:
        self.run_ids: list[str | None] = []

    def __call__(self, run_id: str | None) -> dict[str, str]:
        self.run_ids.append(run_id)
        return {"Authorization": "Bearer canary-token"}


def _tools(stored: StoredToolkit, headers: Reveals | None = None, **kw: Any) -> Any:
    return IxoraMCPTools(
        stored,
        include_tools=kw.get("include_tools"),
        exclude_tools=kw.get("exclude_tools", []),
        confirm=kw.get("confirm", []),
        tool_name_prefix=stored.toolkit.tool_name_prefix,
        headers=headers,
    )


async def test_connect_refuses_a_private_url_for_a_member_owner(dns, fake_mcp) -> None:
    dns["mcp.acmedev.example.com"] = "10.0.0.5"  # re-pointed after the add
    headers = Reveals()
    tools = _tools(_stored(owner_is_admin=False), headers)

    with pytest.raises(UrlRefused, match="resolves to a private address"):
        await tools.connect()
    assert not tools.initialized
    assert fake_mcp == []  # nothing was sent
    assert headers.run_ids == []  # nothing was revealed

    # agno logs the refusal and the run goes on without the toolkit.
    agent = SimpleNamespace(tools=[tools], _mcp_tools_initialized_on_run=[])
    await _init.connect_mcp_tools(agent)  # type: ignore[arg-type]
    assert agent._mcp_tools_initialized_on_run == []


@pytest.mark.parametrize(
    "stored",
    [
        _stored(owner_is_admin=True),
        # An instance toolkit, whoever added it.
        _stored(scope="instance", owner=None, added_by="admin"),
    ],
    ids=["admins-own", "instance"],
)
async def test_a_toolkit_that_may_use_a_private_address(dns, fake_mcp, stored) -> None:
    dns["mcp.acmedev.example.com"] = "10.0.0.5"
    tools = _tools(stored)
    await tools.connect()
    assert tools.initialized
    await tools.close()


async def test_one_reveal_per_run_reaches_every_session_and_all_close(
    dns, fake_mcp
) -> None:
    headers = Reveals()
    tools = _tools(_stored(), headers)
    agent = SimpleNamespace(tools=[tools], _mcp_tools_initialized_on_run=[])

    await _init.connect_mcp_tools(agent)  # type: ignore[arg-type]
    assert agent._mcp_tools_initialized_on_run == [tools]
    run = SimpleNamespace(run_id="run-1")
    session = await tools.get_session_for_run(run_context=run)  # a tool call
    assert await tools.get_session_for_run(run_context=run) is session
    await _init.disconnect_mcp_tools(agent)  # type: ignore[arg-type]

    assert headers.run_ids == [None]  # revealed once, at connect
    assert len(fake_mcp) == 2  # the handshake session and the run's session
    for client in fake_mcp:
        assert client.url == URL
        assert client.headers == {"Authorization": "Bearer canary-token"}
        assert client.closed


async def test_a_failed_reveal_fails_the_connect_instead_of_sending_nothing(
    dns, fake_mcp
) -> None:
    def broken(run_id: str | None) -> dict[str, str]:
        raise RuntimeError("failed to decrypt")

    tools = IxoraMCPTools(
        _stored(),
        include_tools=None,
        exclude_tools=[],
        confirm=[],
        tool_name_prefix=None,
        headers=broken,
    )
    with pytest.raises(RuntimeError, match="failed to decrypt"):
        await tools.connect()
    assert fake_mcp == []


async def test_filters_confirmation_and_prefix_become_agnos(dns, fake_mcp) -> None:
    tools = _tools(
        _stored(),
        include_tools=["search_issues", "create_issue"],
        confirm=["create_issue"],
    )
    await tools.connect()
    functions = tools.functions
    assert sorted(functions) == ["github_create_issue", "github_search_issues"]
    assert functions["github_create_issue"].requires_confirmation is True
    assert not functions["github_search_issues"].requires_confirmation
    await tools.close()


async def test_a_filter_naming_a_missing_tool_leaves_the_toolkit_out(
    dns, fake_mcp
) -> None:
    tools = _tools(_stored(), exclude_tools=["no_such_tool"])
    agent = SimpleNamespace(tools=[tools], _mcp_tools_initialized_on_run=[])
    await _init.connect_mcp_tools(agent)  # type: ignore[arg-type]
    assert not tools.initialized


# --------------------------------------------------------------------------
# builtin:slack
# --------------------------------------------------------------------------

_SLACK = {
    "id": "builtin:slack",
    "name": "slack",
    "scope": "builtin",
    "include_tools": None,
    "exclude_tools": ["upload_file", "download_file"],
    "confirm": ["send_message"],
}


def test_slack_attaches_narrowed_by_the_marker(monkeypatch) -> None:
    monkeypatch.setattr(settings.tools, "slack_token", SecretStr("xoxb-test-dummy"))
    [slack] = toolkits_for_refs([_SLACK], applied_by="alice", agent_id="notifier")
    assert isinstance(slack, SlackTools)
    assert list(slack.functions) == [
        "send_message",
        "send_message_thread",
        "list_channels",
        "get_channel_history",
    ]
    assert slack.functions["send_message"].requires_confirmation is True
    assert not slack.functions["list_channels"].requires_confirmation

    included = {**_SLACK, "include_tools": ["list_channels"], "exclude_tools": []}
    [slack] = toolkits_for_refs([included], applied_by="alice", agent_id="notifier")
    assert list(slack.functions) == ["list_channels"]


def test_slack_is_skipped_once_its_token_is_gone(caplog) -> None:
    with caplog.at_level("WARNING", logger="toolkits.runtime"):
        tools = toolkits_for_refs([_SLACK], applied_by="alice", agent_id="notifier")
    assert tools == []
    assert (
        "Agent 'notifier': toolkit 'slack' is not configured (SLACK_TOKEN is not "
        "set); skipped"
    ) in caplog.text


async def test_listing_an_agent_opens_no_session_and_reveals_nothing(
    dns, fake_mcp
) -> None:
    headers = Reveals()
    agent = Agent(id="triage", name="Triage", tools=[_tools(_stored(), headers)])

    await AgentResponse.from_agent(agent)
    await AgentResponse.from_agent(agent)

    assert fake_mcp == []
    assert headers.run_ids == []


async def test_listing_a_team_opens_no_session_for_its_members(dns, fake_mcp) -> None:
    headers = Reveals()
    member = Agent(id="triage", name="Triage", tools=[_tools(_stored(), headers)])

    await TeamResponse.from_team(Team(id="ops", name="Ops", members=[member]))

    assert fake_mcp == []
    assert headers.run_ids == []


async def test_a_run_still_connects_after_a_listing(dns, fake_mcp) -> None:
    headers = Reveals()
    tools = _tools(_stored(), headers)
    agent = Agent(id="triage", name="Triage", tools=[tools])
    await AgentResponse.from_agent(agent)

    await agent.aget_tools(
        run_response=RunOutput(run_id="r"),
        run_context=RunContext(run_id="r", session_id="s", session_state={}),
        session=AgentSession(session_id="s"),
    )

    assert tools.initialized
    assert headers.run_ids == [None]
    assert len(fake_mcp) == 1


async def test_one_members_silent_dns_leaves_other_members_toolkits_in_their_runs(
    monkeypatch: pytest.MonkeyPatch, dns, fake_mcp
) -> None:
    """Mallory points her toolkits at hosts whose DNS never answers. Her lookups
    share one slot, so Bob's toolkit still joins Bob's run (review of F22)."""
    attacker = [f"r{n}.attacker.example" for n in range(4)]
    waited: list[float] = []
    with silent_dns(monkeypatch, *attacker):
        for host in attacker:
            mallory = _tools(
                _stored(owner="mallory", url=f"https://{host}/mcp", host=host)
            )
            started = time.monotonic()
            with pytest.raises(UrlRefused):
                await asyncio.wait_for(mallory.connect(), 2)
            waited.append(time.monotonic() - started)

        bob = SimpleNamespace(
            tools=[_tools(_stored(owner="bob"))], _mcp_tools_initialized_on_run=[]
        )
        await _init.connect_mcp_tools(bob)  # type: ignore[arg-type]

    # agno drops a toolkit whose connect fails, with only a log line.
    assert len(bob._mcp_tools_initialized_on_run) == 1
    assert [client.url for client in fake_mcp] == [URL]
    # Mallory's first lookup still runs: her next waits for it while it is
    # young (half a second at most), and the rest are refused at once.
    assert waited[1] < hostlookup._JOIN_SECONDS + 0.1, waited
    assert all(seconds < DEADLINE for seconds in waited[2:]), waited


async def test_concurrent_runs_of_one_persons_toolkit_all_keep_it(
    monkeypatch: pytest.MonkeyPatch, fake_mcp
) -> None:
    """Runs that connect Bob's toolkit at the same moment (people running his
    shared agent, schedules on one minute, a team) share one lookup instead of
    being refused by his one-lookup cap (re-review of F22)."""

    def resolver_taking_20_ms(host: str, port: int, *a: Any, **k: Any) -> Any:
        time.sleep(0.02)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", resolver_taking_20_ms)
    runs = [
        SimpleNamespace(
            tools=[_tools(_stored(owner="bob"))], _mcp_tools_initialized_on_run=[]
        )
        for _ in range(8)
    ]
    await asyncio.gather(*(_init.connect_mcp_tools(run) for run in runs))  # type: ignore[arg-type]

    assert [len(run._mcp_tools_initialized_on_run) for run in runs] == [1] * 8


async def test_an_owners_toolkit_is_kept_while_a_job_opens_on_their_connection(
    tls_daemon: Daemon,  # noqa: F811
    self_signed: SelfSigned,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F22: a job on Bob's connection looks its host up as Bob, as his
    toolkit's connect does. Started together, in either order, the second
    lookup waits for the first instead of being refused, which agno would
    take as a toolkit that failed to connect, and run without it."""
    _names(
        monkeypatch,
        {"ibmi.example": ["127.0.0.1"], "mcp.acmedev.example.com": ["93.184.216.34"]},
    )
    kept = 0
    for trial in range(10):
        job = MapepireConnection(
            _named(tls_daemon, "ibmi.example", self_signed.pin), lookup_as="bob"
        )
        agent = SimpleNamespace(
            tools=[_tools(_stored(owner="bob"))], _mcp_tools_initialized_on_run=[]
        )
        steps = [job.connect(), _init.connect_mcp_tools(agent)]
        if trial % 2:
            steps.reverse()
        await asyncio.gather(*steps)
        await job.close()
        kept += bool(agent._mcp_tools_initialized_on_run)
    assert kept == 10


@pytest.fixture
def dials(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """agno's real connection builder; every TCP connect is recorded and fails."""
    monkeypatch.setattr(agno_mcp, "_build_fastmcp_client", _REAL_BUILD)
    dialled: list[str] = []

    async def connect_tcp(self: Any, host: str, port: int, *a: Any, **k: Any) -> Any:
        dialled.append(host)
        raise httpcore2.ConnectError("no network in tests")

    monkeypatch.setattr(
        httpcore2._backends.auto.AutoBackend, "connect_tcp", connect_tcp
    )
    return dialled


async def _connect_and_open_a_run_session(tools: IxoraMCPTools) -> None:
    for step in (
        tools.connect,
        lambda: tools.get_session_for_run(run_context=SimpleNamespace(run_id="r1")),
    ):
        try:
            await step()
        except Exception:  # noqa: BLE001 — every connect fails in these tests
            pass


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_a_member_toolkit_dials_the_checked_address_not_the_host(
    dns, dials, transport
) -> None:
    await _connect_and_open_a_run_session(
        _tools(_stored(transport=transport), Reveals())
    )
    # The handshake and the run's session, each to the public address (F35).
    assert dials == ["93.184.216.34", "93.184.216.34"]


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_dns_rebinding_after_the_check_reaches_no_private_address(
    monkeypatch, dials, transport
) -> None:
    answers = iter(["93.184.216.34"])  # the check sees a public address ...

    def rebinding(host: str, port: Any, *a: Any, **k: Any) -> Any:
        address = next(answers, "10.0.0.5")  # ... every later lookup a private one
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(socket, "getaddrinfo", rebinding)
    monkeypatch.setattr(hostlookup, "_JOIN_SECONDS", 0.0)  # no shared answers
    await _connect_and_open_a_run_session(
        _tools(_stored(transport=transport), Reveals())
    )
    assert dials == []  # neither the handshake nor the run's session (F35)


async def test_a_toolkit_with_private_reach_dials_the_host(dns, dials) -> None:
    dns["mcp.acmedev.example.com"] = "10.0.0.5"
    await _connect_and_open_a_run_session(
        _tools(_stored(owner_is_admin=True), Reveals())
    )
    assert dials and set(dials) == {"mcp.acmedev.example.com"}


def test_an_unused_toolkit_is_freed() -> None:
    """Each run and each listed agent builds one: none may outlive it (#391)."""
    ref = weakref.ref(_tools(_stored(), Reveals()))
    gc.collect()
    assert ref() is None
