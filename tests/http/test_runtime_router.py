"""``/agents/{id}/bindings|model|runtime`` and the run and schedule guard,
over HTTP.

The services behind the routes are faked; their database behaviour is covered
in ``tests/integration/test_bindings.py``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

import runtime.guard as guard_mod
import runtime.router as router_mod
from auth.middleware import SCHEDULER_PRINCIPAL
from auth.principals import Principal
from connections.service import Connection, ConnectionNotFound
from runtime.agents import CodeComponent, StoredAgent
from runtime.authority import Finding
from runtime.bindings import (
    AgentNotFound,
    BindResult,
    CallerWiring,
    Effective,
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
    is_default=False,
)
MINE = replace(INSPECT, id=UUID(int=2), name="adam@acmedev", is_default=True)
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
    config={"model": {"id": "claude-x", "provider": "Anthropic"}},
    ixora={
        "managed_by": "manifest",
        "model_hint": "anthropic:claude-x",
        "source": {"ref": "v1.1.0", "commit": "3f9c2e1", "dirty": False},
    },
)


class _Bindings:
    """Slots and bindings in memory; ``for_caller`` follows the real rule: a
    caller's default fills unbound slots of a code agent or one they applied."""

    def __init__(self) -> None:
        self.slots_by_agent: dict[str, list[Slot]] = {"order-holds": SLOTS}
        self.bound: dict[str, dict[str, Connection]] = {}
        self.defaults: dict[str, Connection] = {}
        self.authors: dict[str, str] = {"order-holds": "adam"}
        self.code: set[str] = set()
        self.bind_error: Exception | None = None
        # The connection bind puts in each assigned slot.
        self.bind_to: Connection = INSPECT
        self.bind_calls: list[tuple[Principal, str, Mapping[str | None, str]]] = []
        self.checked: list[tuple[str, list[str]]] = []
        self.checked_requires: dict[str, Mapping[str, Any]] = {}

    def slots(self, agent_id: str) -> list[Slot] | None:
        return self.slots_by_agent.get(agent_id)

    def bindings(self, agent_id: str) -> dict[str, Connection | None]:
        bound = self.bound.get(agent_id, {})
        return {s.name: bound.get(s.name) for s in self.slots(agent_id) or []}

    def for_caller(
        self, agent_id: str, caller: Principal | None
    ) -> CallerWiring | None:
        slots = self.slots(agent_id)
        if slots is None:
            return None
        bound = self.bindings(agent_id)
        default = None if caller is None else self.defaults.get(caller.name)
        covered = caller is not None and (
            agent_id in self.code or self.authors.get(agent_id) == caller.name
        )
        fallback = Effective(default, "default") if default and covered else None
        return CallerWiring(
            slots=slots,
            bound=bound,
            effective={
                slot: Effective(c, "binding") if c else fallback
                for slot, c in bound.items()
            },
            covered=covered,
            default=default,
        )

    def bind(
        self, principal: Principal, agent_id: str, assignments: Mapping[str | None, str]
    ) -> BindResult:
        self.bind_calls.append((principal, agent_id, dict(assignments)))
        if self.bind_error is not None:
            raise self.bind_error
        slots = self.slots(agent_id) or []
        assigned = [key or slots[0].name for key in assignments]
        for slot in assigned:
            self.bound.setdefault(agent_id, {})[slot] = self.bind_to
        return BindResult(slots, assigned)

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
    """agno's paginated ``get_schedules``, and ``get_schedule`` by id."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def get_schedules(self, *, limit: int, page: int) -> tuple[list[dict], int]:
        start = (page - 1) * limit
        return self.rows[start : start + limit], len(self.rows)

    def get_schedule(self, schedule_id: str) -> dict[str, Any] | None:
        return next((row for row in self.rows if row["id"] == schedule_id), None)


class _As:
    """Sets ``request.state.principal`` like the auth middleware."""

    def __init__(self, app: ASGIApp, caller: SimpleNamespace) -> None:
        self.app = app
        self.caller = caller

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {})["principal"] = self.caller.principal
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
def caller() -> SimpleNamespace:
    """Who calls; tests may swap the principal (the scheduler, another user)."""
    return SimpleNamespace(principal=ADAM)


@pytest.fixture
def runners(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], list[str]]:
    """(kind, id) → the IBM i agents a code team or workflow runs."""
    known: dict[tuple[str, str], list[str]] = {}
    monkeypatch.setattr(
        guard_mod,
        "code_ibmi_runners",
        lambda kind, component_id: known.get((kind, component_id)),
    )
    return known


@pytest.fixture
def stored_schedules(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The schedules agno stores, as the guard reads them for an update."""
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(guard_mod, "get_postgres_db", lambda: _Schedules(rows))
    return rows


