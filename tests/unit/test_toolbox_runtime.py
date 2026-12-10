"""toolbox.runtime and the load hook: attach, confirmation, describing, run guard."""

from __future__ import annotations

from uuid import uuid4

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.os.routers.agents.schema import AgentResponse

import app._describe_no_connect  # noqa: F401  — installs the describe guard
from app._agent_load import _attach_toolbox
from app.errors import ApiError
from toolbox import runtime, service
from toolbox.runtime import ToolboxMCPTools, attach, confirm_tools, toolbox_tools
from toolbox.supervisor import (
    ProcessKey,
    Rendered,
    Supervisor,
    ToolboxNotInstalled,
    ToolboxUnavailable,
)

PG = {"type": "postgres", "host": "h", "port": 5432, "password": "${P}"}
MANAGED = {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}}


def _data(**toolbox: Any) -> dict[str, Any]:
    return {
        "id": "sales",
        "name": "Sales",
        "metadata": MANAGED,
        "dependencies": {"toolbox": toolbox, "sources": {}},
    }


class _Recorder:
    """A supervisor stand-in that records the agents it leases for."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.released: list[str] = []
        self.error = error

    def lease(self, key: ProcessKey, **_: Any) -> Any:
        self.calls.append(str(key.agent_id))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            key=key,
            process=SimpleNamespace(url="http://127.0.0.1:1/mcp"),
            release=lambda: self.released.append(str(key.agent_id)),
            adopted=False,
        )


@pytest.fixture(autouse=True)
def plain_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each agent's key without reading its connections."""
    monkeypatch.setattr(
        runtime,
        "_key",
        lambda agent_id, version, config, overrides: ProcessKey(
            "agent", agent_id, version, ()
        ),
    )


def _refusal(*args: Any) -> Any:
    refusal, leases = runtime.run_refusal(*args)
    if refusal is not None:
        assert leases == {}
    return refusal


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    return rec


def test_confirmation_comes_from_the_manifest_only() -> None:
    marker = {
        "sources": {"shop": PG, "prod": {"type": "ibmi"}},
        "tools": {
            "flag": {"type": "postgres-sql", "source": "shop", "confirm": True},
            "top": {"type": "postgres-sql", "source": "shop"},
            "holds": {"type": "ibmi-sql", "source": "prod", "confirm": True},
        },
        "prebuilt": [
            "shop",
            {"source": "shop", "toolsets": ["monitor"], "confirm": ["list_locks"]},
        ],
    }
    # No implicit confirmation: execute_sql is attached and does not pause.
    assert confirm_tools(marker) == ["flag", "list_locks"]


def test_attach_adds_one_toolkit_for_a_managed_toolbox_agent() -> None:
    agent = Agent(name="Sales", tools=[])
    data = _data(
        sources={"shop": PG},
        tools={"flag": {"type": "postgres-sql", "source": "shop", "confirm": True}},
        prebuilt=["shop"],
    )
    attach(agent, data)

    tools = toolbox_tools(agent)
    assert isinstance(tools, ToolboxMCPTools)
    assert tools.agent_id == "sales"
    assert tools.requires_confirmation_tools == ["flag"]
    assert len(agent.tools) == 1


@pytest.mark.parametrize(
    "data",
    [
        _data(sources={"prod": {"type": "ibmi"}}),
        {"id": "x", "metadata": MANAGED, "dependencies": {}},
        {**_data(sources={"shop": PG}), "metadata": {}},
    ],
)
def test_attach_skips_ibmi_only_absent_and_unmanaged(data: dict[str, Any]) -> None:
    agent = Agent(name="x", tools=[])
    attach(agent, data)
    assert agent.tools == []


def test_a_bad_marker_never_breaks_the_load(caplog) -> None:
    agent = Agent(name="Sales", tools=[])
    _attach_toolbox(agent, _data(sources={"shop": PG}, prebuilt=["nowhere"]))
    assert agent.tools == []
    assert "Could not attach Toolbox tools" in caplog.text


