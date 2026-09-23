"""``/agents/{id}/bindings|model|runtime`` and the run guard, over HTTP.

The services behind the routes are faked; their database behaviour is covered
in ``tests/integration/test_bindings.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

import runtime.guard as guard_mod
import runtime.router as router_mod
from auth.principals import Principal
from connections.service import Connection, ConnectionNotFound
from runtime.agents import CodeComponent, StoredAgent
from runtime.authority import Finding
from runtime.bindings import (
    AgentNotFound,
    BindResult,
    InvalidBinding,
    NotAnIbmiAgent,
    NotConnectionOwner,
    Slot,
    SlotHeld,
)
from runtime.guard import RunGuardMiddleware
from runtime.models import ModelNotInCatalog, ModelUnavailable

NOW = datetime(2026, 9, 23, tzinfo=UTC)
ADAM = Principal(id=uuid4(), name="adam", role="member")

INSPECT = Connection(
    id=UUID(int=1),
    owner="adam",
    name="ohinspect@acmedev",
    host="acmedev.example.com",
    port=8076,
    user="OHINSPECT",
    system_name="ACMEDEV",
    release="7.5",
    special_authorities=[],
    group_profile=None,
    options={"access": "read only"},
    tls_fingerprint="sha256:" + "a" * 64,
    credential_version=1,
    created_at=NOW,
    updated_at=NOW,
    last_checked_at=None,
    last_used_at=None,
)
SLOTS = [
    Slot("inspect", "Read orders", {"objects": [{"object": "ORDLIB/ORDHDR"}]}),
    Slot("release", "Release holds", {}),
]
FINDING = Finding(
    "inspect",
    "object",
    "ORDLIB/ORDHDR (*FILE)",
    "*USE",
    "missing",
    "GRTOBJAUT OBJ(ORDLIB/ORDHDR) OBJTYPE(*FILE) USER(OHINSPECT) AUT(*USE)",
)
MANIFEST_AGENT = StoredAgent(
    id="order-holds",
    name="Order Holds",
    version=4,
    label="v1.1.0",
    config={"model": {"id": "claude-x", "provider": "Anthropic"}},
    ixora={
        "managed_by": "manifest",
        "model_hint": "anthropic:claude-x",
        "source": {"ref": "v1.1.0", "commit": "3f9c2e1", "dirty": False},
    },
)


class _Bindings:
    def __init__(self) -> None:
        self.slots_by_agent: dict[str, list[Slot]] = {"order-holds": SLOTS}
        self.bound: dict[str, dict[str, Connection]] = {}
        self.bind_error: Exception | None = None
        self.bind_calls: list[tuple[Principal, str, Mapping[str | None, str]]] = []
        self.checked: list[tuple[str, list[str]]] = []
        self.checked_requires: dict[str, Mapping[str, Any]] = {}

    def slots(self, agent_id: str) -> list[Slot] | None:
        return self.slots_by_agent.get(agent_id)

    def bindings(self, agent_id: str) -> dict[str, Connection | None]:
        bound = self.bound.get(agent_id, {})
        return {s.name: bound.get(s.name) for s in self.slots(agent_id) or []}

    def bind(
        self, principal: Principal, agent_id: str, assignments: Mapping[str | None, str]
    ) -> BindResult:
        self.bind_calls.append((principal, agent_id, dict(assignments)))
        if self.bind_error is not None:
            raise self.bind_error
        slots = self.slots(agent_id) or []
        assigned = [key or slots[0].name for key in assignments]
        for slot in assigned:
            self.bound.setdefault(agent_id, {})[slot] = INSPECT
        return BindResult(slots, self.bindings(agent_id), assigned)

    def targets(
        self, agent_id: str, slots: list[str]
    ) -> tuple[dict[str, Any], dict[str, str]]:
        return {slot: SimpleNamespace(agent_id=agent_id) for slot in slots}, {}

    async def check_slots(
        self, targets: Mapping[str, Any], requires: Mapping[str, Mapping[str, Any]]
    ) -> list[Finding]:
        agent_id = next(iter(targets.values())).agent_id
        self.checked.append((agent_id, list(requires)))
        self.checked_requires = dict(requires)
        return [FINDING]


class _Wiring:
    def __init__(self) -> None:
        self.overrides: dict[str, str] = {}
        self.error: Exception | None = None

    def override(self, agent_id: str) -> str | None:
        return self.overrides.get(agent_id)

    def set(self, principal: Principal, agent_id: str, model: str) -> None:
        if self.error is not None:
            raise self.error
        self.overrides[agent_id] = model

    def clear(self, agent_id: str) -> None:
        self.overrides.pop(agent_id, None)

    def resolve(self, agent_id: str, hint: str | None) -> tuple[str, str]:
        if agent_id in self.overrides:
            return self.overrides[agent_id], "override"
        return (hint, "manifest") if hint else ("anthropic:default", "default")


class _Schedules:
    """agno's paginated ``get_schedules``."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def get_schedules(self, *, limit: int, page: int) -> tuple[list[dict], int]:
        start = (page - 1) * limit
        return self.rows[start : start + limit], len(self.rows)