@pytest.fixture
def client(
    bindings: _Bindings,
    wiring: _Wiring,
    agents: dict[str, Any],
    caller: SimpleNamespace,
    runners: dict[tuple[str, str], list[str]],
    stored_schedules: list[dict[str, Any]],
) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.runtime_router)

    @app.post("/agents/{agent_id}/runs")
    @app.post("/full/agents/{agent_id}/runs")
    @app.post("/agents/{agent_id}/runs/{run_id}/continue")
    @app.post("/teams/{agent_id}/runs")
    def _run(agent_id: str) -> dict[str, str]:
        return {"ran": agent_id}

    @app.post("/schedules")
    @app.post("/full/schedules")
    @app.patch("/schedules/{schedule_id}")
    async def _schedule(request: Request) -> dict[str, Any]:
        body = await request.body()
        try:
            return {"received": json.loads(body)}
        except ValueError:
            return {"unparsed": body.decode()}

    app.add_middleware(RunGuardMiddleware)
    app.add_middleware(_As, caller=caller)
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
    assert rows[0]["connection"]["is_default"] is False
    assert rows[0]["requires"] == {"objects": [{"object": "ORDLIB/ORDHDR"}]}
    assert rows[0]["effective"]["via"] == "binding"
    assert rows[0]["effective"]["connection"]["name"] == "ohinspect@acmedev"
    assert rows[1]["connection"] is None
    assert rows[1]["effective"] is None  # adam has no default yet


def test_rows_show_what_each_slot_runs_on_for_the_caller(
    client: TestClient, bindings: _Bindings, caller: SimpleNamespace
) -> None:
    """adam applied order-holds: his default fills its unbound slot, for him."""
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    bindings.defaults = {"adam": MINE, "eve": replace(MINE, owner="eve")}

    rows = client.get("/agents/order-holds/bindings").json()
    assert [(r["slot"], r["effective"]["via"]) for r in rows] == [
        ("inspect", "binding"),
        ("release", "default"),
    ]
    assert rows[1]["effective"]["connection"]["name"] == "adam@acmedev"
    assert rows[1]["connection"] is None

    caller.principal = replace(ADAM, id=uuid4(), name="eve")
    rows = client.get("/agents/order-holds/bindings").json()
    assert [r["effective"] and r["effective"]["via"] for r in rows] == [
        "binding",
        None,
    ]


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
    assert [r["effective"] and r["effective"]["via"] for r in body["bindings"]] == [
        "binding",
        None,
    ]
    assert body["bind_command"] == (
        "ixora agents bind order-holds release=<connection>"
    )
    assert body["notes"] == []  # OHINSPECT has no *ALLOBJ


