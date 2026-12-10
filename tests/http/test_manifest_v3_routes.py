"""The routes of an ixora/v3 agent's sources: ``GET /agents/{id}/sources``,
``POST /agents/{id}/sources:check``, ``POST /agents/{id}/tools/{tool}:call``,
and ``sources`` in the runtime view. The agents, bindings and callers are the
runtime router tests' fakes; the sources service and Toolbox are faked."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import toolbox.service as toolbox_service
from fastapi.testclient import TestClient

import runtime.router as router_mod
from app.manifest import Bundle, compile_bundle
from runtime.agents import StoredAgent
from runtime.bindings import Slot
from sources.service import SourceCheck
from tests.fixtures.manifests import stub_platform
from tests.http.conftest import Callers
from tests.http.test_runtime_router import (  # noqa: F401 (fixtures)
    ADMIN,
    EVE,
    _call_as,
    agents,
    bindings,
    client,
    drafts,
    received,
    runners,
    served,
    stored_schedules,
    wiring,
)

PG = {
    "type": "postgres",
    "host": "db.example.com",
    "port": 5432,
    "database": "shop",
    "user": "reader",
    "password": "${SHOP_PASSWORD}",
}
TOP = {
    "type": "postgres-sql",
    "source": "shop",
    "description": "Top customers",
    "statement": "SELECT 1",
}


@pytest.fixture(autouse=True)
def _scopes(monkeypatch) -> None:
    """The scopes the two POST routes are meant to take (auth/scopes.py is
    another change's file): changing what an agent's sources do is writing it."""
    from auth import scopes

    for route in ("POST /agents/*/sources:check", "POST /agents/*/tools/*:call"):
        monkeypatch.setitem(scopes.IXORA_SCOPE_MAPPINGS, route, ["components:write"])


@pytest.fixture
def sales(monkeypatch, agents, bindings) -> StoredAgent:  # noqa: F811
    stub_platform(monkeypatch)
    compiled = compile_bundle(
        Bundle.model_validate(
            {
                "manifest": {
                    "apiVersion": "ixora/v3",
                    "kind": "Agent",
                    "id": "sales",
                    "name": "Sales",
                    "sources": {
                        "shop": PG,
                        "prod": {
                            "type": "ibmi",
                            "host": "ibmi.example.com",
                            "user": "agentsvc",
                            "password": "${PROD_PASSWORD}",
                        },
                    },
                    "tools": {"top_customers": TOP},
                }
            }
        )
    )
    agent = StoredAgent(
        id="sales",
        name="Sales",
        version=1,
        config=compiled.config,
        ixora=compiled.config["metadata"]["ixora"],
        owner="adam",
    )
    agents["sales"] = agent
    bindings.slots_by_agent["sales"] = [
        Slot(name="prod", description=None, requires={})
    ]
    return agent


class _Supervisor:
    def state(self, agent_id: str) -> str:
        return "error"

    def error(self, agent_id: str) -> str:
        return "toolbox exited: password authentication failed"


@pytest.fixture
def toolbox(monkeypatch) -> SimpleNamespace:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    outcome: dict[str, Any] = {"rows": [{"name": "Acme"}]}

    def call(agent_id: str, tool: str, params: dict[str, Any]) -> list[dict]:
        calls.append((agent_id, tool, params))
        if "raise" in outcome:
            raise outcome["raise"]
        return outcome["rows"]

    monkeypatch.setattr(toolbox_service, "call", call)
    monkeypatch.setattr(toolbox_service, "get_supervisor", lambda: _Supervisor())
    managed = {
        "prod": SimpleNamespace(name="sales.prod", host="ibmi.example.com", port=8076)
    }
    connections = SimpleNamespace(agent_owned_of=lambda ids: {a: managed for a in ids})
    import sources.service as sources_mod

    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
    return SimpleNamespace(calls=calls, outcome=outcome)


def test_sources_lists_each_source(client: TestClient, sales, toolbox) -> None:  # noqa: F811
    resp = client.get("/agents/sales/sources")
    assert resp.status_code == 200, resp.text
    views = {v["name"]: v for v in resp.json()}
    shop = views["shop"]
    assert {k: shop[k] for k in shop if k not in ("config", "tools")} == {
        "name": "shop",
        "type": "postgres",
        "engine": "toolbox",
        "access": "read_only",
        "connection": None,
        "secrets": ["SHOP_PASSWORD"],
        "state": "error",
        "error": "toolbox exited: password authentication failed",
        "endpoint": None,
    }
    assert shop["config"]["password"] == "${SHOP_PASSWORD}"
    assert [t["name"] for t in shop["tools"]] == ["top_customers"]
    assert views["prod"]["connection"] == "sales.prod"
    assert views["prod"]["state"] == "bound"
    assert "validate_and_run_sql" in [t["name"] for t in views["prod"]["tools"]]
    # The owner sees where the managed connection points, as stored.
    assert views["prod"]["endpoint"] == {"host": "ibmi.example.com", "port": 8076}
    # A v2 manifest agent has none.
    assert client.get("/agents/order-holds/sources").json() == []


def test_only_the_owner_or_an_admin_sees_an_endpoint(
    client: TestClient,  # noqa: F811
    callers: Callers,
    sales,
    toolbox,
) -> None:
    """A ``${NAME}`` host's value is the owner's: another caller who may read
    the agent sees its sources without the endpoint."""
    _call_as(client, callers, EVE)
    views = {v["name"]: v for v in client.get("/agents/sales/sources").json()}
    assert views["prod"]["connection"] == "sales.prod"
    assert views["prod"]["endpoint"] is None
    _call_as(client, callers, ADMIN)
    views = {v["name"]: v for v in client.get("/agents/sales/sources").json()}
    assert views["prod"]["endpoint"] == {"host": "ibmi.example.com", "port": 8076}
    # The runtime view never carries it.
    runtime = client.get("/agents/sales/runtime").json()["sources"]
    assert all(s["endpoint"] is None for s in runtime)


def test_the_runtime_view_shows_the_sources(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
) -> None:
    view = client.get("/agents/sales/runtime").json()
    assert [s["name"] for s in view["sources"]] == ["prod", "shop"]
    assert client.get("/agents/order-holds/runtime").json()["sources"] == []


CHECKED = {
    "name": "shop",
    "type": "postgres",
    "engine": "toolbox",
    "access": "read_only",
    "connection": None,
    "config": {"type": "postgres", "password": "${SHOP_PASSWORD}"},
    "secrets": ["SHOP_PASSWORD"],
    "state": "stopped",
    "tools": [{"name": "top_customers", "description": "Top customers."}],
    "error": None,
    "endpoint": None,
    "ok": False,
    "detail": "refused",
}


def test_check_is_for_the_owner_or_an_admin(
    client: TestClient,  # noqa: F811
    callers: Callers,
    sales,
    monkeypatch,
) -> None:
    import sources.service as sources_mod

    checked: list[str] = []
    service = SimpleNamespace(
        check=lambda principal, agent_id, config: (
            checked.append(principal.name) or [SourceCheck(**CHECKED)]
        )
    )
    monkeypatch.setattr(router_mod, "get_sources_service", lambda: service)
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    resp = client.post("/agents/sales/sources:check")
    assert resp.status_code == 200, resp.text
    assert resp.json() == [CHECKED]
    _call_as(client, callers, EVE)
    assert client.post("/agents/sales/sources:check").status_code == 403
    _call_as(client, callers, ADMIN)
    assert client.post("/agents/sales/sources:check").status_code == 200
    assert checked == ["adam", "admin"]


def test_call_runs_a_toolbox_tool(client: TestClient, sales, toolbox) -> None:  # noqa: F811
    resp = client.post(
        "/agents/sales/tools/top_customers:call", json={"params": {"limit": 3}}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "tool": "top_customers",
        "source": "shop",
        "rows": [{"name": "Acme"}],
    }
    assert toolbox.calls == [("sales", "top_customers", {"limit": 3})]


@pytest.mark.parametrize(
    ("error", "status", "error_id"),
    [
        (toolbox_service.ToolError("bad param"), 422, "tool_error"),
        (
            toolbox_service.ToolboxNotInstalled("no binary"),
            501,
            "toolbox_not_installed",
        ),
        (
            toolbox_service.ToolboxUnavailable("cannot start"),
            502,
            "toolbox_unavailable",
        ),
    ],
)
def test_call_refusals(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
    error: Exception,
    status: int,
    error_id: str,
) -> None:
    toolbox.outcome["raise"] = error
    resp = client.post("/agents/sales/tools/top_customers:call", json={})
    assert (resp.status_code, resp.json()["error_id"]) == (status, error_id)


def test_call_refuses_ibmi_and_unknown_tools(
    client: TestClient,  # noqa: F811
    callers: Callers,
    sales,
    toolbox,
) -> None:
    for tool in ("validate_and_run_sql", "nope"):
        resp = client.post(f"/agents/sales/tools/{tool}:call", json={})
        assert (resp.status_code, resp.json()["error_id"]) == (404, "tool_not_found")
    _call_as(client, callers, EVE)
    resp = client.post("/agents/sales/tools/top_customers:call", json={})
    assert resp.status_code == 403
    assert toolbox.calls == []
