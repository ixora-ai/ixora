"""Toolbox leases of a run: the guard, the pre-hook, the per-call checks,
Slack's fresh agent and explore on a Toolbox connection (no database, no
network; a fake Toolbox where a process runs)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.exceptions import InputCheckError
from agno.models.base import Model
from agno.models.response import ModelResponse

from app.errors import ApiError
from toolbox import runtime
from toolbox.runtime import ToolboxMCPTools, attach, toolbox_tools
from toolbox.supervisor import ProcessKey, Rendered, Supervisor

PG = {"type": "postgres", "host": "h", "port": 5432, "password": "${P}"}
MANAGED = {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}}
CONFIG = {
    "id": "sales",
    "metadata": MANAGED,
    "dependencies": {"toolbox": {"sources": {"shop": PG}}, "sources": {}},
}
KEY = ProcessKey("agent", "sales", 2, (("shop", "c1", 1),))

_FAKE_TOOLBOX = """#!/usr/bin/env python3
import http.server, sys
port = int(sys.argv[sys.argv.index("--port") + 1])
class Healthy(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *args):
        pass
http.server.HTTPServer(("127.0.0.1", port), Healthy).serve_forever()
"""


@pytest.fixture
def sup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = tmp_path / "fake-toolbox"
    fake.write_text(_FAKE_TOOLBOX)
    fake.chmod(0o755)
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", str(fake))
    supervisor = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=24,
        loader=lambda *_: Rendered("sources: {}\n", {}),
    )
    monkeypatch.setattr(runtime, "get_supervisor", lambda: supervisor)
    monkeypatch.setattr(
        runtime,
        "_key",
        lambda agent_id, version, config, overrides: ProcessKey(
            "agent", agent_id, version, KEY.sources
        ),
    )
    yield supervisor
    supervisor.stop_all()


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> None:
    import runtime.agents as agents_mod

    monkeypatch.setattr(
        agents_mod,
        "stored_agent",
        lambda agent_id, user_id=None: SimpleNamespace(version=2, config=CONFIG),
    )


def _agent() -> Agent:
    agent = Agent(id="sales", name="Sales", tools=[])
    attach(agent, CONFIG)
    return agent


def _hook(agent: Agent, run_id: str = "r1") -> None:
    runtime.lease_for_run(
        agent, "sales", CONFIG, SimpleNamespace(run_id=run_id, metadata={})
    )


@pytest.fixture
def mcp(monkeypatch: pytest.MonkeyPatch) -> None:
    """agno's MCP connect, which lists the tools, as a success."""

    async def connected(self: Any, force: bool = False) -> bool:
        return True

    monkeypatch.setattr(runtime.MCPTools, "connect", connected)


async def _connect(agent: Agent) -> Any:
    """The start hook, which takes a deferred lease, then agno's connect of
    the run's toolkit."""
    tools = toolbox_tools(agent)
    assert tools is not None
    await runtime.start_hook.async_check(None, agent)
    assert await tools.connect() is True
    return tools


async def test_the_hook_adopts_the_guards_lease(sup: Supervisor, stored: None) -> None:
    # The guard named the version by a link's pin; the hook by the current
    # one: the same connections, so the same process.
    taken = sup.lease(ProcessKey("agent", "sales", 5, KEY.sources))
    token = runtime.guard_leases.set({"sales": taken})
    try:
        agent = _agent()
        _hook(agent)
    finally:
        runtime.guard_leases.reset(token)
    tools = toolbox_tools(agent)
    assert tools is not None and tools.lease is taken and taken.adopted
    assert taken.process.leases == 1
    assert len(sup.processes(lambda k: True)) == 1
    # agno's finally closes it even when the run ends before connect.
    assert tools in agent._mcp_tools_initialized_on_run
    await tools.close()
    assert taken.released and taken.process.leases == 0


async def test_the_hook_takes_its_own_lease_and_refuses_a_second_run(
    sup: Supervisor, stored: None, mcp: None
) -> None:
    agent = _agent()
    _hook(agent)
    tools = toolbox_tools(agent)
    assert tools is not None and tools.lease is None and tools.pending is not None
    with pytest.raises(InputCheckError, match="already serve run r1"):
        _hook(agent, "r2")
    await _connect(agent)
    assert tools.lease is not None and tools.pending is None
    _hook(agent)  # the same run: nothing new
    assert tools.lease.process.leases == 1
    with pytest.raises(InputCheckError, match="already serve run r1"):
        _hook(agent, "r2")
    await tools.close()
    # A second run finds the process serving: the hook leases it at once.
    again = _agent()
    _hook(again, "r3")
    assert toolbox_tools(again).lease is not None  # type: ignore[union-attr]
    await toolbox_tools(again).close()  # type: ignore[union-attr]