class _As:
    def __init__(self, app: ASGIApp, principal: Principal) -> None:
        self.app = app
        self.principal = principal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {})["principal"] = self.principal
        await self.app(scope, receive, send)


@pytest.fixture
def bindings(monkeypatch: pytest.MonkeyPatch) -> _Bindings:
    fake = _Bindings()
    monkeypatch.setattr(router_mod, "get_bindings_service", lambda: fake)
    monkeypatch.setattr(router_mod, "check_slots", fake.check_slots)
    monkeypatch.setattr(guard_mod, "get_bindings_service", lambda: fake)
    return fake


@pytest.fixture
def wiring(monkeypatch: pytest.MonkeyPatch) -> _Wiring:
    fake = _Wiring()
    monkeypatch.setattr(router_mod, "get_model_wiring", lambda: fake)
    return fake


@pytest.fixture
def agents(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """agent id → list[CodeComponent] (code) or StoredAgent (stored)."""
    registry: dict[str, Any] = {"order-holds": MANIFEST_AGENT}
    monkeypatch.setattr(
        router_mod,
        "code_components",
        lambda agent_id: v if isinstance(v := registry.get(agent_id), list) else [],
    )
    monkeypatch.setattr(
        router_mod,
        "stored_agent",
        lambda agent_id: (
            v if isinstance(v := registry.get(agent_id), StoredAgent) else None
        ),
    )
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules([]))
    return registry


@pytest.fixture
def client(bindings: _Bindings, wiring: _Wiring, agents: dict[str, Any]) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.runtime_router)

    @app.post("/agents/{agent_id}/runs")
    @app.post("/full/agents/{agent_id}/runs")
    @app.post("/agents/{agent_id}/runs/{run_id}/continue")
    def _run(agent_id: str) -> dict[str, str]:
        return {"ran": agent_id}

    app.add_middleware(RunGuardMiddleware)
    app.add_middleware(_As, principal=ADAM)
    return TestClient(app)


# ---------------------------------------------------------------------------
# bindings
# ---------------------------------------------------------------------------


def test_get_bindings_lists_every_slot(client: TestClient, bindings: _Bindings) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    rows = client.get("/agents/order-holds/bindings").json()
    assert [(r["slot"], r["description"]) for r in rows] == [
        ("inspect", "Read orders"),
        ("release", "Release holds"),
    ]
    assert rows[0]["connection"]["name"] == "ohinspect@acmedev"
    assert rows[0]["connection"]["user"] == "OHINSPECT"
    assert rows[0]["requires"] == {"objects": [{"object": "ORDLIB/ORDHDR"}]}
    assert rows[1]["connection"] is None


def test_get_bindings_of_an_unknown_agent_is_404(client: TestClient) -> None:
    resp = client.get("/agents/nope/bindings")
    assert resp.status_code == 404
    assert resp.json() == {
        "detail": "Agent 'nope' not found",
        "error_id": "agent_not_found",
    }