async def test_listing_an_agent_starts_no_child(recorder: _Recorder) -> None:
    agent = Agent(id="sales", name="Sales", tools=[])
    attach(agent, _data(sources={"shop": PG}, prebuilt=["shop"]))

    await AgentResponse.from_agent(agent)
    await AgentResponse.from_agent(agent)

    tools = toolbox_tools(agent)
    assert tools is not None and not tools.initialized
    assert recorder.calls == []


async def test_connect_points_at_the_runs_process(
    recorder: _Recorder, monkeypatch
) -> None:
    """``connect`` lists the tools on the process of the run's lease, and a
    connect that fails releases the lease at once."""
    seen: list[str | None] = []
    answer = [True]

    async def fake_connect(self: Any, force: bool = False) -> bool:
        seen.append(self.url)
        return answer[0]

    monkeypatch.setattr(runtime.MCPTools, "connect", fake_connect)
    tools = ToolboxMCPTools("sales", confirm=[])
    lease = recorder.lease(ProcessKey("agent", "sales", 1, ()))
    tools.hold(lease, "r1")
    assert await tools.connect() is True
    assert seen == ["http://127.0.0.1:1/mcp"]
    assert tools.lease is lease and recorder.released == []
    await tools.close()
    assert tools.lease is None and recorder.released == ["sales"]

    answer[0] = False
    tools.hold(recorder.lease(ProcessKey("agent", "sales", 1, ())), "r2")
    assert await tools.connect() is False
    assert recorder.released == ["sales", "sales"]


class _Db:
    """agno's component reads over dicts: ``versions[id][v]`` is a config,
    ``current[id]`` the current version, ``links[(id, v)]`` a version's
    links, ``owners[id]`` the owner (None: shared), ``types[id]`` the type
    (default agent)."""

    def __init__(
        self,
        versions: dict[str, dict[int, dict[str, Any]]],
        current: dict[str, int],
        *,
        links: dict[tuple[str, int], list[dict[str, Any]]] | None = None,
        owners: dict[str, str] | None = None,
        types: dict[str, str] | None = None,
        sessions: dict[str, Any] | None = None,
    ) -> None:
        self.versions = versions
        self.current = current
        self.links = links or {}
        self.owners = owners or {}
        self.types = types or {}
        self.sessions = sessions or {}

    def get_component(self, component_id: str, user_id: str | None = None) -> Any:
        if component_id not in self.versions:
            return None
        owner = self.owners.get(component_id)
        if user_id is not None and owner not in (None, user_id):
            return None
        return {
            "component_id": component_id,
            "component_type": self.types.get(component_id, "agent"),
            "user_id": owner,
        }

    def get_config(self, component_id: str, version: int | None = None) -> Any:
        version = self.current.get(component_id) if version is None else version
        config = self.versions.get(component_id, {}).get(version)  # type: ignore[arg-type]
        return None if config is None else {"config": config, "version": version}

    def get_links(self, component_id: str, version: int) -> list[dict[str, Any]]:
        return self.links.get((component_id, version), [])

    def get_session(
        self, session_id: str, session_type: Any = None, user_id: str | None = None
    ) -> Any:
        found = self.sessions.get(session_id)
        if found is None or (user_id is not None and found[0] != user_id):
            return None
        return found[1]


def _stored(monkeypatch: pytest.MonkeyPatch, fake: _Db) -> _Db:
    import db.session
    import runtime.agents

    def stored_agent(agent_id: str, user_id: str | None = None) -> Any:
        component = fake.get_component(agent_id, user_id)
        if component is None or component["component_type"] != "agent":
            return None
        row = fake.get_config(agent_id)
        return SimpleNamespace(version=row["version"], config=row["config"])

    monkeypatch.setattr(db.session, "get_postgres_db", lambda: fake)
    monkeypatch.setattr(runtime.agents, "stored_agent", stored_agent)
    return fake


def _member(child: str, version: int | None, kind: str = "member") -> dict[str, Any]:
    return {"link_kind": kind, "child_component_id": child, "child_version": version}