async def test_the_hook_starts_no_process_on_the_event_loop(
    sup: Supervisor, stored: None, mcp: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A start waits for the child's health for up to 15 s; on the loop it
    would hold the API's one worker. The hook leaves it to the start hook,
    which runs it in a thread."""
    import threading

    loop_thread = threading.get_ident()
    started_on: list[int] = []
    start = Supervisor._start

    def recorded(self: Any, *args: Any, **kwargs: Any) -> None:
        started_on.append(threading.get_ident())
        start(self, *args, **kwargs)

    monkeypatch.setattr(Supervisor, "_start", recorded)
    agent = _agent()
    _hook(agent)
    assert started_on == []
    tools = await _connect(agent)
    assert started_on and loop_thread not in started_on
    assert tools.lease.process.state == "running"
    await tools.close()
    assert tools.lease is None


async def test_the_hook_refuses_at_capacity(sup: Supervisor, stored: None) -> None:
    sup.max_processes = 1
    busy = sup.lease(ProcessKey("agent", "crm", 1, (("x", "c9", 1),)))
    with pytest.raises(InputCheckError, match="busy"):
        _hook(_agent())
    busy.release()


class _Done(Model):
    """Answers ``DONE`` without calling a tool."""

    def __init__(self) -> None:
        super().__init__(id="done", name="Done", provider="Done")

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="DONE")

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="DONE")

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="DONE")

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="DONE")

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _loaded(monkeypatch: pytest.MonkeyPatch) -> Agent:
    """The agent as the load hook leaves it: its Toolbox tools, the run
    check and the start hook (the connection check passes)."""
    import runtime.guard as guard_mod
    from app._agent_load import _attach_run_check

    monkeypatch.setattr(guard_mod, "connection_refusal", lambda *a: None)
    agent = Agent(id="sales", name="Sales", model=_Done(), tools=[], telemetry=False)
    attach(agent, CONFIG)
    _attach_run_check(agent, CONFIG)
    return agent


def _failing_loader(exc: Exception) -> Any:
    def load(*_: Any) -> Rendered:
        raise exc

    return load


@pytest.mark.parametrize(
    "case",
    ["start_fails", "connection_gone", "owner_disabled", "capacity_after_probe"],
)
async def test_a_deferred_start_that_fails_ends_the_run_with_the_refusal(
    sup: Supervisor,
    stored: None,
    mcp: None,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """No process serves, so the pre-hook defers the start; when the start
    fails, the run ends with the refusal (agno's pre-hook path), never as a
    run without its Toolbox tools."""
    from agno.run.base import RunStatus

    from runtime.resolve import ConnectionOwnerDisabled, SourceConnectionGone

    busy = None
    if case == "start_fails":
        sup._loader = _failing_loader(runtime.ToolboxUnavailable("port in use"))
        expected = "port in use"
    elif case == "connection_gone":
        sup._loader = _failing_loader(SourceConnectionGone("sales", "shop"))
        expected = "shop"
    elif case == "owner_disabled":
        sup._loader = _failing_loader(
            ConnectionOwnerDisabled("sales", "shop", "bob", "my_shop")
        )
        expected = "bob"
    else:
        # The probe saw room; another key took the last slot before the start.
        sup.max_processes = 1
        monkeypatch.setattr(sup, "lease_serving", lambda *a, **k: None)
        busy = sup.lease(ProcessKey("agent", "crm", 1, (("x", "c9", 1),)))
        expected = "busy"
    connected: list[Any] = []

    async def connect(self: Any, force: bool = False) -> bool:
        connected.append(self)
        return True

    monkeypatch.setattr(runtime.MCPTools, "connect", connect)
    agent = _loaded(monkeypatch)
    output = await agent.arun("hi")
    assert output.status == RunStatus.error
    assert expected in str(output.content)
    assert connected == []  # no tool listing: the run never reached its model
    tools = toolbox_tools(agent)
    assert tools is not None and tools.lease is None and tools.pending is None
    assert all(p.leases == 0 for p in sup.processes(lambda k: k.agent_id == "sales"))
    if busy is not None:
        busy.release()


async def test_a_deferred_start_runs_through_agnos_hooks_off_the_loop(
    sup: Supervisor, stored: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno awaits the start hook: the process starts in a thread and the
    toolkit connects on the stored lease, which agno releases at the end."""
    import threading

    from agno.run.base import RunStatus

    loop_thread = threading.get_ident()
    started_on: list[int] = []
    start = Supervisor._start

    def recorded(self: Any, *args: Any, **kwargs: Any) -> None:
        started_on.append(threading.get_ident())
        start(self, *args, **kwargs)

    monkeypatch.setattr(Supervisor, "_start", recorded)
    held: list[Any] = []

    async def connect(self: Any, force: bool = False) -> bool:
        held.append(self.lease)
        return True

    monkeypatch.setattr(runtime.MCPTools, "connect", connect)
    agent = _loaded(monkeypatch)
    output = await agent.arun("hi")
    assert output.status == RunStatus.completed
    assert started_on and loop_thread not in started_on
    assert len(held) == 1 and held[0] is not None
    assert held[0].released


async def test_connect_takes_a_start_the_hook_did_not_await(
    sup: Supervisor, stored: None, mcp: None
) -> None:
    """When the start hook ran as its sync check, connect() takes the
    deferred start; one that fails there connects nothing and holds no
    lease."""
    agent = _agent()
    _hook(agent)
    tools = toolbox_tools(agent)
    assert tools is not None and tools.pending is not None
    assert await tools.connect() is True
    assert tools.pending is None and tools.lease is not None
    await tools.close()
    assert sup.processes(lambda k: True)[0].leases == 0

    sup._loader = _failing_loader(runtime.ToolboxUnavailable("port in use"))
    sup.stop_all()
    agent = _agent()
    _hook(agent)
    tools = toolbox_tools(agent)
    assert tools is not None and await tools.connect() is False
    assert tools.lease is None and tools.pending is None


async def test_an_agent_run_sync_first_gets_its_toolbox_tools_on_an_async_run(
    sup: Supervisor, stored: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno normalises the hooks once, for the first run's mode: after a
    sync run the start hook stays its sync check, and the async run still
    connects its toolkit on a lease of a started process. The sync run
    itself has no Toolbox tools (agno connects MCP tools only when async)."""
    from agno.run.base import RunStatus

    held: list[Any] = []

    async def connect(self: Any, force: bool = False) -> bool:
        held.append(self.lease)
        return True

    monkeypatch.setattr(runtime.MCPTools, "connect", connect)
    agent = _loaded(monkeypatch)
    # In a thread, as a sync run has no running event loop.
    sync = await asyncio.to_thread(agent.run, "hi")
    assert sync.status == RunStatus.completed
    assert held == [] and sup.processes(lambda k: True) == []
    assert runtime.start_hook.check in (agent.pre_hooks or [])
    output = await agent.arun("hi")
    assert output.status == RunStatus.completed
    assert len(held) == 1 and held[0] is not None and held[0].released


def test_a_sync_run_of_a_loaded_agent_runs(
    sup: Supervisor, stored: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno's sync ``run()`` refuses a coroutine pre-hook; the start hook
    does nothing there, and the run takes no lease."""
    from agno.run.base import RunStatus

    agent = _loaded(monkeypatch)
    output = agent.run("hi")
    assert output.status == RunStatus.completed
    tools = toolbox_tools(agent)
    assert tools is not None and tools.lease is None and tools.pending is None
    assert sup.processes(lambda k: True) == []


def test_a_sync_run_takes_no_lease(sup: Supervisor, stored: None) -> None:
    agent = _agent()
    _hook(agent)  # no running loop
    tools = toolbox_tools(agent)
    assert tools is not None and tools.lease is None


async def test_the_hook_refuses_an_agent_applied_meanwhile(
    sup: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    import runtime.agents as agents_mod

    newer = {
        **CONFIG,
        "dependencies": {"toolbox": {"sources": {"inv": PG}}, "sources": {}},
    }
    monkeypatch.setattr(
        agents_mod,
        "stored_agent",
        lambda agent_id, user_id=None: SimpleNamespace(version=3, config=newer),
    )
    with pytest.raises(InputCheckError, match="applied while this run started"):
        _hook(_agent())
    assert sup.processes(lambda k: True) == []


def test_run_refusal_releases_what_it_took_when_a_later_member_is_refused(
    sup: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    import db.session
    import runtime.agents as agents_mod
    import runtime.guard as guard

    monkeypatch.setattr(
        db.session,
        "get_postgres_db",
        lambda: SimpleNamespace(
            get_component=lambda *a, **k: {"component_type": "team"}
        ),
    )
    monkeypatch.setattr(
        runtime, "_runs_agents", lambda *a: iter([("sales", None), ("crm", None)])
    )
    monkeypatch.setattr(
        agents_mod,
        "stored_agent",
        lambda agent_id, user_id=None: SimpleNamespace(version=2, config=CONFIG),
    )
    refused = ApiError(409, "source_connection_gone", "gone")
    monkeypatch.setattr(
        guard,
        "connection_refusal",
        lambda agent_id, config: refused if agent_id == "crm" else None,
    )
    refusal, leases = runtime.run_refusal("teams", "crew")
    assert refusal is refused and leases == {}
    [proc] = sup.processes(lambda k: True)
    assert proc.leases == 0

    monkeypatch.setattr(guard, "connection_refusal", lambda *a: None)
    sup.max_processes = 1
    proc.leases = 1  # busy: the ceiling has no room for crm's process
    refusal, leases = runtime.run_refusal("teams", "crew")
    assert refusal is not None and refusal.status_code == 503
    assert refusal.error_id == "toolbox_at_capacity"
    assert refusal.headers == {"Retry-After": "5"}
    assert proc.leases == 1  # sales's lease on it was given back
    proc.leases = 0


def test_the_guard_publishes_its_leases_and_releases_the_unadopted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    import runtime.guard as guard_mod

    released: list[str] = []
    seen: list[Any] = []

    def lease(name: str) -> Any:
        return SimpleNamespace(
            adopted=name == "adopted", release=lambda: released.append(name)
        )

    monkeypatch.setattr(
        runtime,
        "run_refusal",
        lambda *a: (None, {"sales": lease("adopted"), "crm": lease("left")}),
    )
    monkeypatch.setattr(guard_mod, "_conversion_refusal", lambda *a: None)
    monkeypatch.setattr(guard_mod, "get_scoped_user_id", lambda request: "adam")

    async def ran(request: Any) -> Any:
        seen.append(dict(runtime.guard_leases.get() or {}))
        return PlainTextResponse("ran")

    app = Starlette(routes=[Route("/{path:path}", ran, methods=["POST"])])
    client = TestClient(guard_mod.RunGuardMiddleware(app))
    assert client.post("/teams/crew/runs", data={"message": "hi"}).text == "ran"
    assert set(seen[0]) == {"sales", "crm"}
    assert released == ["left"]
    assert runtime.guard_leases.get() is None


def test_a_call_is_refused_while_an_owner_is_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import connections.service

    owner = {"disabled": True}
    reads: list[int] = []

    def by_ids(ids: Any) -> Any:
        reads.append(1)
        return {
            i: SimpleNamespace(
                scope="personal",
                owner_disabled=owner["disabled"],
                owner="devuser",
                name="shop_ro",
                type="postgres",
                config={},
            )
            for i in ids
        }

    monkeypatch.setattr(
        connections.service,
        "get_connections_service",
        lambda: SimpleNamespace(by_ids=by_ids),
    )
    runtime._owners.clear()
    key = ProcessKey("agent", "sales", 1, (("shop", str(uuid4()), 1),))
    refusal = runtime.owner_refusal("sales", key)
    assert refusal is not None and "connection_owner_disabled" in refusal
    assert "source 'shop'" in refusal
    owner["disabled"] = False
    assert runtime.owner_refusal("sales", key) is not None  # read within 5 s
    assert len(reads) == 1
    runtime._owners.clear()
    assert runtime.owner_refusal("sales", key) is None
    # A connection that is gone refuses too.
    monkeypatch.setattr(
        connections.service,
        "get_connections_service",
        lambda: SimpleNamespace(by_ids=lambda ids: {}),
    )
    runtime._owners.clear()
    refusal = runtime.owner_refusal("sales", key)
    assert refusal is not None and "has no connection" in refusal
    runtime._owners.clear()


def test_a_call_is_refused_while_a_cloud_identity_owner_is_not_an_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A personal or agent-owned connection that signs in as the instance's
    own cloud identity stops serving once its owner is not an admin, as
    ``SourcesService.load`` refuses to start a process on it."""
    import connections.service

    admins = {"devuser"}
    admin_reads: list[str] = []
    rows: dict[str, Any] = {}

    def is_admin(owner: str) -> bool:
        admin_reads.append(owner)
        return owner in admins

    monkeypatch.setattr(connections.service, "owner_is_admin", is_admin)
    monkeypatch.setattr(
        connections.service,
        "get_connections_service",
        lambda: SimpleNamespace(by_ids=lambda ids: {i: rows[str(i)] for i in ids}),
    )

    def row(scope: str, type_: str, config: dict[str, Any]) -> Any:
        return SimpleNamespace(
            scope=scope,
            owner_disabled=False,
            owner="devuser",
            name="lake",
            type=type_,
            config=config,
        )

    def key_for(connection: Any) -> ProcessKey:
        connection_id = str(uuid4())
        rows[connection_id] = connection
        return ProcessKey("agent", "sales", 1, (("lake", connection_id, 1),))

    runtime._owners.clear()
    bigquery = key_for(row("personal", "bigquery", {"project": "acmedev"}))
    assert runtime.owner_refusal("sales", bigquery) is None
    admins.clear()
    assert runtime.owner_refusal("sales", bigquery) is None  # read within 5 s
    assert admin_reads == ["devuser"]
    runtime._owners.clear()
    refusal = runtime.owner_refusal("sales", bigquery)
    assert refusal is not None
    assert "source 'lake'" in refusal and "devuser is not an admin" in refusal
    # An agent-owned redis connection with useGCPIAM is refused the same way.
    redis = key_for(row("agent", "redis", {"useGCPIAM": True}))
    assert runtime.owner_refusal("sales", redis) is not None
    # An instance connection, and a type that uses its own login, are not.
    assert (
        runtime.owner_refusal("sales", key_for(row("instance", "bigquery", {}))) is None
    )
    assert (
        runtime.owner_refusal("sales", key_for(row("personal", "postgres", {}))) is None
    )
    assert (
        runtime.owner_refusal(
            "sales", key_for(row("personal", "redis", {"useGCPIAM": False}))
        )
        is None
    )
    runtime._owners.clear()


def test_a_call_must_agree_with_the_runs_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    import runtime.override as override

    mine = uuid4()
    pins: dict[str, Any] = {"r1": None, "r2": {"shop": mine}, "r3": {"prod": uuid4()}}
    monkeypatch.setattr(
        override, "run_overrides", lambda agent_id, run_id, marked: pins[run_id]
    )
    agent_key = ProcessKey("agent", "sales", 1, (("shop", "c1", 1),))
    override_key = ProcessKey("override", "sales", 1, (("shop", str(mine), 1),))

    def ctx(run_id: str) -> Any:
        return SimpleNamespace(run_id=run_id, metadata={})

    assert runtime.pin_refusal("sales", agent_key, ctx("r1")) is None
    assert runtime.pin_refusal("sales", agent_key, ctx("r3")) is None  # an ibmi pin
    assert runtime.pin_refusal("sales", override_key, ctx("r2")) is None
    assert runtime.pin_refusal("sales", agent_key, ctx("r2")) is not None
    assert runtime.pin_refusal("sales", override_key, ctx("r1")) is not None


def test_via_names_an_overridden_source() -> None:
    config = {"dependencies": {"sources": {"shop": {"connection": "c1"}}}}
    held = ProcessKey("override", "sales", 1, (("inv", "c1", 1), ("shop", "c9", 1)))
    assert runtime._via(held, "shop", config) == "override"
    assert (
        runtime._via(
            held, "inv", {"dependencies": {"sources": {"inv": {"connection": "c1"}}}}
        )
        == "agent"
    )
    assert runtime._via(KEY, "shop", config) == "agent"


def test_the_boot_check_finds_agnos_per_call_session() -> None:
    runtime.check_per_call_session()


def test_the_toolkit_asks_for_a_session_per_call() -> None:
    tools = ToolboxMCPTools("sales", confirm=[])
    assert tools.should_use_temporary_run_session(None) is True


async def test_a_call_without_a_lease_runs_nothing() -> None:
    tools = ToolboxMCPTools("sales", confirm=[])
    with pytest.raises(Exception, match="holds no Toolbox process"):
        async with tools.get_temporary_session_for_run():
            pass


def test_slack_gives_each_toolbox_run_a_fresh_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import interfaces.slack as slack

    loads: list[Agent] = []

    def load(agent_os: Any, agent_id: str) -> Agent:
        agent = _agent()
        loads.append(agent)
        return agent

    monkeypatch.setattr(slack, "load_stored_agent", load)
    bot = slack.StoredAgent(None, "sales", load(None, "sales"))
    assert bot.description is loads[0].description  # attributes: the cached one
    first, second = bot.arun, bot.arun
    assert first.__self__ is not second.__self__  # type: ignore[attr-defined]
    assert first.__self__ is not loads[0]  # type: ignore[attr-defined]


def test_slack_reuses_an_agent_without_toolbox_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import interfaces.slack as slack

    plain = Agent(id="hr", name="HR", tools=[])
    monkeypatch.setattr(slack, "load_stored_agent", lambda *a: plain)
    bot = slack.StoredAgent(None, "hr", plain)
    assert bot.arun.__self__ is plain  # type: ignore[attr-defined]


def test_explore_plans_each_op_on_its_type() -> None:
    from connections.explore import ColumnsOp, DescribeOp, SchemasOp, SqlOp, TablesOp
    from connections.explore_toolbox import plan

    def conn(type_: str) -> Any:
        return SimpleNamespace(type=type_, name="c")

    assert plan(SqlOp(op="sql", statement="SELECT 1"), conn("mysql"))[:2] == (
        "execute_sql",
        {"sql": "SELECT 1"},
    )
    tool, args, shape = plan(
        TablesOp(op="tables", schema_name="public"), conn("postgres")
    )
    assert (tool, args) == ("list_tables", {"output_format": "simple"})
    rows = [
        {"schema_name": "public", "object_name": "t", "object_details": {"name": "t"}},
        {"schema_name": "seed", "object_name": "u", "object_details": {}},
    ]
    assert shape(rows) == [{"schema_name": "public", "object_name": "t"}]
    # SQLite's simple form is a JSON text holding the name alone.
    _, _, shape = plan(TablesOp(op="tables"), conn("sqlite"))
    assert shape([{"object_details": '{"name":"items"}'}]) == [
        {"schema_name": "main", "object_name": "items"}
    ]
    tool, args, shape = plan(SchemasOp(op="schemas", filter="sup%"), conn("mysql"))
    assert (tool, args) == ("execute_sql", {"sql": "SHOW DATABASES"})
    assert shape([{"Database": "support"}, {"Database": "sys"}]) == [
        {"schema_name": "support"}
    ]
    assert plan(SchemasOp(op="schemas"), conn("postgres"))[0] == "list_schemas"
    _, args, _ = plan(
        ColumnsOp(op="columns", schema_name="public", table_name="orders"),
        conn("postgres"),
    )
    assert "table_schema = 'public' AND table_name = 'orders'" in args["sql"]
    _, args, _ = plan(
        ColumnsOp(op="columns", schema_name="main", table_name="orders"), conn("sqlite")
    )
    assert args["sql"].endswith("FROM pragma_table_info('orders')")

    for op, code, status in (
        (SchemasOp(op="schemas"), "explore_op_unsupported", 400),
        (
            ColumnsOp(op="columns", schema_name="main", table_name="o'; DROP"),
            "invalid_identifier",
            422,
        ),
        (DescribeOp(op="describe", object_name="A.B"), "explore_ibmi_only", 400),
    ):
        with pytest.raises(ApiError) as caught:
            plan(op, conn("sqlite"))
        assert (caught.value.status_code, caught.value.error_id) == (status, code)


def test_an_explore_tool_must_match_the_connection() -> None:
    from connections.explore import ToolOp
    from connections.explore_toolbox import tool_document

    conn = SimpleNamespace(type="postgres", name="shop_ro")
    definition = {
        "type": "postgres-sql",
        "source": "shop",
        "description": "Top.",
        "statement": "SELECT '${IXS0_P}'",
    }
    op = ToolOp(op="tool", tool="top", definition=definition, source_type="mysql")
    with pytest.raises(ApiError) as caught:
        tool_document(op, conn)  # type: ignore[arg-type]
    assert caught.value.error_id == "source_type_mismatch"
    op = ToolOp(op="tool", tool="top", definition=definition, source_type="postgres")
    document = tool_document(op, conn)  # type: ignore[arg-type]
    assert document["source"] == "explore"
    # A reference in the statement reaches Toolbox as text, never a value.
    from toolbox.render import render

    rendered = render(
        {"explore": {"type": "postgres", "host": "h"}}, {"top": document}, []
    )
    assert "${IXS0_P}" not in rendered
    with pytest.raises(ApiError) as caught:
        tool_document(  # type: ignore[arg-type]
            ToolOp(
                op="tool",
                tool="top",
                definition={"type": "postgres-sql"},
                source_type="postgres",
            ),
            conn,
        )
    assert caught.value.error_id == "manifest_invalid"


async def test_a_cancelled_call_start_gives_its_count_back(sup: Supervisor) -> None:
    import threading

    held = sup.lease(KEY)
    started, go = threading.Event(), threading.Event()
    real = sup.begin_call

    def slow(lease: Any, **kwargs: Any) -> Any:
        started.set()
        go.wait(5)
        return real(lease, **kwargs)

    sup.begin_call = slow  # type: ignore[method-assign]
    tools = ToolboxMCPTools("sales", confirm=[])
    tools.hold(held, "r1")

    async def call() -> None:
        async with tools.get_temporary_session_for_run(SimpleNamespace(run_id="r1")):
            pass

    import runtime.override as override

    override_patch = override.run_overrides
    override.run_overrides = lambda *a, **k: None  # type: ignore[assignment]
    runtime._owners[KEY.sources[0][1]] = (float("inf"), None)
    try:
        task = asyncio.ensure_future(call())
        await asyncio.to_thread(started.wait, 5)
        task.cancel()
        go.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(100):
            if held.process.in_flight == 0:
                break
            await asyncio.sleep(0.02)
        assert held.process.in_flight == 0
    finally:
        override.run_overrides = override_patch  # type: ignore[assignment]
        runtime._owners.clear()
        held.release()


def test_a_drain_clears_a_failed_start(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("IXORA_TOOLBOX_BIN", "/bin/sh")

    def loader(*_: object) -> Rendered:
        raise LookupError("no value")

    sup = Supervisor(tmp_path, idle_seconds=900, max_processes=24, loader=loader)
    with pytest.raises(Exception, match="no value"):
        sup.lease(KEY)
    assert sup.state(lambda k: True)[0] == "error"
    sup.drain(lambda k: k.agent_id == "sales")
    assert sup.state(lambda k: True) == ("stopped", 0, None)


async def test_a_call_waits_on_the_loop_for_a_slot_then_is_refused(
    sup: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    import runtime.override as override

    monkeypatch.setattr(override, "run_overrides", lambda *a, **k: None)
    monkeypatch.setitem(runtime._owners, KEY.sources[0][1], (float("inf"), None))
    monkeypatch.setattr(runtime, "CALL_SECONDS", 1.0)
    sup.max_calls = 1
    held = sup.lease(KEY)
    tools = ToolboxMCPTools("sales", confirm=[])
    tools.hold(held, "r1")
    taken = sup.begin_call(held)

    # Every slot stays taken: refused after the call timeout, nothing counted.
    with pytest.raises(runtime.ToolboxBusy):
        await tools._slot(sup, held, SimpleNamespace(run_id="r1"))
    assert taken.in_flight == 1

    # A slot that frees while the call waits is taken; the loop stays free.
    async def free_soon() -> None:
        await asyncio.sleep(0.2)
        sup.end_call(taken)

    freer = asyncio.ensure_future(free_soon())
    proc = await tools._slot(sup, held, SimpleNamespace(run_id="r1"))
    await freer
    assert proc is taken and proc.in_flight == 1
    sup.end_call(proc)
    held.release()


# ---------------------------------------------------------------------------
# Override processes
# ---------------------------------------------------------------------------

MINE, THEIRS = str(uuid4()), str(uuid4())


@pytest.fixture
def by_route(sup: Supervisor, monkeypatch: pytest.MonkeyPatch) -> None:
    """``_key`` as :meth:`sources.service.SourcesService.agent_key` builds it:
    an overridden source runs on the override's connection, on an
    ``override`` key."""

    def key(agent_id: str, version: Any, config: Any, overrides: Any) -> ProcessKey:
        chosen = {n: str(c) for n, c in (overrides or {}).items() if n == "shop"}
        sources = (("shop", chosen.get("shop", "c1"), 1),)
        return ProcessKey("override" if chosen else "agent", agent_id, version, sources)

    monkeypatch.setattr(runtime, "_key", key)


def _routed(agent: Agent, run_id: str, connection: str | None) -> None:
    from auth.principals import Principal
    from runtime.override import RunRoute, run_route

    route = (
        None
        if connection is None
        else RunRoute(
            "sales",
            {"shop": UUID(connection)},
            Principal(uuid4(), "devuser", "member", False),
        )
    )
    token = run_route.set(route)
    try:
        runtime.lease_for_run(
            agent, "sales", CONFIG, SimpleNamespace(run_id=run_id, metadata={})
        )
    finally:
        run_route.reset(token)


async def test_each_route_gets_its_own_process_and_a_route_is_shared(
    sup: Supervisor, stored: None, by_route: None, mcp: None
) -> None:
    agents = [_agent() for _ in range(4)]
    _routed(agents[0], "r1", None)  # the agent's own connections
    _routed(agents[1], "r2", MINE)
    await _connect(agents[1])
    _routed(agents[2], "r3", MINE)  # the same override: the same process
    _routed(agents[3], "r4", THEIRS)
    for agent in (agents[0], agents[2], agents[3]):
        await _connect(agent)
    held = [toolbox_tools(a).lease for a in agents]  # type: ignore[union-attr]
    kinds = [lease.key.kind for lease in held]  # type: ignore[union-attr]
    assert kinds == ["agent", "override", "override", "override"]
    procs = [lease.process for lease in held]  # type: ignore[union-attr]
    assert procs[1] is procs[2]
    assert len({id(p) for p in procs}) == 3
    assert procs[1].leases == 2
    for agent in agents:
        await toolbox_tools(agent).close()  # type: ignore[union-attr]
    assert all(p.leases == 0 for p in procs)


async def test_a_continue_after_its_process_stopped_starts_the_same_key(
    sup: Supervisor, stored: None, by_route: None, mcp: None
) -> None:
    """No pre-hook runs on a continue: ``connect`` leases the process of
    the route the guard published, started again when it stopped."""
    from auth.principals import Principal
    from runtime.override import RunRoute, run_route

    agent = _agent()
    _routed(agent, "r1", MINE)
    tools = await _connect(agent)
    assert tools.lease is not None
    paused = tools.lease.key
    first = tools.lease.process
    await tools.close()
    sup.stop(lambda k: k == paused)
    assert first.state in ("stopping", "stopped")

    resumed = ToolboxMCPTools("sales", confirm=[], config=CONFIG)
    token = run_route.set(
        RunRoute(
            "sales", {"shop": UUID(MINE)}, Principal(uuid4(), "admin", "admin", True)
        )
    )
    try:
        lease = await asyncio.to_thread(resumed._lease_for_continue)
    finally:
        run_route.reset(token)
    assert lease.key == paused and lease.process is not first
    assert lease.process.state == "running"
    lease.release()


async def test_a_call_on_a_process_its_pin_does_not_name_runs_nothing(
    sup: Supervisor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run pinned to ``my_shop`` whose toolkit reached the agent's own
    process is refused at the call, before a call slot is taken."""
    import runtime.override as override

    monkeypatch.setattr(override, "run_overrides", lambda *a, **k: {"shop": UUID(MINE)})
    monkeypatch.setitem(runtime._owners, KEY.sources[0][1], (float("inf"), None))
    held = sup.lease(KEY)
    tools = ToolboxMCPTools("sales", confirm=[])
    tools.hold(held, "r1")
    with pytest.raises(runtime.ToolboxError, match="pinned to other connections"):
        async with tools.get_temporary_session_for_run(
            SimpleNamespace(run_id="r1", metadata={"ixora_override": True})
        ):
            pass
    assert held.process.in_flight == 0
    held.release()


def test_explore_plans_only_the_tools_a_type_really_has() -> None:
    from connections.explore import SchemasOp, SqlOp, TablesOp
    from connections.explore_toolbox import plan
    from sources.service import explore_prebuilt

    def conn(type_: str) -> Any:
        return SimpleNamespace(type=type_, name="c")

    def refused(op: Any, type_: str) -> None:
        with pytest.raises(ApiError) as caught:
            plan(op, conn(type_))
        assert caught.value.error_id == "explore_op_unsupported"

    # BigQuery's prebuilt file has no list_tables, MSSQL's no list_schemas.
    refused(TablesOp(op="tables"), "bigquery")
    refused(SchemasOp(op="schemas"), "mssql")
    refused(SchemasOp(op="schemas"), "clickhouse")
    # A managed Postgres ships postgres-list-schemas: today's arguments.
    for type_ in ("cloud-sql-postgres", "alloydb-postgres"):
        tool, args, _ = plan(SchemasOp(op="schemas"), conn(type_))
        assert (tool, args) == ("list_schemas", {"limit": 1000})
    # Another kind is called without arguments; its rows come back as they are.
    tool, args, shape = plan(SchemasOp(op="schemas"), conn("bigtable"))
    assert (tool, args, shape) == ("list_schemas", {}, None)
    # Spanner's sql runs the read-only tool, which the process attaches.
    assert plan(SqlOp(op="sql", statement="SELECT 1"), conn("spanner"))[0] == (
        "execute_sql_readonly"
    )
    entry = explore_prebuilt("explore", {"type": "spanner"})
    assert entry is not None
    assert "execute_sql_readonly" not in entry["exclude"]
    assert "execute_sql" in entry["exclude"]
    assert plan(SqlOp(op="sql", statement="SELECT 1"), conn("oracle"))[0] == (
        "execute_sql"
    )


def test_explore_shapes_list_tables_rows_by_their_keys() -> None:
    from connections.explore import TablesOp
    from connections.explore_toolbox import plan

    def shape(type_: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        conn = SimpleNamespace(type=type_, name="c")
        return plan(TablesOp(op="tables"), conn)[2](rows)

    oracle = {"TABLE_NAME": "EMP", "OWNER": "HR"}
    assert shape("oracle", [oracle]) == [oracle]
    assert shape("snowflake", [{"TABLE_NAME": "T"}]) == [{"TABLE_NAME": "T"}]
    assert shape("sqlite", [{"object_details": '{"name":"items"}'}]) == [
        {"schema_name": "main", "object_name": "items"}
    ]
    # Only SQLite's tables live in main.
    assert shape("oceanbase", [{"object_details": '{"name":"t"}'}]) == [
        {"schema_name": None, "object_name": "t"}
    ]


def test_explore_sends_only_the_arguments_a_tool_declares() -> None:
    from connections.explore_toolbox import declared

    sqlite = {"properties": {"output_format": {}, "table_names": {}}}
    clickhouse = {"properties": {"database": {}}, "required": ["database"]}
    args = {"output_format": "simple"}
    assert declared(args, sqlite) == args
    assert declared(args, clickhouse) == {}
    assert declared(args, {"type": "object"}) == {}  # no parameters at all
    assert declared(args, None) == args  # unknown: as planned


def test_a_spanner_explore_process_serves_the_read_only_sql_tool() -> None:
    from sources.service import explore_prebuilt
    from toolbox.render import documents

    source = {"type": "spanner", "project": "p", "instance": "i", "database": "d"}
    entry = explore_prebuilt("explore", source)
    tools = {
        d["name"]: d
        for d in documents({"explore": source}, {}, [entry])
        if d["kind"] == "tool"
    }
    assert tools["execute_sql_readonly"]["readOnly"] is True
    assert "execute_sql" not in tools
    assert set(tools) == {"execute_sql_readonly", "list_tables"}


def test_explore_tables_filters_only_rows_that_name_a_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A schema filter keeps the rows that name no schema and says in the
    envelope that it was not applied to them; rows that name another schema
    are dropped."""
    import connections.explore_toolbox as explore_toolbox
    import runtime.audit
    import sources.service
    import toolbox.service
    from connections.explore import TablesOp

    returned: list[dict[str, Any]] = []

    class Lease:
        def release(self) -> None:
            pass

    class Supervisor:
        def lease(self, *a: Any, **k: Any) -> Lease:
            return Lease()

    service = SimpleNamespace(explore_key=lambda c: SimpleNamespace(sources=()))
    monkeypatch.setattr(sources.service, "get_sources_service", lambda: service)
    monkeypatch.setattr(toolbox.service, "get_supervisor", Supervisor)
    monkeypatch.setattr(toolbox.service, "input_schema", lambda *a: None)
    monkeypatch.setattr(toolbox.service, "call_on", lambda *a: list(returned))
    monkeypatch.setattr(runtime.audit, "record_call", lambda *a: None)
    monkeypatch.setattr(explore_toolbox, "_ran_as", lambda c: "app")

    def explore(type_: str, rows: list[dict[str, Any]]) -> Any:
        returned[:] = rows
        conn = SimpleNamespace(type=type_, name="c", id=None)
        op = TablesOp(op="tables", schema_name="shop")
        return explore_toolbox.run(SimpleNamespace(name="alice"), conn, op)

    pg = explore(
        "postgres",
        [
            {"schema_name": "shop", "object_name": "orders"},
            {"schema_name": "other", "object_name": "t"},
        ],
    )
    assert pg["data"] == [{"schema_name": "shop", "object_name": "orders"}]
    assert "note" not in pg["meta"]

    oracle = explore("oracle", [{"TABLE_NAME": "EMP", "OWNER": "HR"}])
    assert oracle["data"] == [{"TABLE_NAME": "EMP", "OWNER": "HR"}]
    assert "not applied to 1 of 1 rows" in oracle["meta"]["note"]

    oceanbase = explore("oceanbase", [{"object_details": '{"name":"t"}'}])
    assert oceanbase["data"] == [{"schema_name": None, "object_name": "t"}]
    assert "not applied" in oceanbase["meta"]["note"]
