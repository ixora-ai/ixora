"""toolbox.runtime and the load hook: attach, confirmation, describing, run guard."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from agno.agent import Agent
from agno.os.routers.agents.schema import AgentResponse

import app._describe_no_connect  # noqa: F401  — installs the describe guard
from app._agent_load import _attach_toolbox, _require_toolbox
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


async def test_run_guard_refuses_when_the_child_cannot_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = Agent(
        id="sales", name="Sales", tools=[ToolboxMCPTools("sales", confirm=[])]
    )

    rec = _Recorder(ToolboxUnavailable("unable to connect: refused"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    with pytest.raises(ApiError) as caught:
        await _require_toolbox(agent)
    assert caught.value.status_code == 502
    assert caught.value.error_id == "toolbox_unavailable"
    assert caught.value.detail == "unable to connect: refused"

    rec = _Recorder(ToolboxNotInstalled("no binary"))
    monkeypatch.setattr(runtime, "get_supervisor", lambda: rec)
    with pytest.raises(ApiError) as caught:
        await _require_toolbox(agent)
    assert (caught.value.status_code, caught.value.error_id) == (
        501,
        "toolbox_not_installed",
    )

    # An agent without Toolbox tools is never checked.
    await _require_toolbox(Agent(id="plain", name="Plain", tools=[]))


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