def test_findings_checked_as_allobj_carry_a_note(
    client: TestClient, bindings: _Bindings
) -> None:
    """Every object check passes for *ALLOBJ: its findings prove nothing."""
    bindings.bind_to = replace(INSPECT, special_authorities=["*ALLOBJ", "*JOBCTL"])
    body = client.put(
        "/agents/order-holds/bindings",
        json={"bindings": {"inspect": "ohinspect@acmedev"}},
    ).json()
    assert body["notes"] == [
        "profile 'inspect' was checked as OHINSPECT (ohinspect@acmedev), which has "
        "*ALLOBJ: every object check passes, so these findings say nothing about "
        "least privilege. Check it under a profile without *ALLOBJ."
    ]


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
    agents["studio"] = StoredAgent("studio", "S", 1, {}, {})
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
    assert (view["source"], view["version"]) == ("manifest", 4)
    assert "label" not in view
    assert (view["source_ref"], view["source_commit"], view["dirty"]) == (
        "v1.1.0",
        "3f9c2e1",
        False,
    )
    assert [p["slot"] for p in view["profiles"]] == ["inspect", "release"]
    assert view["unbound"] == ["release"]
    assert view["bind_command"] == "ixora agents bind order-holds release=<connection>"
    assert (view["runnable"], view["schedulable"]) == (False, False)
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

    assert (view["source"], view["version"]) == ("code", None)
    assert view["name"] == "IBM i Agent"
    assert view["unbound"] == ["default"]
    assert view["bind_command"] == "ixora agents bind ibmi-agent <connection>"
    assert (view["runnable"], view["schedulable"]) == (False, False)
    assert view["model"] == {"id": "openai:gpt-x", "rule": "override"}

    # A code agent runs on any caller's default; a schedule still needs a bind.
    bindings.code.add("ibmi-agent")
    bindings.defaults["adam"] = MINE
    view = client.get("/agents/ibmi-agent/runtime").json()
    assert (view["runnable"], view["schedulable"]) == (True, False)
    assert view["profiles"][0]["effective"]["via"] == "default"
    assert view["unbound"] == ["default"]


def test_a_fully_bound_agent_is_runnable_and_schedulable(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    view = client.get("/agents/order-holds/runtime").json()
    assert (view["runnable"], view["schedulable"]) == (True, True)
    assert view["bind_command"] is None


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


BIND_BOTH = "ixora agents bind order-holds inspect=<connection> release=<connection>"


def test_run_of_an_unbound_agent_is_refused(client: TestClient) -> None:
    """adam applied it but has no default: both fixes are named."""
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "order-holds is not runnable: 2 profiles unbound (inspect, release). "
            f"Run: {BIND_BOTH} (a binding applies to every user of this "
            "instance) or set your default: ixora connections default <name>"
        ),
        "error_id": "profile_unbound",
        "unbound": ["inspect", "release"],
        "bind_command": BIND_BOTH,
    }


def test_the_authors_default_makes_the_agent_runnable(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.defaults["adam"] = MINE
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert resp.json() == {"ran": "order-holds"}


def test_another_users_default_does_not_run_your_agent(
    client: TestClient, bindings: _Bindings, caller: SimpleNamespace
) -> None:
    caller.principal = replace(ADAM, id=uuid4(), name="eve")
    bindings.defaults["eve"] = replace(MINE, owner="eve")
    resp = client.post("/agents/order-holds/runs")
    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        "order-holds is not runnable: 2 profiles unbound (inspect, release). "
        "Your default connection runs only the agents you applied and those "
        f"shipped with the instance. Run: {BIND_BOTH} (a binding applies to "
        "every user of this instance)"
    )


def test_scheduled_runs_need_every_slot_bound(
    client: TestClient, bindings: _Bindings, caller: SimpleNamespace
) -> None:
    """The schedule's owner has a default that covers the agent; not enough."""
    caller.principal = SCHEDULER_PRINCIPAL
    bindings.defaults["adam"] = MINE
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    resp = client.post("/agents/order-holds/runs")
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "Scheduled run refused: order-holds has 1 profile unbound (release), "
            "and scheduled runs use bindings only, never a default connection. "
            "Run: ixora agents bind order-holds release=<connection>"
        ),
        "error_id": "bindings_required",
        "unbound": ["release"],
        "bind_command": "ixora agents bind order-holds release=<connection>",
    }
    bindings.bound["order-holds"]["release"] = INSPECT
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}