def test_run_refusal_when_the_child_cannot_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stored(
        monkeypatch,
        _Db(
            {
                "sales": {3: _data(sources={"shop": PG})},
                "plain": {3: {"metadata": MANAGED, "dependencies": {"sources": {}}}},
            },
            {"sales": 3, "plain": 3},
        ),
    )
    rec = _Recorder(ToolboxUnavailable("unable to connect: refused"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = _refusal("agents", "sales")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id, refusal.detail) == (
        502,
        "toolbox_unavailable",
        "unable to connect: refused",
    )

    rec = _Recorder(ToolboxNotInstalled("no binary"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = _refusal("agents", "sales")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (501, "toolbox_not_installed")

    # An agent without Toolbox sources, or an unknown one, is never started.
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    assert _refusal("agents", "plain") is None
    assert _refusal("agents", "nobody") is None
    assert _refusal("schedules", "sales") is None
    assert rec.calls == []


@pytest.mark.parametrize(
    ("field", "version"),
    [
        ("1", 1),
        (" 1", 1),
        ("1 ", 1),
        ("1.0", 1),
        ("+1", 1),
        ("1_0", 10),
        ("\u00b2", None),
        ("", None),
        ("1.5", None),
        ("one", None),
        (None, None),
    ],
)
def test_the_version_field_is_read_as_agno_reads_it(
    field: str | None, version: int | None
) -> None:
    """agno parses ``version`` as a lax pydantic int; anything that does not
    parse is agno's own 422, never a 500 here."""
    assert runtime.pinned_version(field) == version


def test_a_pinned_version_must_serve_the_current_toolbox_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The agent's one child serves the current version: a run pinned to a
    version with other Toolbox tools (and so another confirm list) is 409."""
    current = _data(sources={"shop": PG}, tools={"mark": {"source": "shop"}})
    old = _data(sources={"shop": PG}, tools={})
    _stored(monkeypatch, _Db({"sales": {1: old, 2: current, 3: current}}, {"sales": 3}))
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)

    for field in ("1", " 1", "1.0", "+1"):
        refusal = _refusal("agents", "sales", runtime.pinned_version(field))
        assert refusal is not None
        assert (refusal.status_code, refusal.error_id) == (409, "sources_changed")
        assert "Run the current version" in refusal.detail
    assert rec.calls == []
    # The same Toolbox definition, or the current version itself, runs.
    assert _refusal("agents", "sales", 2) is None
    assert _refusal("agents", "sales", 3) is None
    assert rec.calls == ["sales", "sales"]


def test_a_team_member_pinned_at_another_toolbox_version_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno loads a stored team's members at the versions its links pin,
    nested teams included: one pinned at a version with other Toolbox tools
    would get the child's current tools with its own confirm list."""
    current = _data(sources={"shop": PG}, tools={"mark": {"source": "shop"}})
    old = _data(sources={"shop": PG}, tools={})
    stock = _data(sources={"inv": PG})
    crew = {
        "members": [
            {"type": "agent", "agent_id": "sales"},
            {"type": "team", "team_id": "inner"},
        ]
    }
    inner = {
        "members": [
            {"type": "agent", "agent_id": "stock"},
            {"type": "team", "team_id": "crew"},  # a cycle ends
        ]
    }
    db = _stored(
        monkeypatch,
        _Db(
            {
                "crew": {1: crew, 2: crew},
                "inner": {1: inner},
                "sales": {1: old, 2: current},
                "stock": {1: stock},
            },
            {"crew": 2, "inner": 1, "sales": 2, "stock": 1},
            links={
                ("crew", 1): [_member("sales", 1), _member("inner", 1)],
                ("crew", 2): [_member("sales", 2), _member("inner", None)],
                ("inner", 1): [_member("stock", 1), _member("crew", None)],
            },
            types={"crew": "team", "inner": "team"},
        ),
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    assert _refusal("teams", "crew") is None
    assert rec.calls == ["sales", "stock"]

    # The team's version 1 pins sales at its old version.
    refusal = _refusal("teams", "crew", 1)
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (409, "sources_changed")
    assert "Team 'crew' runs version 1 of 'sales'" in refusal.detail
    assert "save the team again" in refusal.detail

    # So does a nested team's link.
    db.links[("inner", 1)] = [_member("sales", 1)]
    refusal = _refusal("teams", "crew")
    assert refusal is not None and refusal.error_id == "sources_changed"

    rec = _Recorder(ToolboxUnavailable("down"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    db.links[("inner", 1)] = []  # a member saved without a link: current
    refusal = _refusal("teams", "crew")
    assert refusal is not None and refusal.error_id == "toolbox_unavailable"


def _ibmi(tools: list[str], instructions: str = "Answer from IBM i.") -> dict[str, Any]:
    """A manifest agent with IBM i tools only: no Toolbox source."""
    return {
        "id": "ops",
        "name": "Ops",
        "instructions": instructions,
        "metadata": MANAGED,
        "tools": [{"name": t, "toolkit": "ibmi"} for t in tools],
        "dependencies": {
            "sources": {},
            "ibmi_tools": {t: {"statement": f"SELECT '{t}'"} for t in tools},
            "ibmi_tool_sources": dict.fromkeys(tools, "system"),
        },
    }


def test_a_team_pin_whose_ibmi_tools_changed_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A member with IBM i tools only has no Toolbox marker, so its surface
    decides: other tools block the team's pin; other instructions alone
    leave it stale, and it runs. An agent's own pinned run is unchanged."""
    crew = {"members": [{"type": "agent", "agent_id": "ops"}]}
    db = _stored(
        monkeypatch,
        _Db(
            {
                "crew": {1: crew},
                "ops": {
                    1: _ibmi(["active_jobs"]),
                    2: _ibmi(["active_jobs", "end_job"]),
                    3: _ibmi(["active_jobs", "end_job"], "Answer briefly."),
                },
            },
            {"crew": 1, "ops": 2},
            links={("crew", 1): [_member("ops", 1)]},
            types={"crew": "team"},
        ),
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)

    refusal = _refusal("teams", "crew")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (409, "sources_changed")
    assert refusal.detail.startswith(
        "Team 'crew' runs version 1 of 'ops', which declares other sources or "
        "tools than the agent's current version"
    )
    assert runtime.pin_blocked(
        _ibmi(["active_jobs"]), _ibmi(["active_jobs", "end_job"])
    )
    # An agent run pinned to version 1 is judged on its Toolbox sources only.
    assert _refusal("agents", "ops", 1) is None

    # The team pins version 2; version 3 changed only the instructions.
    db.links[("crew", 1)] = [_member("ops", 2)]
    db.current["ops"] = 3
    assert _refusal("teams", "crew") is None
    assert not runtime.pin_blocked(
        _ibmi(["active_jobs", "end_job"]),
        _ibmi(["active_jobs", "end_job"], "Answer briefly."),
    )
    assert rec.calls == []


def test_a_workflow_step_gets_the_same_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    current = _data(sources={"shop": PG}, tools={"mark": {"source": "shop"}})
    old = _data(sources={"shop": PG}, tools={})
    flow = {"steps": [{"name": "s", "agent_id": "sales"}]}
    db = _stored(
        monkeypatch,
        _Db(
            {"flow": {1: flow}, "sales": {1: old, 2: current}},
            {"flow": 1, "sales": 2},
            links={("flow", 1): [_member("sales", 1, "step_agent")]},
            types={"flow": "workflow"},
        ),
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = _refusal("workflows", "flow")
    assert refusal is not None and refusal.error_id == "sources_changed"
    assert "Workflow 'flow' runs version 1 of 'sales'" in refusal.detail

    db.links[("flow", 1)] = [_member("sales", None, "step_agent")]
    rec = _Recorder(ToolboxUnavailable("down"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = _refusal("workflows", "flow")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (502, "toolbox_unavailable")
    assert rec.calls == ["sales"]


def test_a_component_the_caller_cannot_see_is_left_to_agno(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another user's draft is agno's 404: its child is not started, and no
    Toolbox error or version detail reaches the caller."""
    current = _data(sources={"shop": PG}, tools={"mark": {"source": "shop"}})
    old = _data(sources={"shop": PG}, tools={})
    crew = {"members": [{"type": "agent", "agent_id": "sales"}]}
    _stored(
        monkeypatch,
        _Db(
            {"sales": {1: old, 2: current}, "crew": {1: crew}},
            {"sales": 2, "crew": 1},
            links={("crew", 1): [_member("sales", 1)]},
            owners={"sales": "adam", "crew": "adam"},
            types={"crew": "team"},
        ),
    )
    rec = _Recorder(ToolboxUnavailable("login shop_ro refused at db.internal"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    assert _refusal("agents", "sales", None, "eve") is None
    assert _refusal("agents", "sales", 1, "eve") is None
    assert _refusal("teams", "crew", None, "eve") is None
    assert rec.calls == []
    # Its owner gets the refusals.
    assert _refusal("agents", "sales", 1, "adam").error_id == "sources_changed"
    assert _refusal("agents", "sales", None, "adam").error_id == ("toolbox_unavailable")


def test_a_continued_run_is_checked_on_its_stamped_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno continues a run on the version stamped at its start."""
    from agno.run.agent import RunOutput
    from agno.session.agent import AgentSession

    stamped = RunOutput(run_id="r1", metadata={"agno_component_version": 1})
    plain = RunOutput(run_id="r2")
    session = AgentSession(session_id="s1", user_id="adam", runs=[stamped, plain])
    _stored(monkeypatch, _Db({}, {}, sessions={"s1": ("adam", session)}))
    assert runtime.stamped_version("agents", "r1", "s1", None) == 1
    assert runtime.stamped_version("agents", "r1", "s1", "adam") == 1
    assert runtime.stamped_version("agents", "r2", "s1", None) is None
    assert runtime.stamped_version("agents", "nope", "s1", None) is None
    assert runtime.stamped_version("agents", "r1", "s1", "eve") is None
    assert runtime.stamped_version("agents", "r1", None, None) is None


def test_the_guard_checks_new_and_continued_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``RunGuardMiddleware`` asks :func:`run_refusal` before agno loads a
    run, a continued run (agent, team or workflow) included, with the version
    the run loads, and answers its refusal."""
    from fastapi.testclient import TestClient
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    import runtime.guard as guard_mod

    asked: list[tuple[str, str, int | None, str | None]] = []

    def refusal(
        kind: str,
        component_id: str,
        version: int | None,
        user_id: str | None,
        overrides: Any = None,
    ) -> Any:
        asked.append((kind, component_id, version, user_id))
        return ApiError(502, "toolbox_unavailable", "down"), {}

    stamps = {"r1": 4, "r2": None}
    monkeypatch.setattr(runtime, "run_refusal", refusal)
    monkeypatch.setattr(
        runtime,
        "stamped_version",
        lambda kind, run_id, session_id, user_id: stamps[run_id],
    )
    monkeypatch.setattr(guard_mod, "_builtin_refusal", lambda *a: None)
    monkeypatch.setattr(guard_mod, "_override_continue", lambda *a: (None, None))
    monkeypatch.setattr(guard_mod, "get_scoped_user_id", lambda request: "adam")
    seen: list[bytes] = []

    async def ran(request: Any) -> Any:
        seen.append(await request.body())
        return PlainTextResponse("ran")

    app = Starlette(routes=[Route("/{path:path}", ran, methods=["POST"])])
    client = TestClient(guard_mod.RunGuardMiddleware(app))
    for path, data in [
        ("/agents/sales/runs", {"message": "hi", "version": " 2"}),
        ("/agents/sales/runs", {"message": "hi", "version": "\u00b2"}),
        ("/agents/sales/runs/r1/continue", {"tools": "[]", "session_id": "s1"}),
        ("/teams/crew/runs", {"message": "hi", "version": "1.0"}),
        ("/teams/crew/runs/r2/continue", {"session_id": "s1"}),
        ("/workflows/flow/runs", {"message": "hi"}),
        ("/workflows/flow/runs/r1/continue", {"session_id": "s1"}),
    ]:
        answer = client.post(path, data=data)
        assert answer.status_code == 502
        assert answer.json()["error_id"] == "toolbox_unavailable"
    assert asked == [
        ("agents", "sales", 2, "adam"),
        ("agents", "sales", None, "adam"),
        ("agents", "sales", 4, "adam"),
        ("teams", "crew", 1, "adam"),
        ("teams", "crew", None, "adam"),
        ("workflows", "flow", None, "adam"),
        ("workflows", "flow", 4, "adam"),
    ]

    # What passes reaches agno with its body intact.
    monkeypatch.setattr(runtime, "run_refusal", lambda *a: (None, {}))
    assert client.post("/teams/crew/runs", data={"message": "hi"}).text == "ran"
    assert (
        client.post("/workflows/flow/runs/r2/continue", data={"session_id": "s1"}).text
        == "ran"
    )
    assert seen == [b"message=hi", b"session_id=s1"]


def test_a_loopback_mcp_client_ignores_proxies(monkeypatch: pytest.MonkeyPatch) -> None:
    """agno builds every MCPTools client in ``_build_fastmcp_client``; for the
    child's loopback URL the client takes no proxy from the environment, for
    any other URL agno's own client (which does) is kept."""
    import agno.tools.mcp.mcp as mcp_module
    import httpx2

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)

    def transport_for(url: str) -> Any:
        built = mcp_module._build_fastmcp_client(
            "streamable-http", {"url": url}, None, 60, "legacy"
        )
        client = built.transport.httpx_client_factory(headers=None, auth=None)
        return type(client._transport_for_url(httpx2.URL(url))._pool).__name__

    assert transport_for("http://127.0.0.1:41234/mcp") == "AsyncConnectionPool"
    assert transport_for("http://mcp.example.com/mcp") == "AsyncHTTPProxy"


@pytest.mark.skipif(not service.available(), reason="toolbox is not installed")
async def test_a_run_gets_the_tools_and_their_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real child: agno's MCPTools lists the manifest's tools with the
    manifest's confirmation."""
    db = tmp_path / "shop.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE t (a)")
    sources = {"shop": {"type": "sqlite", "database": "${DB}"}}
    tools_doc = {
        "count": {
            "type": "sqlite-sql",
            "source": "shop",
            "description": "Rows.",
            "statement": "SELECT count(*) AS n FROM t",
            "confirm": True,
        }
    }
    config = service.render(sources, tools_doc, ["shop"])
    sup = Supervisor(
        tmp_path / "data",
        idle_seconds=900,
        max_processes=24,
        loader=lambda *_: Rendered(config, {"DB": str(db)}),
    )
    monkeypatch.setattr(runtime, "get_supervisor", lambda: sup)
    monkeypatch.setattr(runtime, "owner_refusal", lambda *a: None)
    monkeypatch.setattr(runtime, "pin_refusal", lambda *a: None)
    try:
        agent = Agent(id="inv", name="Inv", tools=[])
        attach(agent, _data(sources=sources, tools=tools_doc, prebuilt=["shop"]))
        tools = toolbox_tools(agent)
        assert tools is not None
        lease = sup.lease(ProcessKey("agent", "inv", 1, (("shop", "c1", 1),)))
        tools.hold(lease, "r1")
        assert await tools.connect() is True
        functions = tools.functions
        assert set(functions) == {"count", "execute_sql", "list_tables"}
        assert functions["count"].requires_confirmation is True
        assert not functions["execute_sql"].requires_confirmation
        # Each call runs on the lease's process, through its pooled client,
        # and counts in flight only while it runs.
        proc = lease.process
        for _ in range(2):
            result = await functions["execute_sql"].entrypoint(sql="SELECT 7 AS a")  # type: ignore[misc]
            assert '"a":7' in str(result.content)
        assert proc.client is not None and proc.in_flight == 0
        await tools.close()
        assert tools.lease is None and proc.leases == 0
        # A call after the run ended starts nothing.
        result = await functions["execute_sql"].entrypoint(sql="SELECT 1")  # type: ignore[misc]
        assert "holds no Toolbox process" in str(result.content)
    finally:
        sup.stop_all()


V3 = {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}}
V2 = {"ixora": {"managed_by": "manifest", "manifest": "ixora/v2"}}


def _v3(**dependencies: Any) -> dict[str, Any]:
    return {"id": "sales", "metadata": V3, "dependencies": dependencies}


def test_a_v3_version_without_sources_needs_an_apply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A v3 version stored before sources were recorded is refused at run,
    continue (its stamped version) and schedule; v3 ones with ``sources: {}``
    run, and a v2 version is refused for conversion at all three."""
    stale = _v3(ibmi_toolsets=[])
    _stored(
        monkeypatch,
        _Db(
            {
                "sales": {1: stale, 2: _v3(sources={})},
                "old": {1: stale},
                "legacy": {1: {"metadata": V2, "dependencies": {}}},
            },
            {"sales": 2, "old": 1, "legacy": 1},
        ),
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = _refusal("agents", "old")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (409, "agent_needs_apply")
    assert refusal.detail == (
        "Agent old was applied before its sources were stored with the "
        "version. Apply its manifest again."
    )
    # A continued run checks the version it is stamped with.
    pinned = _refusal("agents", "sales", 1)
    assert pinned is not None and pinned.error_id == "agent_needs_apply"
    assert _refusal("agents", "sales") is None
    scheduled = runtime.schedule_refusal("agents", "old", None)
    assert scheduled is not None and scheduled.error_id == "agent_needs_apply"
    assert runtime.schedule_refusal("agents", "sales", None) is None
    for refusal in (
        _refusal("agents", "legacy"),
        _refusal("agents", "legacy", 1),
        runtime.schedule_refusal("agents", "legacy", None),
    ):
        assert refusal is not None
        assert (refusal.status_code, refusal.error_id) == (
            409,
            "agent_needs_conversion",
        )
        assert refusal.detail.startswith(
            "Agent legacy was applied as an ixora/v2 manifest, which no longer runs."
        )


def test_a_v3_version_whose_ibmi_tools_name_no_source_needs_an_apply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A version with an ibmi source, compiled before its IBM i tools named
    the source each runs on (no ``ibmi_tool_sources``), is refused at run,
    continue and schedule; the same version with the map runs."""
    system = {"system": {"type": "ibmi", "connection": str(uuid4())}}
    _stored(
        monkeypatch,
        _Db(
            {
                "orders": {1: _v3(sources=system)},
            },
            {"orders": 1},
        ),
    )
    monkeypatch.setattr(runtime, "get_supervisor", lambda: _Recorder())
    for refusal in (
        _refusal("agents", "orders"),
        _refusal("agents", "orders", 1),
        runtime.schedule_refusal("agents", "orders", None),
    ):
        assert refusal is not None
        assert (refusal.status_code, refusal.error_id) == (409, "agent_needs_apply")
    assert not runtime.needs_apply(_v3(sources=system, ibmi_tool_sources={}))


def test_a_schedule_of_an_agent_that_needs_an_apply_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard asks :func:`schedule_refusal` for a schedule's target."""
    import runtime.guard as guard_mod

    monkeypatch.setattr(guard_mod, "get_scoped_user_id", lambda request: "adam")
    monkeypatch.setattr(
        runtime,
        "schedule_refusal",
        lambda kind, component_id, user_id: ApiError(409, "agent_needs_apply", "x"),
    )
    monkeypatch.setattr(guard_mod, "builtin_refusal", lambda *a: None)
    body = b'{"endpoint": "/agents/sales/runs", "method": "POST"}'
    refusal = guard_mod._schedule_refusal(body, None, SimpleNamespace(app=None))
    assert refusal is not None and refusal.error_id == "agent_needs_apply"


def test_a_pinned_version_must_run_on_the_current_connections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The child serves the current mapping: a run pinned to a version whose
    ``dependencies.sources`` differ (another connection or access) is 409."""
    marker = {"sources": {"shop": {"type": "postgres", "connection": "c1"}}}
    entry = {"type": "postgres", "connection": "c1", "inline": False}
    current = _v3(toolbox=marker, sources={"shop": {**entry, "access": "read_only"}})
    wider = _v3(toolbox=marker, sources={"shop": {**entry, "access": "read_write"}})
    _stored(monkeypatch, _Db({"sales": {1: wider, 2: current}}, {"sales": 2}))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: _Recorder())
    refusal = _refusal("agents", "sales", 1)
    assert refusal is not None and refusal.error_id == "sources_changed"


@pytest.mark.parametrize("linked", [True, False])
@pytest.mark.parametrize("kind", ["teams", "workflows"])
def test_a_stored_component_that_nests_a_built_in_ibmi_team_is_refused(
    monkeypatch: pytest.MonkeyPatch, kind: str, linked: bool
) -> None:
    """agno loads a member or step with no stored row from the code
    registry, so a stored team or workflow could run the built-in IBM i
    team on ibmi-agent's connection, past a role without its run scope and
    past the conversion refusal. The guard and a schedule refuse it."""
    import runtime.agents as agents_mod
    from runtime.guard import builtin_refusal

    monkeypatch.setattr(
        agents_mod, "code_carries_ibmi", lambda component_id: component_id == "core"
    )
    monkeypatch.setattr(
        "runtime.guard.code_carries_ibmi", lambda component_id: component_id == "core"
    )
    key = "members" if kind == "teams" else "steps"
    crew = {key: [{"type": "team", "team_id": "core"}]}
    db = _stored(
        monkeypatch,
        _Db(
            {"crew": {1: crew}},
            {"crew": 1},
            links={("crew", 1): [_member("core", None)] if linked else []},
            types={"crew": kind[:-1]},
        ),
    )
    import runtime.guard

    monkeypatch.setattr(runtime.guard, "get_postgres_db", lambda: db)
    monkeypatch.setattr(runtime.guard, "stored_agent", agents_mod.stored_agent)
    refusal = builtin_refusal(kind, "crew", None)
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (409, "agent_needs_conversion")
    assert "runs the built-in core" in refusal.detail
    # A built-in without IBM i tools is not refused.
    monkeypatch.setattr("runtime.guard.code_carries_ibmi", lambda component_id: False)
    monkeypatch.setattr(agents_mod, "code_carries_ibmi", lambda component_id: False)
    assert builtin_refusal(kind, "crew", None) is None


@pytest.mark.parametrize(
    ("metadata", "fix"),
    [
        (
            {"ixora": {"managed_by": "manifest", "kind": "Team"}},
            "Apply the team's manifest again (ixora teams apply <manifest>)",
        ),
        ({}, "save the team again"),
    ],
    ids=["team-manifest", "stored-team"],
)
def test_a_blocked_member_names_how_its_team_pins_it_again(
    monkeypatch: pytest.MonkeyPatch, metadata: dict[str, Any], fix: str
) -> None:
    import db.session

    store = SimpleNamespace(
        get_component=lambda component_id: {
            "component_type": "team",
            "metadata": metadata,
        }
    )
    monkeypatch.setattr(db.session, "get_postgres_db", lambda: store)

    refusal = runtime._changed("teams", "shop-team", "postgres-sales", 2)

    assert (refusal.status_code, refusal.error_id) == (409, "sources_changed")
    assert "Team 'shop-team' runs version 2 of 'postgres-sales'" in refusal.detail
    assert fix in refusal.detail
