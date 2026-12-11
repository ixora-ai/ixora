"""The routes of an ixora/v3 agent's sources: ``GET /agents/{id}/sources``,
``POST /agents/{id}/sources:check``, ``POST /agents/{id}/tools/{tool}:call``,
and ``sources`` in the runtime view. The agents, connections and callers are
the runtime router tests' fakes; the sources service and Toolbox are faked."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import toolbox.service as toolbox_service
from fastapi.testclient import TestClient

import runtime.router as router_mod
from app.manifest import Bundle, compile_bundle
from runtime.agents import StoredAgent
from sources.service import SourceCheck, SourceRow, SourcesService
from tests.fixtures.manifests import stub_platform
from tests.http.conftest import Callers
from tests.http.test_runtime_router import (  # noqa: F401 (fixtures)
    ADAM,
    ADMIN,
    EVE,
    _call_as,
    agents,
    client,
    conns,
    drafts,
    received,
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
def sales(monkeypatch, agents, conns) -> StoredAgent:  # noqa: F811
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
                    "prebuilt": [
                        {"source": "prod", "toolsets": ["sql", "cl", "security_all"]}
                    ],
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
    return agent


class _Supervisor:
    def state(self, match: Any) -> tuple[str, int, str]:
        return "error", 0, "toolbox exited: password authentication failed"


@pytest.fixture
def toolbox(monkeypatch) -> SimpleNamespace:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    outcome: dict[str, Any] = {"rows": [{"name": "Acme"}]}

    def call(key: Any, tool: str, params: dict[str, Any], **_: Any) -> list[dict]:
        calls.append((key.agent_id, tool, params))
        if "raise" in outcome:
            raise outcome["raise"]
        return outcome["rows"]

    monkeypatch.setattr(toolbox_service, "call", call)
    monkeypatch.setattr(toolbox_service, "get_supervisor", lambda: _Supervisor())
    import toolbox.runtime as toolbox_runtime

    monkeypatch.setattr(
        toolbox_runtime, "owner_refusal", lambda *a: outcome.get("owner_refusal")
    )

    def conn(
        name: str, type_: str, document: dict[str, Any], secrets: list[str]
    ) -> Any:
        found = SimpleNamespace(
            id=uuid4(), name=name, type=type_, scope="personal", owner="adam",
            owner_id=ADAM.id, agent_id="sales", access="read_only",
        )  # fmt: skip
        found.document = lambda: document
        found.secret_names = lambda: secrets
        return found

    shop = conn(
        "sales.shop",
        "postgres",
        {**PG, "access": "read_only", "queryParams": {"password": "literal"}},
        ["SHOP_PASSWORD"],
    )
    prod = conn("sales.prod", "ibmi", {"type": "ibmi"}, ["PASSWORD"])
    known = {c.id: c for c in (shop, prod)}
    rows = {
        "shop": SourceRow("sales", "shop", "postgres", {}, {}, shop.id),
        "prod": SourceRow("sales", "prod", "ibmi", {}, {}, prod.id),
    }
    connections = SimpleNamespace(
        by_ids=lambda ids: {i: known[i] for i in ids if i in known}
    )
    import sources.service as sources_mod

    service = SourcesService(engine=MagicMock(), vault=MagicMock())
    monkeypatch.setattr(
        service, "rows_of", lambda ids: {a: rows for a in ids if a == "sales"}
    )
    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(router_mod, "get_sources_service", lambda: service)
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: service)
    monkeypatch.setattr(
        service,
        "agent_key",
        lambda agent_id, version, config, overrides=None: toolbox_service.ProcessKey(
            "agent", agent_id, version, (("shop", str(shop.id), 1),)
        ),
    )
    return SimpleNamespace(calls=calls, outcome=outcome)


def test_sources_lists_each_source(client: TestClient, sales, toolbox) -> None:  # noqa: F811
    resp = client.get("/agents/sales/sources")
    assert resp.status_code == 200, resp.text
    views = {v["name"]: v for v in resp.json()}
    shop = views["shop"]
    assert {k: shop[k] for k in shop if k not in ("document", "tools")} == {
        "name": "shop",
        "type": "postgres",
        "engine": "toolbox",
        "access": "read_only",
        "connection": {
            "id": shop["connection"]["id"],
            "name": "sales.shop",
            "scope": "personal",
            "owner": "adam",
            "agent_owned": True,
        },
        "secrets": ["SHOP_PASSWORD"],
        "state": "error",
        "processes": 0,
        "error": "toolbox exited: password authentication failed",
    }
    # Its owner reads the document as stored, literal credentials included.
    assert shop["document"]["password"] == "${SHOP_PASSWORD}"
    assert shop["document"]["queryParams"]["password"] == "literal"
    assert [t["name"] for t in shop["tools"]] == ["top_customers"]
    assert views["prod"]["connection"]["name"] == "sales.prod"
    assert views["prod"]["state"] == "ready"
    assert "validate_and_run_sql" in [t["name"] for t in views["prod"]["tools"]]
    # An agent with no source rows lists none.
    assert client.get("/agents/order-holds/sources").json() == []


def test_only_who_may_read_a_connection_sees_its_document(
    client: TestClient,  # noqa: F811
    callers: Callers,
    sales,
    toolbox,
) -> None:
    """Another member who may read the agent sees its sources without the
    document and secret names of adam's connections; an admin sees them,
    with a literal credential masked."""
    _call_as(client, callers, EVE)
    views = {v["name"]: v for v in client.get("/agents/sales/sources").json()}
    assert views["prod"]["connection"]["name"] == "sales.prod"
    assert all(v["document"] is None and v["secrets"] is None for v in views.values())
    _call_as(client, callers, ADMIN)
    views = {v["name"]: v for v in client.get("/agents/sales/sources").json()}
    assert views["shop"]["document"]["queryParams"]["password"] == "***"
    assert views["shop"]["secrets"] == ["SHOP_PASSWORD"]


def test_the_runtime_view_shows_the_sources(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
    monkeypatch,
) -> None:
    # A manifest agent attaches the shared notes store by default, so the
    # view reads the stores; this test has no database.
    monkeypatch.setattr("runtime.router.list_file_stores", lambda: [])
    view = client.get("/agents/sales/runtime").json()
    assert [s["name"] for s in view["sources"]] == ["prod", "shop"]
    assert client.get("/agents/order-holds/runtime").json()["sources"] == []


CHECKED = {
    "name": "shop",
    "type": "postgres",
    "engine": "toolbox",
    "access": "read_only",
    "connection": None,
    "document": {"type": "postgres", "password": "${SHOP_PASSWORD}"},
    "secrets": ["SHOP_PASSWORD"],
    "state": "stopped",
    "processes": 0,
    "tools": [{"name": "top_customers", "description": "Top customers."}],
    "error": None,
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


def test_call_on_a_disabled_owners_connection_starts_nothing(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
) -> None:
    text = "Source shop of agent sales runs on adam/shop, whose owner adam is disabled"
    toolbox.outcome["owner_refusal"] = text
    resp = client.post("/agents/sales/tools/top_customers:call", json={})
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "connection_owner_disabled",
    )
    assert resp.json()["detail"] == text
    assert toolbox.calls == []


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
        (
            toolbox_service.ToolboxBusy("every call slot is busy"),
            503,
            "toolbox_at_capacity",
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


@pytest.mark.parametrize(
    ("tool", "status", "error_id"),
    [
        # They pause in a run; a direct call has no pause.
        ("validate_and_run_sql", 409, "tool_needs_approval"),
        ("run_cl", 409, "tool_needs_approval"),
        # A security_all tool that changes data.
        ("repopulate_special_authority_detail", 409, "tool_needs_approval"),
        # A carrier is not a tool of the agent.
        ("run_write_tool", 404, "tool_not_found"),
        ("run_tool", 404, "tool_not_found"),
        ("nope", 404, "tool_not_found"),
    ],
)
def test_call_refuses_pausing_carrier_and_unknown_tools(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
    monkeypatch,
    tool: str,
    status: int,
    error_id: str,
) -> None:
    """Each is refused before any IBM i connection is looked up or opened."""
    import runtime.guard as guard_mod

    def opened(*_: Any) -> Any:
        raise AssertionError("no connection is looked up")

    monkeypatch.setattr(guard_mod, "connection_refusal", opened)
    monkeypatch.setattr(router_mod, "_run_ibmi", opened)
    resp = client.post(f"/agents/sales/tools/{tool}:call", json={"params": {}})
    assert (resp.status_code, resp.json()["error_id"]) == (status, error_id)
    assert toolbox.calls == []


def test_only_the_owner_or_an_admin_calls_a_tool(
    client: TestClient,  # noqa: F811
    callers: Callers,
    sales,
    toolbox,
) -> None:
    _call_as(client, callers, EVE)
    resp = client.post("/agents/sales/tools/top_customers:call", json={})
    assert resp.status_code == 403
    assert toolbox.calls == []


def test_a_direct_calls_tool_error_names_the_source(
    client: TestClient,  # noqa: F811
    sales,
    toolbox,
) -> None:
    """Toolbox's call-time text does not name the source; the route does."""
    toolbox.outcome["raise"] = toolbox_service.ToolError('relation "x" does not exist')
    resp = client.post("/agents/sales/tools/top_customers:call", json={})
    body = resp.json()
    assert (resp.status_code, body["error_id"]) == (422, "tool_error")
    assert body["source"] == "shop"
    assert body["detail"] == 'shop: relation "x" does not exist'