def test_put_bindings_binds_and_reports_findings(
    client: TestClient, bindings: _Bindings
) -> None:
    resp = client.put(
        "/agents/order-holds/bindings",
        json={"bindings": {"inspect": "ohinspect@acmedev"}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert bindings.bind_calls == [
        (ADAM, "order-holds", {"inspect": "ohinspect@acmedev"})
    ]
    assert bindings.checked == [("order-holds", ["inspect"])]
    # The stored definition's requires are checked for the slots just bound.
    assert bindings.checked_requires == {"inspect": SLOTS[0].requires}
    assert body["findings"] == [
        {
            "slot": "inspect",
            "kind": "object",
            "target": "ORDLIB/ORDHDR (*FILE)",
            "required": "*USE",
            "status": "missing",
            "fix": FINDING.fix,
        }
    ]
    assert [(r["slot"], r["connection"] is not None) for r in body["bindings"]] == [
        ("inspect", True),
        ("release", False),
    ]
    assert body["bind_command"] == (
        "ixora agents bind order-holds release=<connection>"
    )


def test_an_empty_key_names_the_only_slot(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    resp = client.put(
        "/agents/ibmi-agent/bindings", json={"bindings": {"": "adam@acmedev"}}
    )
    assert resp.status_code == 200
    assert bindings.bind_calls[-1][2] == {None: "adam@acmedev"}
    assert bindings.checked == [("ibmi-agent", ["default"])]


@pytest.mark.parametrize(
    ("error", "status", "error_id"),
    [
        (AgentNotFound("Agent 'x' not found"), 404, "agent_not_found"),
        (ConnectionNotFound("Connection 'x' not found"), 404, "connection_not_found"),
        (NotConnectionOwner("belongs to eve"), 403, "connection_not_owned"),
        (NotAnIbmiAgent("no IBM i tools"), 400, "not_an_ibmi_agent"),
        (InvalidBinding("no profile 'x'"), 400, "unknown_slot"),
    ],
)
def test_bind_errors_map_to_http(
    client: TestClient,
    bindings: _Bindings,
    error: Exception,
    status: int,
    error_id: str,
) -> None:
    bindings.bind_error = error
    resp = client.put(
        "/agents/order-holds/bindings", json={"bindings": {"inspect": "x"}}
    )
    assert resp.status_code == status
    assert resp.json() == {"detail": str(error), "error_id": error_id}
    assert bindings.checked == []


def test_a_slot_another_principal_holds_is_409(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.bind_error = SlotHeld(
        "order-holds", "inspect", replace(INSPECT, owner="eve")
    )
    resp = client.put(
        "/agents/order-holds/bindings", json={"bindings": {"inspect": "mine"}}
    )
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": "order-holds: profile 'inspect' is bound to eve's connection "
        "ohinspect@acmedev; only eve or an admin may bind it to another connection",
        "error_id": "profile_bound",
        "owner": "eve",
    }


@pytest.mark.parametrize("body", [{"bindings": {}}, {"bindings": {"a": "b"}, "x": 1}])
def test_put_bindings_validates_the_body(client: TestClient, body: dict) -> None:
    resp = client.put("/agents/order-holds/bindings", json=body)
    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"
    assert isinstance(resp.json()["detail"], str)


# ---------------------------------------------------------------------------
# model
# ---------------------------------------------------------------------------


def test_put_model_sets_an_override(client: TestClient, wiring: _Wiring) -> None:
    resp = client.put("/agents/order-holds/model", json={"model": "openai:gpt-x"})
    assert resp.json() == {"model": "openai:gpt-x", "rule": "override"}
    assert wiring.overrides == {"order-holds": "openai:gpt-x"}


@pytest.mark.parametrize(
    ("error", "error_id"),
    [
        (ModelNotInCatalog("not in this instance's catalog"), "model_not_in_catalog"),
        (ModelUnavailable("cannot be built: no key"), "model_unavailable"),
    ],
)
def test_put_model_refusals_are_400(
    client: TestClient, wiring: _Wiring, error: Exception, error_id: str
) -> None:
    wiring.error = error
    resp = client.put("/agents/order-holds/model", json={"model": "x:y"})
    assert resp.status_code == 400
    assert resp.json() == {"detail": str(error), "error_id": error_id}


def test_model_of_an_unknown_agent_is_404(client: TestClient) -> None:
    resp = client.put("/agents/nope/model", json={"model": "a:b"})
    assert resp.status_code == 404
    assert resp.json()["error_id"] == "agent_not_found"
    assert client.delete("/agents/nope/model").status_code == 404


def test_studio_agents_keep_their_model(
    client: TestClient, agents: dict[str, Any]
) -> None:
    agents["studio"] = StoredAgent("studio", "S", 1, None, {}, {})
    resp = client.put("/agents/studio/model", json={"model": "openai:gpt-x"})
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "model_not_overridable"
    assert client.delete("/agents/studio/model").status_code == 409


def test_delete_model_reports_what_the_agent_resolves_to(
    client: TestClient, wiring: _Wiring, agents: dict[str, Any]
) -> None:
    wiring.overrides["order-holds"] = "openai:gpt-x"
    assert client.delete("/agents/order-holds/model").json() == {
        "model": "anthropic:claude-x",
        "rule": "manifest",
    }

    code_agent = SimpleNamespace(name="IBM i", model=None)
    agents["ibmi-agent"] = [
        CodeComponent(
            obj=code_agent,  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
            carries_ibmi=True,
        )
    ]
    wiring.overrides["ibmi-agent"] = "openai:gpt-x"
    assert client.delete("/agents/ibmi-agent/model").json() == {
        "model": "anthropic:claude-code",
        "rule": "default",
    }


# ---------------------------------------------------------------------------
# runtime view
# ---------------------------------------------------------------------------


def test_runtime_view_of_a_manifest_agent(
    client: TestClient,
    bindings: _Bindings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    other = {"endpoint": "/agents/other/runs"}
    schedules = [
        *(
            {
                "id": f"s{i}",
                "name": "x",
                "cron_expr": "* * * * *",
                "enabled": True,
                **other,
            }
            for i in range(150)
        ),
        {
            "id": "daily",
            "name": "order-holds-daily",
            "cron_expr": "0 7 * * 1-5",
            "enabled": True,
            "endpoint": "/agents/order-holds/runs",
        },
    ]
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules(schedules))

    view = client.get("/agents/order-holds/runtime").json()

    assert view["id"] == "order-holds"
    assert view["name"] == "Order Holds"
    assert (view["source"], view["version"], view["label"]) == ("manifest", 4, "v1.1.0")
    assert (view["source_ref"], view["source_commit"], view["dirty"]) == (
        "v1.1.0",
        "3f9c2e1",
        False,
    )
    assert [p["slot"] for p in view["profiles"]] == ["inspect", "release"]
    assert view["unbound"] == ["release"]
    assert view["bind_command"] == "ixora agents bind order-holds release=<connection>"
    assert view["model"] == {"id": "anthropic:claude-x", "rule": "manifest"}
    assert view["schedules"] == [
        {
            "id": "daily",
            "name": "order-holds-daily",
            "cron": "0 7 * * 1-5",
            "enabled": True,
        }
    ]


def test_runtime_view_of_a_code_agent(
    client: TestClient, bindings: _Bindings, agents: dict[str, Any], wiring: _Wiring
) -> None:
    agents["ibmi-agent"] = [
        CodeComponent(
            obj=SimpleNamespace(name="IBM i Agent"),  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
            carries_ibmi=True,
        )
    ]
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    wiring.overrides["ibmi-agent"] = "openai:gpt-x"

    view = client.get("/agents/ibmi-agent/runtime").json()

    assert (view["source"], view["version"], view["label"]) == ("code", None, None)
    assert view["name"] == "IBM i Agent"
    assert view["unbound"] == ["default"]
    assert view["bind_command"] == "ixora agents bind ibmi-agent <connection>"
    assert view["model"] == {"id": "openai:gpt-x", "rule": "override"}


def test_runtime_view_of_an_unknown_agent_is_404(client: TestClient) -> None:
    resp = client.get("/agents/nope/runtime")
    assert resp.status_code == 404
    assert resp.json()["error_id"] == "agent_not_found"


def test_routes_need_a_principal(
    bindings: _Bindings, wiring: _Wiring, agents: dict[str, Any]
) -> None:
    app = FastAPI()
    app.include_router(router_mod.runtime_router)
    resp = TestClient(app).get("/agents/order-holds/runtime")
    assert resp.status_code == 401
    assert resp.json() == {
        "detail": "Authentication required",
        "error_id": "authentication_required",
    }


# ---------------------------------------------------------------------------
# run guard
# ---------------------------------------------------------------------------


def test_run_of_an_unbound_agent_is_refused(client: TestClient) -> None:
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "order-holds is not runnable: 2 profiles unbound (inspect, release). "
            "Run: ixora agents bind order-holds inspect=<connection> "
            "release=<connection>"
        ),
        "error_id": "profile_unbound",
        "unbound": ["inspect", "release"],
        "bind_command": (
            "ixora agents bind order-holds inspect=<connection> release=<connection>"
        ),
    }


def test_a_single_slot_agent_is_told_to_bind_without_a_slot_name(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    resp = client.post("/full/agents/ibmi-agent/runs")  # under a mount prefix
    assert resp.status_code == 409
    assert resp.json()["bind_command"] == "ixora agents bind ibmi-agent <connection>"


def test_bound_unknown_and_continued_runs_pass(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}
    # Not an agent this instance knows: agno answers.
    assert client.post("/agents/nope/runs").status_code == 200
    bindings.bound.clear()
    assert client.post("/agents/order-holds/runs/r1/continue").status_code == 200
