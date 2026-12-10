"""toolbox.runtime and the load hook: attach, confirmation, describing, run guard."""

from __future__ import annotations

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
from toolbox.supervisor import Supervisor, ToolboxNotInstalled, ToolboxUnavailable

PG = {"type": "postgres", "host": "h", "port": 5432, "password": "${P}"}
MANAGED = {"ixora": {"managed_by": "manifest"}}


def _data(**toolbox: Any) -> dict[str, Any]:
    return {
        "id": "sales",
        "name": "Sales",
        "metadata": MANAGED,
        "dependencies": {"toolbox": toolbox},
    }


class _Recorder:
    """A supervisor stand-in that records ``ensure`` calls."""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.error = error

    def ensure(self, agent_id: str) -> int:
        self.calls.append(agent_id)
        if self.error is not None:
            raise self.error
        return 1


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


async def test_connect_points_at_the_child(recorder: _Recorder, monkeypatch) -> None:
    seen: list[str | None] = []

    async def fake_connect(self: Any, force: bool = False) -> bool:
        seen.append(self.url)
        return True

    monkeypatch.setattr(runtime.MCPTools, "connect", fake_connect)
    tools = ToolboxMCPTools("sales", confirm=[])
    assert await tools.connect() is True
    assert recorder.calls == ["sales"]
    assert seen == ["http://127.0.0.1:1/mcp"]


class _Db:
    """agno's ``get_config`` over a dict of ``(component, version) -> config``;
    version None is the current one."""

    def __init__(self, configs: dict[tuple[str, int | None], dict[str, Any]]) -> None:
        self.configs = configs

    def get_config(self, component_id: str, version: int | None = None) -> Any:
        config = self.configs.get((component_id, version))
        return None if config is None else {"config": config, "version": version}


def _stored(monkeypatch: pytest.MonkeyPatch, configs: dict[Any, Any]) -> None:
    import db.session
    import runtime.agents

    monkeypatch.setattr(db.session, "get_postgres_db", lambda: _Db(configs))
    monkeypatch.setattr(
        runtime.agents,
        "stored_agent",
        lambda agent_id: (
            SimpleNamespace(version=3, config=configs[(agent_id, None)])
            if (agent_id, None) in configs
            else None
        ),
    )


def test_run_refusal_when_the_child_cannot_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stored(
        monkeypatch,
        {
            ("sales", None): _data(sources={"shop": PG}),
            ("plain", None): {"metadata": MANAGED},
        },
    )
    rec = _Recorder(ToolboxUnavailable("unable to connect: refused"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = runtime.run_refusal("agents", "sales")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id, refusal.detail) == (
        502,
        "toolbox_unavailable",
        "unable to connect: refused",
    )

    rec = _Recorder(ToolboxNotInstalled("no binary"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = runtime.run_refusal("agents", "sales")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (501, "toolbox_not_installed")

    # An agent without Toolbox sources, or an unknown one, is never started.
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    assert runtime.run_refusal("agents", "plain") is None
    assert runtime.run_refusal("agents", "nobody") is None
    assert runtime.run_refusal("workflows", "sales") is None
    assert rec.calls == []


def test_a_pinned_version_must_serve_the_current_toolbox_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The agent's one child serves the current version: a run pinned to a
    version with other Toolbox tools (and so another confirm list) is 409."""
    current = _data(sources={"shop": PG}, tools={"mark": {"source": "shop"}})
    old = _data(sources={"shop": PG}, tools={})
    _stored(
        monkeypatch,
        {("sales", None): current, ("sales", 1): old, ("sales", 2): current},
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)

    refusal = runtime.run_refusal("agents", "sales", "1")
    assert refusal is not None
    assert (refusal.status_code, refusal.error_id) == (409, "sources_changed")
    assert rec.calls == []
    # The same Toolbox definition, or the current version itself, runs.
    assert runtime.run_refusal("agents", "sales", "2") is None
    assert runtime.run_refusal("agents", "sales", "3") is None
    assert rec.calls == ["sales", "sales"]


def test_a_team_run_starts_each_toolbox_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _stored(
        monkeypatch,
        {
            ("crew", None): {
                "members": [
                    {"type": "agent", "agent_id": "sales"},
                    {"type": "team", "team_id": "inner"},
                ]
            },
            ("inner", None): {
                "members": [
                    {"type": "agent", "agent_id": "stock"},
                    {"type": "team", "team_id": "crew"},  # a cycle ends
                ]
            },
            ("sales", None): _data(sources={"shop": PG}),
            ("stock", None): _data(sources={"inv": PG}),
        },
    )
    rec = _Recorder()
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    assert runtime.run_refusal("teams", "crew") is None
    assert rec.calls == ["sales", "stock"]

    rec = _Recorder(ToolboxUnavailable("down"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    refusal = runtime.run_refusal("teams", "crew")
    assert refusal is not None and refusal.error_id == "toolbox_unavailable"


def test_the_guard_checks_new_and_continued_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``RunGuardMiddleware`` asks :func:`run_refusal` before agno loads a
    run, a continued run (agent or team) included, and answers its refusal."""
    from fastapi.testclient import TestClient
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route

    import runtime.guard as guard_mod

    asked: list[tuple[str, str, str | None]] = []

    def refusal(kind: str, component_id: str, version: str | None) -> Any:
        asked.append((kind, component_id, version))
        return ApiError(502, "toolbox_unavailable", "down")

    monkeypatch.setattr(runtime, "run_refusal", refusal)
    monkeypatch.setattr(guard_mod, "_run_refusal", lambda *a: None)
    app = Starlette(
        routes=[
            Route("/{path:path}", lambda r: PlainTextResponse("ran"), methods=["POST"])
        ]
    )
    client = TestClient(guard_mod.RunGuardMiddleware(app))
    for path, data in [
        ("/agents/sales/runs", {"message": "hi", "version": "2"}),
        ("/agents/sales/runs/r1/continue", {"tools": "[]"}),
        ("/teams/crew/runs", {"message": "hi"}),
        ("/teams/crew/runs/r1/continue", {}),
    ]:
        answer = client.post(path, data=data)
        assert answer.status_code == 502
        assert answer.json()["error_id"] == "toolbox_unavailable"
    assert asked == [
        ("agents", "sales", "2"),
        ("agents", "sales", None),
        ("teams", "crew", None),
        ("teams", "crew", None),
    ]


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
    sup = Supervisor(tmp_path / "data", loader=lambda _: (config, {"DB": str(db)}))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: sup)
    try:
        agent = Agent(id="inv", name="Inv", tools=[])
        attach(agent, _data(sources=sources, tools=tools_doc, prebuilt=["shop"]))
        tools = toolbox_tools(agent)
        assert tools is not None
        assert await tools.connect() is True
        functions = tools.functions
        assert set(functions) == {"count", "execute_sql", "list_tables"}
        assert functions["count"].requires_confirmation is True
        assert not functions["execute_sql"].requires_confirmation
        await tools.close()
    finally:
        sup.stop_all()