def test_scheduled_team_runs_need_their_members_bound(
    client: TestClient,
    bindings: _Bindings,
    caller: SimpleNamespace,
    runners: dict[tuple[str, str], list[str]],
) -> None:
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    runners[("teams", "ops-team")] = ["ibmi-agent"]
    assert client.post("/teams/ops-team/runs").json() == {"ran": "ops-team"}

    caller.principal = SCHEDULER_PRINCIPAL
    resp = client.post("/teams/ops-team/runs")
    assert resp.status_code == 409
    assert resp.json()["unbound"] == ["ibmi-agent/default"]
    assert resp.json()["bind_command"] == "ixora agents bind ibmi-agent <connection>"


def test_a_single_slot_agent_is_told_to_bind_without_a_slot_name(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    resp = client.post("/full/agents/ibmi-agent/runs")  # under a mount prefix
    assert resp.status_code == 409
    assert resp.json()["bind_command"] == "ixora agents bind ibmi-agent <connection>"


def test_a_version_pinned_run_is_left_to_its_tool_calls(
    client: TestClient, bindings: _Bindings, caller: SimpleNamespace
) -> None:
    """The current version is adam's; eve pins one she applied. That version's
    author decides at each tool call, so the guard lets it through."""
    caller.principal = replace(ADAM, id=uuid4(), name="eve")
    bindings.defaults["eve"] = replace(MINE, owner="eve")
    run = "/agents/order-holds/runs"
    assert client.post(run, data={"message": "hi"}).status_code == 409
    assert client.post(run, data={"message": "hi", "version": ""}).status_code == 409
    resp = client.post(run, data={"message": "hi", "version": "1"})
    assert resp.json() == {"ran": "order-holds"}
    resp = client.post(
        run, data={"version": "1"}, files={"files": ("a.txt", b"x", "text/plain")}
    )
    assert resp.json() == {"ran": "order-holds"}
    # Scheduled runs use bindings only, whatever version they name.
    caller.principal = SCHEDULER_PRINCIPAL
    resp = client.post(run, data={"message": "hi", "version": "1"})
    assert resp.json()["error_id"] == "bindings_required"


def test_bound_unknown_and_continued_runs_pass(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}
    # Not an agent this instance knows: agno answers.
    assert client.post("/agents/nope/runs").status_code == 200
    bindings.bound.clear()
    assert client.post("/agents/order-holds/runs/r1/continue").status_code == 200


# ---------------------------------------------------------------------------
# schedule guard
# ---------------------------------------------------------------------------


def _schedule(endpoint: str, **fields: Any) -> dict[str, Any]:
    return {"name": "daily", "cron_expr": "0 7 * * *", "endpoint": endpoint, **fields}


def test_scheduling_an_unbound_agent_is_refused(
    client: TestClient, bindings: _Bindings
) -> None:
    """Even for its author with a default: schedules use bindings only."""
    bindings.defaults["adam"] = MINE
    resp = client.post("/schedules", json=_schedule("/agents/order-holds/runs"))
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "Cannot schedule: order-holds has 2 profiles unbound (inspect, "
            "release), and scheduled runs use bindings only, never a default "
            f"connection. Run: {BIND_BOTH}"
        ),
        "error_id": "bindings_required",
        "unbound": ["inspect", "release"],
        "bind_command": BIND_BOTH,
    }


def test_a_schedule_of_a_bound_agent_reaches_agno_with_its_body(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    body = _schedule("/agents/order-holds/runs", payload={"message": "x" * 70_000})
    resp = client.post("/full/schedules", json=body)
    assert resp.status_code == 200
    assert resp.json() == {"received": body}


@pytest.mark.parametrize(
    "body",
    [
        {"cron_expr": "0 8 * * *"},  # keeps its endpoint
        _schedule("/agents/order-holds/runs", method="GET"),  # runs nothing
        _schedule("/sessions"),  # not a run endpoint
        _schedule("/agents/nope/runs"),  # agno answers
    ],
)
def test_schedule_updates_that_run_nothing_unbound_pass(
    client: TestClient,
    stored_schedules: list[dict[str, Any]],
    body: dict[str, Any],
) -> None:
    stored_schedules.append({"id": "s1", "endpoint": "/sessions", "method": "POST"})
    resp = client.patch("/schedules/s1", json=body)
    assert resp.status_code == 200
    assert resp.json() == {"received": body}


def test_repointing_a_schedule_at_an_unbound_agent_is_refused(
    client: TestClient, stored_schedules: list[dict[str, Any]]
) -> None:
    stored_schedules.append({"id": "s1", "endpoint": "/sessions", "method": "POST"})
    resp = client.patch("/schedules/s1", json={"endpoint": "/agents/order-holds/runs"})
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "bindings_required"


def test_an_update_is_checked_against_the_schedule_it_leaves(
    client: TestClient, stored_schedules: list[dict[str, Any]]
) -> None:
    """A method-only PATCH that makes a GET schedule POST to an agent's runs,
    or an endpoint-only PATCH on a POST schedule, runs the agent."""
    stored_schedules.append(
        {"id": "s1", "endpoint": "/agents/order-holds/runs", "method": "GET"}
    )
    stored_schedules.append({"id": "s2", "endpoint": "/sessions", "method": "GET"})
    resp = client.patch("/schedules/s1", json={"method": "post"})
    assert resp.status_code == 409
    assert resp.json()["unbound"] == ["inspect", "release"]
    # Stays a GET, or is not a run endpoint: runs nothing.
    for schedule_id, body in (
        ("s2", {"method": "POST"}),
        ("s1", {"endpoint": "/agents/order-holds/runs/"}),
        ("missing", {"method": "POST"}),  # agno answers 404
    ):
        assert client.patch(f"/schedules/{schedule_id}", json=body).status_code == 200


@pytest.mark.parametrize(
    "endpoint",
    ["/agents/order%2Dholds/runs", "/%61gents/order-holds/runs"],
)
def test_a_percent_encoded_endpoint_is_checked_as_it_fires(
    client: TestClient, endpoint: str
) -> None:
    """The server decodes the path the schedule fires at."""
    resp = client.post("/schedules", json=_schedule(endpoint))
    assert resp.status_code == 409
    assert resp.json()["unbound"] == ["inspect", "release"]


def test_a_malformed_schedule_body_is_left_to_agno(client: TestClient) -> None:
    resp = client.post(
        "/schedules",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert resp.json() == {"unparsed": "{not json"}


def test_team_and_workflow_schedules_check_the_agents_they_run(
    client: TestClient,
    bindings: _Bindings,
    runners: dict[tuple[str, str], list[str]],
) -> None:
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    runners[("teams", "ops-team")] = ["ibmi-agent", "order-holds"]
    runners[("workflows", "no-ibmi")] = []
    bindings.bound["order-holds"] = {"inspect": INSPECT}

    resp = client.post("/schedules", json=_schedule("/teams/ops-team/runs"))
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "Cannot schedule: ops-team has 2 profiles unbound (ibmi-agent/default, "
            "order-holds/release), and scheduled runs use bindings only, never a "
            "default connection. Run: ixora agents bind ibmi-agent <connection> "
            "&& ixora agents bind order-holds release=<connection>"
        ),
        "error_id": "bindings_required",
        "unbound": ["ibmi-agent/default", "order-holds/release"],
        "bind_command": (
            "ixora agents bind ibmi-agent <connection> && "
            "ixora agents bind order-holds release=<connection>"
        ),
    }
    # No IBM i agents, or a stored team (members known only when it runs).
    for endpoint in ("/workflows/no-ibmi/runs", "/teams/stored-team/runs"):
        assert client.post("/schedules", json=_schedule(endpoint)).status_code == 200
