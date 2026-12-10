"""``/agents/{id}/bindings|model|runtime|inspect`` and the run and schedule guard,
over HTTP.

Requests authenticate as in token mode (the ``callers`` fixture): an access
JWT, a service-account token or the scheduler's internal token, through
agno's ``AuthMiddleware`` and ixora's caller middleware, with user isolation
on. ``/full/...`` reaches a second app mounted under a path prefix, each with
its own auth and run guard.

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
from agno.agent import Agent
from agno.exceptions import ComponentRehydrationError
from agno.models.anthropic import Claude
from agno.os.authz import Authorization
from agno.team import Team
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import runtime.guard as guard_mod
import runtime.models as models_mod
import runtime.router as router_mod
from auth.principals import SCHEDULER_PRINCIPAL, Principal
from auth.roles import role_slug
from connections.service import Connection, ConnectionNotFound
from filesystems.stores import FileStore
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
    OverrideRefused,
    Slot,
    SlotHeld,
)
from runtime.guard import RunGuardMiddleware
from runtime.models import ModelNotInCatalog, ModelUnavailable, run_model
from tests.fakes.approvals import FakeApprovals
from tests.http.conftest import Callers

NOW = datetime(2026, 9, 23, tzinfo=UTC)
ADAM = Principal(uuid4(), "adam", "member", False, credential_id=str(uuid4()))
EVE = Principal(uuid4(), "eve", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
# adam's service account, acting for adam; its agno identity is sa:ci-nightly.
ADAM_SA = Principal(
    ADAM.id, "adam", "member", False, via="sa:ci-nightly", credential_id=str(uuid4())
)
# A member whose role is not member (the tests define it).
DEVUSER = Principal(
    uuid4(), "devuser", "studio-users", False, credential_id=str(uuid4())
)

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
_MANIFEST_STAMP = {
    "managed_by": "manifest",
    "model_hint": "anthropic:claude-x",
    "source": {"ref": "v1.1.0", "commit": "3f9c2e1", "dirty": False},
}
# Manifest apply writes its stamp into the config's own metadata, which is
# where the load hook looks for it (a Studio agent's model must be in the
# catalog; a manifest agent's is resolved from its hint instead).
MANIFEST_AGENT = StoredAgent(
    id="order-holds",
    name="Order Holds",
    version=4,
    config={
        "model": {"id": "claude-x", "provider": "Anthropic"},
        "metadata": {"ixora": _MANIFEST_STAMP},
    },
    ixora=_MANIFEST_STAMP,
    owner="adam",
)


class _Bindings:
    """Slots and bindings in memory; ``for_caller`` follows the real rule: a
    caller's default fills unbound slots of a code agent or one they applied,
    and a scoped caller finds no other caller's draft."""

    def __init__(self) -> None:
        self.slots_by_agent: dict[str, list[Slot]] = {"order-holds": SLOTS}
        # Draft agent id -> its owner.
        self.drafts: dict[str, str] = {}
        self.bound: dict[str, dict[str, Connection]] = {}
        self.defaults: dict[str, Connection] = {}
        self.authors: dict[str, str] = {"order-holds": "adam"}
        self.code: set[str] = set()
        self.bind_error: Exception | None = None
        # The connection bind puts in each assigned slot.
        self.bind_to: Connection = INSPECT
        self.bind_calls: list[tuple[Principal, str, Mapping[str | None, str]]] = []
        # allow_override of each bind call, and the bound slots allowing it.
        self.allow_override_calls: list[bool] = []
        self.overridable: dict[str, set[str]] = {}
        # Agents whose current version uses a personal toolkit.
        self.override_ignored: set[str] = set()
        self.checked: list[tuple[str, list[str]]] = []
        self.checked_requires: dict[str, Mapping[str, Any]] = {}
        # The agent ids of each for_callers call.
        self.batches: list[list[str]] = []

    def slots(self, agent_id: str) -> list[Slot] | None:
        return self.slots_by_agent.get(agent_id)

    def bindings(
        self, agent_id: str, user_id: str | None = None
    ) -> dict[str, Connection | None]:
        if user_id is not None and self.drafts.get(agent_id, user_id) != user_id:
            return {}
        bound = self.bound.get(agent_id, {})
        return {s.name: bound.get(s.name) for s in self.slots(agent_id) or []}

    def for_caller(
        self, agent_id: str, caller: Principal | None, user_id: str | None = None
    ) -> CallerWiring | None:
        slots = self.slots(agent_id)
        owner = self.drafts.get(agent_id, user_id)
        if slots is None or (user_id is not None and owner != user_id):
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
            override=frozenset(self.overridable.get(agent_id, set())),
            override_ignored=agent_id in self.override_ignored,
        )

    def for_callers(
        self, definitions: Mapping[str, Any], caller: Principal | None
    ) -> dict[str, CallerWiring]:
        self.batches.append(list(definitions))
        wirings = {
            agent_id: self.for_caller(agent_id, caller) for agent_id in definitions
        }
        return {agent_id: w for agent_id, w in wirings.items() if w is not None}

    def bind(
        self,
        principal: Principal,
        agent_id: str,
        assignments: Mapping[str | None, str],
        *,
        allow_override: bool = False,
    ) -> BindResult:
        self.bind_calls.append((principal, agent_id, dict(assignments)))
        self.allow_override_calls.append(allow_override)
        if self.bind_error is not None:
            raise self.bind_error
        slots = self.slots(agent_id) or []
        assigned = [key or slots[0].name for key in assignments]
        overridable = self.overridable.setdefault(agent_id, set())
        for slot in assigned:
            self.bound.setdefault(agent_id, {})[slot] = self.bind_to
            if allow_override:
                overridable.add(slot)
            else:
                overridable.discard(slot)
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

    def overrides_of(self, agent_ids: list[str]) -> dict[str, str]:
        return {a: m for a, m in self.overrides.items() if a in agent_ids}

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
    """agno's paginated ``get_schedules``, and ``get_schedule`` by id: with a
    ``user_id``, only that owner's rows."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def _owned(self, user_id: str | None) -> list[dict[str, Any]]:
        return [r for r in self.rows if user_id is None or r.get("user_id") == user_id]

    def get_component(self, component_id: str, user_id: str | None = None) -> None:
        return None  # no stored team or workflow

    def get_schedules(
        self, *, limit: int, page: int, user_id: str | None = None
    ) -> tuple[list[dict], int]:
        rows = self._owned(user_id)
        start = (page - 1) * limit
        return rows[start : start + limit], len(rows)

    def get_schedule(
        self, schedule_id: str, user_id: str | None = None
    ) -> dict[str, Any] | None:
        return next((r for r in self._owned(user_id) if r["id"] == schedule_id), None)


@pytest.fixture
def bindings(monkeypatch: pytest.MonkeyPatch) -> _Bindings:
    fake = _Bindings()
    monkeypatch.setattr(router_mod, "get_bindings_service", lambda: fake)
    monkeypatch.setattr(router_mod, "check_slots", fake.check_slots)
    monkeypatch.setattr(guard_mod, "get_bindings_service", lambda: fake)
    return fake


@pytest.fixture
def wiring(monkeypatch: pytest.MonkeyPatch) -> _Wiring:
    """The overrides; the catalog holds order-holds' model hint."""
    fake = _Wiring()
    monkeypatch.setattr(router_mod, "get_model_wiring", lambda: fake)
    monkeypatch.setattr(router_mod, "catalog_model_ids", lambda: ["anthropic:claude-x"])
    monkeypatch.setattr(models_mod, "default_model_id", lambda: "anthropic:default")
    return fake


@pytest.fixture
def drafts() -> set[str]:
    """The stored agents with no published version."""
    return set()


@pytest.fixture
def agents(monkeypatch: pytest.MonkeyPatch, drafts: set[str]) -> dict[str, Any]:
    """agent id → list[CodeComponent] (code) or StoredAgent (stored).

    A caller reads the stored ones its scoped user id sees under agno's
    catalog rule: its own, unowned, and published ones (an admin, ``None``,
    sees all). ``GET /agents`` lists them after the code agents its instance
    serves."""
    registry: dict[str, Any] = {"order-holds": MANIFEST_AGENT}

    def visible(agent: StoredAgent, user_id: str | None) -> bool:
        return (
            user_id is None or agent.owner in (user_id, None) or agent.id not in drafts
        )

    def stored_agents(user_id: str | None, exclude: list[str]) -> list[StoredAgent]:
        return [
            v
            for a, v in registry.items()
            if isinstance(v, StoredAgent) and a not in exclude and visible(v, user_id)
        ]

    def stored_agent(agent_id: str, user_id: str | None = None) -> StoredAgent | None:
        agent = registry.get(agent_id)
        if isinstance(agent, StoredAgent) and visible(agent, user_id):
            return agent
        return None

    monkeypatch.setattr(router_mod, "stored_agents", stored_agents)

    def code_components(agent_id: str) -> list[Any]:
        found = registry.get(agent_id)
        return found if isinstance(found, list) else []

    # The router and the run guard read the same registry.
    monkeypatch.setattr(router_mod, "code_components", code_components)
    monkeypatch.setattr(guard_mod, "code_components", code_components)
    monkeypatch.setattr(router_mod, "stored_agent", stored_agent)
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules([]))
    return registry


@pytest.fixture
def received() -> list[tuple[dict[str, Any], Any]]:
    """What each run reached agno with: its form fields and the run model."""
    return []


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
def served() -> dict[str, list[str]]:
    """Mount path → the code agents that instance's ``GET /agents`` lists."""
    return {"": [], "/full": []}


@pytest.fixture
def client(
    served: dict[str, list[str]],
    bindings: _Bindings,
    wiring: _Wiring,
    agents: dict[str, Any],
    callers: Callers,
    runners: dict[tuple[str, str], list[str]],
    stored_schedules: list[dict[str, Any]],
    received: list[tuple[dict[str, Any], Any]],
) -> TestClient:
    """Calls as adam; ``_call_as`` switches the caller."""

    def instance(path: str) -> FastAPI:
        app = FastAPI()
        setattr(app.state, router_mod.CODE_AGENT_IDS, served[path])
        app.include_router(router_mod.runtime_router)

        @app.post("/agents/{agent_id}/runs")
        @app.post("/agents/{agent_id}/runs/{run_id}/continue")
        @app.post("/teams/{agent_id}/runs")
        async def _run(agent_id: str, request: Request) -> dict[str, str]:
            form = await request.form()
            fields = {
                key: value if isinstance(value, str) else value.filename
                for key, value in form.items()
            }
            received.append((fields, run_model.get()))
            return {"ran": agent_id}

        @app.post("/schedules")
        @app.patch("/schedules/{schedule_id}")
        async def _schedule(request: Request) -> dict[str, Any]:
            body = await request.body()
            try:
                return {"received": json.loads(body)}
            except ValueError:
                return {"unparsed": body.decode()}

        app.add_middleware(RunGuardMiddleware)
        return callers.app(app)

    # Apps mounted under path prefixes: the parent itself runs no auth.
    parent = FastAPI()
    parent.mount("/full", instance("/full"))
    parent.mount("", instance(""))
    return TestClient(parent, headers=callers.headers(ADAM))


def _call_as(
    client: TestClient,
    callers: Callers,
    principal: Principal,
    scopes: list[str] | None = None,
) -> None:
    client.headers.update(callers.headers(principal, scopes))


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
    client: TestClient, bindings: _Bindings, callers: Callers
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

    _call_as(client, callers, EVE)
    rows = client.get("/agents/order-holds/bindings").json()
    assert [r["effective"] and r["effective"]["via"] for r in rows] == [
        "binding",
        None,
    ]


# adam's connection, with a value in each field only its owner and admins read.
SECRET = replace(
    INSPECT,
    host="secret-host.example.com",
    port=18076,
    user="QSECRET",
    system_name="SECRETSYS",
    release="7.9",
    special_authorities=["*ALLOBJ", "*SECADM"],
    group_profile="QSECGRP",
    options={"access": "read only", "libraries": "SECRETLIB"},
    tls_fingerprint="sha256:" + "f" * 64,
    credential_version=97,
    last_used_at=datetime(2026, 9, 9, 9, 9, 9, tzinfo=UTC),
)
SECRET_VALUES = (
    str(SECRET.id),
    "secret-host",
    "18076",
    "QSECRET",
    "SECRETSYS",
    "7.9",
    "*ALLOBJ",
    "*SECADM",
    "QSECGRP",
    "SECRETLIB",
    "f" * 64,
    "97",
    "2026-09-09",
)
REDUCED = {"owner": "adam", "name": "ohinspect@acmedev"}
VIEW_ROUTES = (
    "/agents/order-holds/bindings",
    "/agents/order-holds/runtime",
    "/agents:runtime",
)


def _profiles(client: TestClient, route: str) -> list[dict[str, Any]]:
    body = client.get(route).json()
    if route.endswith("/bindings"):
        return body
    [view] = [body] if isinstance(body, dict) else body
    return view["profiles"]


@pytest.mark.parametrize("route", VIEW_ROUTES)
def test_another_owners_connection_shows_only_whose_it_is_and_its_name(
    client: TestClient, bindings: _Bindings, callers: Callers, route: str
) -> None:
    """eve reads adam's agent, bound to adam's connection: she learns its owner
    and name (as ``409 profile_bound`` tells), not where it signs on, as whom,
    or with what authority (``GET /connections/{ref}`` is 404 to her)."""
    bindings.bound["order-holds"] = {"inspect": SECRET}
    _call_as(client, callers, EVE)

    resp = client.get(route)

    assert resp.status_code == 200
    assert [v for v in SECRET_VALUES if v in resp.text] == []
    [inspect, _] = _profiles(client, route)
    assert inspect["connection"] == REDUCED
    assert inspect["effective"] == {"connection": REDUCED, "via": "binding"}


@pytest.mark.parametrize("route", VIEW_ROUTES)
@pytest.mark.parametrize("principal", [ADAM, ADMIN])
def test_its_owner_and_an_admin_see_the_full_connection(
    client: TestClient,
    bindings: _Bindings,
    callers: Callers,
    route: str,
    principal: Principal,
) -> None:
    bindings.bound["order-holds"] = {"inspect": SECRET}
    _call_as(client, callers, principal)

    [inspect, _] = _profiles(client, route)

    assert inspect["connection"]["host"] == "secret-host.example.com"
    assert inspect["connection"]["special_authorities"] == ["*ALLOBJ", "*SECADM"]
    assert inspect["effective"]["connection"] == inspect["connection"]


def test_an_override_shows_the_callers_default_in_full_and_the_binding_reduced(
    client: TestClient, bindings: _Bindings, callers: Callers
) -> None:
    """The binding allows override and eve has a default: the slot runs on
    hers, which she sees in full; the binding stays adam's."""
    bindings.bound["order-holds"] = {"inspect": SECRET}
    hers = replace(MINE, owner="eve", name="eve@acmedev")
    wiring = bindings.for_caller("order-holds", EVE)
    assert wiring is not None
    overridden = replace(
        wiring,
        effective={**wiring.effective, "inspect": Effective(hers, "default")},
        override=frozenset({"inspect"}),
    )
    bindings.for_caller = lambda *args, **kwargs: overridden  # type: ignore[method-assign]
    _call_as(client, callers, EVE)

    [inspect, _] = client.get("/agents/order-holds/bindings").json()

    assert inspect["connection"] == REDUCED
    assert inspect["allow_override"] is True
    assert inspect["effective"]["via"] == "default"
    assert inspect["effective"]["connection"]["name"] == "eve@acmedev"
    assert inspect["effective"]["connection"]["host"] == "acmedev.example.com"


@pytest.mark.parametrize(
    ("scopes", "full"),
    [
        (["agents:order-holds:read"], False),
        (["agents:read", "connections:read"], True),
    ],
)
def test_an_account_sees_its_owners_connection_in_full_only_with_connections_read(
    client: TestClient,
    bindings: _Bindings,
    callers: Callers,
    scopes: list[str],
    full: bool,
) -> None:
    """adam's account acts for adam, but ``GET /connections`` needs
    ``connections:read``: an account scoped to one agent reads no more of his
    connections through the agent's views."""
    bindings.bound["order-holds"] = {"inspect": SECRET}
    _call_as(client, callers, ADAM_SA, scopes)

    for route in ("/agents/order-holds/bindings", "/agents/order-holds/runtime"):
        [inspect, _] = _profiles(client, route)
        assert (inspect["connection"] != REDUCED) is full, route
        if not full:
            assert inspect["connection"] == REDUCED


def test_a_bind_shows_another_owners_connection_in_another_slot_reduced(
    client: TestClient, bindings: _Bindings
) -> None:
    """An admin bound adam's ``inspect`` to the admin's own connection; adam
    binds ``release`` to his and gets back the admin's by owner and name."""
    bindings.bound["order-holds"] = {"inspect": replace(SECRET, owner="admin")}
    bindings.bind_to = MINE

    resp = client.put(
        "/agents/order-holds/bindings", json={"bindings": {"release": "adam@acmedev"}}
    )

    assert resp.status_code == 200
    assert [v for v in SECRET_VALUES if v in resp.text] == []
    [inspect, release] = resp.json()["bindings"]
    assert inspect["connection"] == {"owner": "admin", "name": "ohinspect@acmedev"}
    assert release["connection"]["host"] == "acmedev.example.com"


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


def test_a_bind_over_the_persons_check_places_binds_unchecked(
    client: TestClient, bindings: _Bindings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F20 (B1): with both of adam's check places taken (two diffs, applies or
    binds running their checks), the bind is still made, with no findings and
    a note saying why."""
    import runtime.authority as authority_mod

    held = [authority_mod.take_check_place(ADAM) for _ in range(2)]
    try:
        resp = client.put(
            "/agents/order-holds/bindings",
            json={"bindings": {"inspect": "ohinspect@acmedev"}},
        )
    finally:
        for release in held:
            assert release is not None
            release()

    assert resp.status_code == 200
    body = resp.json()
    assert bindings.bind_calls == [
        (ADAM, "order-holds", {"inspect": "ohinspect@acmedev"})
    ]
    assert bindings.checked == []  # check_slots did not run
    assert body["findings"] == []
    assert body["notes"] == [
        "not checked: 2 other diffs, applies or binds of yours are running their "
        "checks; bind again for its findings"
    ]
    assert not authority_mod._checking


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
    client: TestClient, bindings: _Bindings, agents: dict[str, Any], callers: Callers
) -> None:
    agents["ibmi-agent"] = _CODE_AGENT  # a code agent: only an admin binds it
    _call_as(client, callers, ADMIN)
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
        (
            OverrideRefused("order-holds uses the personal toolkit github"),
            400,
            "override_personal_toolkit",
        ),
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
        "ohinspect@acmedev; only its owner or an admin may bind it to another connection",
        "error_id": "profile_bound",
        "owner": "eve",
    }


def test_bind_allows_override_only_when_asked(
    client: TestClient, bindings: _Bindings
) -> None:
    """Each row says whether its binding allows override; binding again
    without the flag turns it off."""
    body = client.put(
        "/agents/order-holds/bindings",
        json={
            "bindings": {"inspect": "ohinspect@acmedev", "release": "x"},
            "allow_override": True,
        },
    ).json()
    assert [(r["slot"], r["allow_override"]) for r in body["bindings"]] == [
        ("inspect", True),
        ("release", True),
    ]

    body = client.put(
        "/agents/order-holds/bindings",
        json={"bindings": {"inspect": "ohinspect@acmedev"}},
    ).json()
    assert [(r["slot"], r["allow_override"]) for r in body["bindings"]] == [
        ("inspect", False),
        ("release", True),
    ]
    assert bindings.allow_override_calls == [True, False]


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
    for model in ("a:b", None):
        resp = client.put("/agents/nope/model", json={"model": model})
        assert resp.status_code == 404
        assert resp.json()["error_id"] == "agent_not_found"


def test_studio_agents_keep_their_model(
    client: TestClient, agents: dict[str, Any]
) -> None:
    agents["studio"] = StoredAgent("studio", "S", 1, {}, {}, owner="adam")
    for model in ("openai:gpt-x", None):
        resp = client.put("/agents/studio/model", json={"model": model})
        assert resp.status_code == 409
        assert resp.json()["error_id"] == "model_not_overridable"


@pytest.mark.parametrize("body", [{}, {"model": ""}, {"model": 1}])
def test_the_model_is_named_or_null(client: TestClient, body: dict) -> None:
    resp = client.put("/agents/order-holds/model", json=body)
    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"


def test_there_is_no_delete_route(
    client: TestClient, wiring: _Wiring, callers: Callers
) -> None:
    """Clearing is ``{"model": null}``: there is no ``DELETE`` route."""
    wiring.overrides["order-holds"] = "openai:gpt-x"
    assert client.delete("/agents/order-holds/model").status_code == 405
    _call_as(client, callers, ADMIN)
    assert client.delete("/agents/order-holds/model").status_code == 405
    assert wiring.overrides == {"order-holds": "openai:gpt-x"}


def test_a_null_model_clears_and_reports_what_the_agent_resolves_to(
    client: TestClient, wiring: _Wiring, agents: dict[str, Any], callers: Callers
) -> None:
    wiring.overrides["order-holds"] = "openai:gpt-x"
    resp = client.put("/agents/order-holds/model", json={"model": None})
    assert resp.json() == {"model": "anthropic:claude-x", "rule": "manifest"}
    assert wiring.overrides == {}

    code_agent = SimpleNamespace(name="IBM i", model=None)
    agents["ibmi-agent"] = [
        CodeComponent(
            obj=code_agent,  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
            carries_ibmi=True,
        )
    ]
    wiring.overrides["ibmi-agent"] = "openai:gpt-x"
    _call_as(client, callers, ADMIN)  # a code agent's default model is admin-only
    resp = client.put("/agents/ibmi-agent/model", json={"model": None})
    assert resp.json() == {"model": "anthropic:claude-code", "rule": "default"}


_CODE_AGENT = [
    CodeComponent(
        obj=SimpleNamespace(name="IBM i", model=None),  # type: ignore[arg-type]
        default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
        carries_ibmi=True,
    )
]


@pytest.mark.parametrize(
    ("agent_id", "principal", "allowed"),
    [
        # order-holds is adam's; shared has no owner; ibmi-agent is code.
        ("order-holds", ADAM, True),
        ("order-holds", EVE, False),
        ("order-holds", ADAM_SA, False),
        ("order-holds", ADMIN, True),
        ("shared", ADAM, False),
        ("shared", ADMIN, True),
        ("ibmi-agent", ADAM, False),
        ("ibmi-agent", ADMIN, True),
    ],
)
def test_only_the_owner_or_an_admin_changes_the_default_model(
    client: TestClient,
    wiring: _Wiring,
    agents: dict[str, Any],
    callers: Callers,
    agent_id: str,
    principal: Principal,
    allowed: bool,
) -> None:
    agents["shared"] = replace(MANIFEST_AGENT, id="shared", owner=None)
    agents["ibmi-agent"] = _CODE_AGENT
    _call_as(client, callers, principal, ["components:write"])
    for model in ("openai:gpt-x", None):
        resp = client.put(f"/agents/{agent_id}/model", json={"model": model})
        if allowed:
            assert resp.status_code == 200, resp.text
        else:
            assert resp.status_code == 403
            assert resp.json()["error_id"] == "not_agent_owner"
    assert wiring.overrides == {}  # set, then cleared; or never touched


@pytest.mark.parametrize(
    ("agent_id", "principal", "allowed"),
    [
        ("order-holds", ADAM, True),
        ("order-holds", EVE, False),
        ("order-holds", ADMIN, True),
        ("shared", ADAM, False),
        ("ibmi-agent", ADAM, False),
        ("ibmi-agent", ADMIN, True),
    ],
)
def test_only_the_owner_or_an_admin_binds_the_agent(
    client: TestClient,
    bindings: _Bindings,
    agents: dict[str, Any],
    callers: Callers,
    agent_id: str,
    principal: Principal,
    allowed: bool,
) -> None:
    # A binding is wiring every caller runs on: a member must not steer other
    # callers' runs of an agent they do not own onto their own connection.
    agents["shared"] = replace(MANIFEST_AGENT, id="shared", owner=None)
    agents["ibmi-agent"] = _CODE_AGENT
    bindings.slots_by_agent.setdefault(agent_id, [Slot("default", None, {})])
    _call_as(client, callers, principal, ["connections:write"])
    resp = client.put(
        f"/agents/{agent_id}/bindings", json={"bindings": {"": "mine@acmedev"}}
    )
    if allowed:
        assert resp.status_code != 403, resp.text
    else:
        assert resp.status_code == 403
        assert resp.json()["error_id"] == "not_agent_owner"
        assert bindings.bind_calls == []


def test_a_refusal_names_the_owner(
    client: TestClient, agents: dict[str, Any], callers: Callers
) -> None:
    agents["ibmi-agent"] = _CODE_AGENT
    _call_as(client, callers, EVE)
    resp = client.put("/agents/order-holds/model", json={"model": "openai:gpt-x"})
    assert resp.json() == {
        "detail": "order-holds is owned by adam: only its owner or an admin may change it",
        "error_id": "not_agent_owner",
    }
    resp = client.put("/agents/ibmi-agent/model", json={"model": "openai:gpt-x"})
    assert resp.json()["detail"] == (
        "ibmi-agent is shared (it has no owner): only an admin may change it"
    )


# ---------------------------------------------------------------------------
# runtime view
# ---------------------------------------------------------------------------


def test_runtime_view_of_a_manifest_agent(
    client: TestClient,
    bindings: _Bindings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    other = {"endpoint": "/agents/other/runs", "user_id": "adam"}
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
            "user_id": "adam",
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


@pytest.mark.parametrize(
    ("principal", "scopes", "ids"),
    [
        (ADAM, None, ["adams"]),
        (EVE, None, ["eves"]),
        # adam's account: its own, not its owner's.
        (ADAM_SA, ["agents:read"], ["accounts"]),
        (ADMIN, None, ["adams", "eves", "accounts"]),
    ],
)
def test_the_runtime_view_lists_the_callers_own_schedules(
    client: TestClient,
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
    principal: Principal,
    scopes: list[str] | None,
    ids: list[str],
) -> None:
    """Scoped as agno's ``GET /schedules`` scopes them: seeing an agent shows
    no other caller's schedule of it."""
    schedules = [
        {
            "id": schedule_id,
            "name": schedule_id,
            "cron_expr": "0 7 * * *",
            "enabled": True,
            "endpoint": "/agents/order-holds/runs",
            "user_id": owner,
        }
        for schedule_id, owner in (
            ("adams", "adam"),
            ("eves", "eve"),
            ("accounts", "sa:ci-nightly"),
        )
    ]
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules(schedules))
    _call_as(client, callers, principal, scopes)

    single = client.get("/agents/order-holds/runtime").json()
    [bulk] = [
        v for v in client.get("/agents:runtime").json() if v["id"] == "order-holds"
    ]

    assert [s["id"] for s in single["schedules"]] == ids
    assert bulk["schedules"] == single["schedules"]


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
    assert view["filesystem"] == {"company": "none", "store": None}


def _with_files(agent: StoredAgent, marker: dict[str, Any]) -> StoredAgent:
    return replace(
        agent, config={**agent.config, "dependencies": {"filesystem": marker}}
    )


def test_runtime_view_shows_a_shared_store_and_the_agents_attaching_it(
    client: TestClient,
    agents: dict[str, Any],
    drafts: set[str],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shared = {"scope": "shared", "name": "acmedev-perf", "access": "read_write"}
    agents["order-holds"] = _with_files(
        MANIFEST_AGENT, {"company": "read", "store": shared}
    )
    agents["perf-watch"] = _with_files(
        replace(MANIFEST_AGENT, id="perf-watch"),
        {"company": "none", "store": {**shared, "access": "read"}},
    )
    # eve's draft attaches it too, and adam may not see it.
    agents["eve-draft"] = _with_files(
        replace(MANIFEST_AGENT, id="eve-draft", owner="eve"),
        {"company": "none", "store": shared},
    )
    drafts.add("eve-draft")
    store = FileStore("acmedev-perf", "adam", True, NOW, NOW)
    monkeypatch.setattr(router_mod, "list_file_stores", lambda: [store])

    view = client.get("/agents/order-holds/runtime").json()

    assert view["filesystem"] == {
        "company": "read",
        "store": {
            "scope": "shared",
            "name": "acmedev-perf",
            "namespace": "shared/acmedev-perf",
            "access": "read_write",
            "owner": "adam",
            "private": True,
            "agents": [
                {"id": "order-holds", "access": "read_write"},
                {"id": "perf-watch", "access": "read"},
            ],
        },
    }

    _call_as(client, callers, ADMIN)
    view = client.get("/agents/order-holds/runtime").json()
    assert [a["id"] for a in view["filesystem"]["store"]["agents"]] == [
        "order-holds",
        "perf-watch",
        "eve-draft",
    ]


@pytest.mark.parametrize(
    ("store", "namespace"),
    [
        ({"scope": "agent", "access": "read"}, "agent/order-holds"),
        ({"scope": "user", "access": "read_write"}, "agent/order-holds/{user_id}"),
    ],
)
def test_runtime_view_shows_an_agent_or_user_store_without_reading_stores(
    client: TestClient,
    agents: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    store: dict[str, Any],
    namespace: str,
) -> None:
    agents["order-holds"] = _with_files(MANIFEST_AGENT, {"store": store})

    def unread() -> list[FileStore]:
        raise AssertionError("no shared store: the stores are not read")

    monkeypatch.setattr(router_mod, "list_file_stores", unread)

    view = client.get("/agents/order-holds/runtime").json()

    assert view["filesystem"] == {
        "company": "none",
        "store": {
            "scope": store["scope"],
            "name": None,
            "namespace": namespace,
            "access": store["access"],
            "owner": None,
            "private": None,
            "agents": None,
        },
    }


def test_a_code_agent_on_the_default_reports_the_stored_default(
    client: TestClient,
    bindings: _Bindings,
    agents: dict[str, Any],
    wiring: _Wiring,
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After ``PUT /models/default``, the view and a clear name the model the
    agent now runs, not the environment default it was built with."""
    import agents.base as base

    built = SimpleNamespace(provider="Anthropic", id="claude-env")
    setattr(built, base.ON_DEFAULT, True)
    agents["ibmi-agent"] = [
        CodeComponent(
            obj=SimpleNamespace(name="IBM i Agent", model=built),  # type: ignore[arg-type]
            default_model=built,
            carries_ibmi=True,
        )
    ]
    bindings.slots_by_agent["ibmi-agent"] = [Slot("default", None, {})]
    monkeypatch.setattr(base, "_stored_default", "anthropic:claude-stored")

    view = client.get("/agents/ibmi-agent/runtime").json()
    assert view["model"] == {"id": "anthropic:claude-stored", "rule": "default"}

    wiring.overrides["ibmi-agent"] = "openai:gpt-x"
    _call_as(client, callers, ADMIN)
    resp = client.put("/agents/ibmi-agent/model", json={"model": None})
    assert resp.json() == {"model": "anthropic:claude-stored", "rule": "default"}


@pytest.mark.parametrize(
    ("principal", "can_bind"), [(ADAM, True), (EVE, False), (ADMIN, True)]
)
def test_runtime_view_says_who_may_bind_and_whether_override_is_ignored(
    client: TestClient,
    bindings: _Bindings,
    callers: Callers,
    principal: Principal,
    can_bind: bool,
) -> None:
    """order-holds is adam's: he or an admin binds it. Its binding allows
    override, but its current version uses a personal toolkit."""
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    bindings.overridable["order-holds"] = {"inspect"}
    bindings.override_ignored.add("order-holds")
    _call_as(client, callers, principal)

    view = client.get("/agents/order-holds/runtime").json()

    assert view["can_bind"] is can_bind
    assert view["override_ignored"] is True
    assert [(p["slot"], p["allow_override"]) for p in view["profiles"]] == [
        ("inspect", True),
        ("release", False),
    ]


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


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------


def _settings(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {setting["name"]: setting for setting in view["settings"]}


def test_inspect_a_manifest_agent(
    client: TestClient, agents: dict[str, Any], wiring: _Wiring
) -> None:
    agents["order-holds"] = replace(
        MANIFEST_AGENT,
        config={
            "name": "Order Holds",
            "instructions": "Report held orders.",
            "add_history_to_context": True,
            "num_history_runs": 5,
            "search_chat_history": True,
        },
    )

    view = client.get("/agents/order-holds/inspect").json()

    assert (view["id"], view["name"], view["source"], view["version"]) == (
        "order-holds",
        "Order Holds",
        "manifest",
        4,
    )
    settings = _settings(view)
    assert settings["add_history_to_context"] == {
        "name": "add_history_to_context",
        "section": "history",
        "value": True,
        "default": False,
        "source": "manifest",
    }
    assert settings["num_history_runs"]["value"] == 5
    assert settings["search_chat_history"] == {
        "name": "search_chat_history",
        "section": "history",
        "value": True,
        "default": False,
        "source": "manifest",
    }
    assert settings["instructions"]["source"] == "manifest"
    assert (settings["markdown"]["value"], settings["markdown"]["source"]) == (
        False,
        "default",
    )
    # agno's loader default for a stored agent, not the constructor's None.
    assert settings["filesystem"]["source"] == "default"
    # The catalog holds the manifest's model hint.
    assert settings["model"]["source"] == "manifest"
    assert settings["telemetry"]["section"] == "other"
    sections = [setting["section"] for setting in view["settings"]]
    assert sections[0] == "model" and sections[-1] == "other"
    assert sections == sorted(sections, key=sections.index)  # grouped
    assert not {"id", "name", "dependencies"} & settings.keys()


def test_inspect_a_code_agent(
    client: TestClient, agents: dict[str, Any], wiring: _Wiring
) -> None:
    model = Claude(id="claude-code", api_key="sk-ant-not-shown", temperature=0.2)
    agents["ibmi-agent"] = [
        CodeComponent(
            obj=Agent(id="ibmi-agent", name="IBM i Agent", model=model, markdown=True),
            default_model=model,
            carries_ibmi=True,
        )
    ]

    resp = client.get("/agents/ibmi-agent/inspect")

    view = resp.json()
    assert (view["source"], view["version"]) == ("code", None)
    settings = _settings(view)
    assert (settings["markdown"]["value"], settings["markdown"]["source"]) == (
        True,
        "code",
    )
    # agno's computed default: 3 runs when neither history count is set.
    assert settings["num_history_runs"] == {
        "name": "num_history_runs",
        "section": "history",
        "value": 3,
        "default": 3,
        "source": "default",
    }
    assert settings["model"]["source"] == "code"
    assert settings["model"]["value"]["id"] == "claude-code"
    assert settings["model"]["value"]["temperature"] == 0.2
    assert "sk-ant-not-shown" not in resp.text

    wiring.overrides["ibmi-agent"] = "openai:gpt-x"
    settings = _settings(client.get("/agents/ibmi-agent/inspect").json())
    assert settings["model"]["source"] == "override"


@pytest.mark.parametrize("agent_id", ["nope", "ops-team"])
def test_inspect_of_no_agent_is_404(
    client: TestClient, agents: dict[str, Any], wiring: _Wiring, agent_id: str
) -> None:
    """An unknown id, or one only a code-defined team carries."""
    agents["ops-team"] = [
        CodeComponent(
            obj=Team(id="ops-team", members=[]), default_model=None, carries_ibmi=False
        )
    ]

    resp = client.get(f"/agents/{agent_id}/inspect")

    assert (resp.status_code, resp.json()["error_id"]) == (404, "agent_not_found")


def test_inspect_of_an_agent_agno_cannot_rebuild_is_422(
    client: TestClient, wiring: _Wiring, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_: Any) -> None:
        raise ComponentRehydrationError("Tool 'gone' is not in the registry")

    monkeypatch.setattr(router_mod, "build_agent", refuse)

    resp = client.get("/agents/order-holds/inspect")

    assert resp.status_code == 422
    assert resp.json()["error_id"] == "agent_not_loadable"
    assert "'gone'" in resp.json()["detail"]


def test_inspect_needs_read_on_that_agent(
    client: TestClient, callers: Callers, wiring: _Wiring, listed: None
) -> None:
    _call_as(client, callers, ADAM_SA, ["agents:order-holds:read"])

    assert client.get("/agents/order-holds/inspect").status_code == 200
    assert client.get("/agents/studio/inspect").status_code == 403


def _code_agent(name: str) -> list[CodeComponent]:
    return [
        CodeComponent(
            obj=SimpleNamespace(name=name),  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
            carries_ibmi=True,
        )
    ]


@pytest.fixture
def listed(
    served: dict[str, list[str]],
    bindings: _Bindings,
    agents: dict[str, Any],
    drafts: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A code agent both instances serve, adam's manifest agent (one slot
    bound, override allowed), eve's, a shared Studio agent with no IBM i
    tools, and adam's unpublished draft; one schedule."""
    agents["ibmi-agent"] = _code_agent("IBM i Agent")
    agents["eve-agent"] = replace(MANIFEST_AGENT, id="eve-agent", owner="eve")
    agents["studio"] = StoredAgent(
        "studio", "Studio", 1, {"description": "Built in Studio"}, {}, owner=None
    )
    agents["holds-draft"] = StoredAgent("holds-draft", "Draft", 1, {}, {}, owner="adam")
    drafts.add("holds-draft")
    for ids in served.values():
        ids.append("ibmi-agent")
    bindings.code.add("ibmi-agent")
    bindings.slots_by_agent.update(
        {
            "ibmi-agent": [Slot("default", None, {})],
            "eve-agent": SLOTS,
            "studio": [],
            "holds-draft": [],
        }
    )
    bindings.authors["eve-agent"] = "eve"
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    bindings.overridable["order-holds"] = {"inspect"}
    bindings.defaults = {"adam": MINE}
    schedule = {
        "id": "daily",
        "name": "daily",
        "cron_expr": "0 7 * * *",
        "enabled": True,
        "endpoint": "/agents/order-holds/runs",
        "user_id": "adam",
    }
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules([schedule]))


@pytest.mark.parametrize(
    ("principal", "ids"),
    [
        # Every published agent, and the caller's own draft.
        (ADAM, ["ibmi-agent", "order-holds", "eve-agent", "studio", "holds-draft"]),
        (EVE, ["ibmi-agent", "order-holds", "eve-agent", "studio"]),
        (ADMIN, ["ibmi-agent", "order-holds", "eve-agent", "studio", "holds-draft"]),
    ],
)
def test_the_bulk_view_is_each_listed_agents_single_view(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    listed: None,
    principal: Principal,
    ids: list[str],
) -> None:
    """Code agents first, then the stored agents the caller sees, each as its
    single view shows it to the caller; the bindings are read once."""
    _call_as(client, callers, principal)

    views = client.get("/agents:runtime").json()

    assert [v["id"] for v in views] == ids
    assert bindings.batches == [ids]
    assert views == [client.get(f"/agents/{a}/runtime").json() for a in ids]


def test_the_bulk_view_is_per_caller(
    client: TestClient, callers: Callers, listed: None
) -> None:
    """adam's default runs the code agent and his agent's unbound slot; he
    binds his own agent, an admin binds any, and schedules are per agent."""
    by_id = {v["id"]: v for v in client.get("/agents:runtime").json()}

    code, mine, studio = by_id["ibmi-agent"], by_id["order-holds"], by_id["studio"]
    assert code["source"] == "code"
    assert code["profiles"][0]["effective"]["via"] == "default"
    assert (code["runnable"], code["schedulable"], code["can_bind"]) == (
        True,
        False,
        False,
    )
    assert [
        (p["slot"], p["allow_override"], p["effective"]["via"])
        for p in mine["profiles"]
    ] == [("inspect", True, "binding"), ("release", False, "default")]
    assert mine["unbound"] == ["release"]
    assert mine["bind_command"] == "ixora agents bind order-holds release=<connection>"
    assert (mine["runnable"], mine["can_bind"]) == (True, True)
    assert mine["model"] == {"id": "anthropic:claude-x", "rule": "manifest"}
    assert [s["id"] for s in mine["schedules"]] == ["daily"]
    assert (studio["source"], studio["profiles"], studio["runnable"]) == (
        "stored",
        [],
        True,
    )
    assert studio["schedules"] == []
    assert (studio["description"], code["description"]) == ("Built in Studio", None)

    _call_as(client, callers, ADMIN)  # no default connection
    by_id = {v["id"]: v for v in client.get("/agents:runtime").json()}
    assert all(v["can_bind"] for v in by_id.values())
    assert by_id["ibmi-agent"]["profiles"][0]["effective"] is None
    assert by_id["eve-agent"]["runnable"] is False


def test_the_bulk_view_lists_the_code_agents_its_instance_serves(
    client: TestClient,
    served: dict[str, list[str]],
    agents: dict[str, Any],
    bindings: _Bindings,
) -> None:
    agents["other"] = _code_agent("Other")
    bindings.slots_by_agent["other"] = []
    served["/full"].append("other")
    assert [v["id"] for v in client.get("/agents:runtime").json()] == ["order-holds"]
    assert [v["id"] for v in client.get("/full/agents:runtime").json()] == [
        "other",
        "order-holds",
    ]


@pytest.mark.parametrize(
    ("scopes", "ids"),
    [
        (["agents:studio:read"], ["studio"]),
        (["agents:studio:read", "agents:ibmi-agent:run"], ["studio"]),
        (["agents:studio:read", "agents:ibmi-agent:read"], ["ibmi-agent", "studio"]),
        (["agents:*:read"], ["ibmi-agent", "order-holds", "eve-agent", "studio"]),
        (["agents:read"], ["ibmi-agent", "order-holds", "eve-agent", "studio"]),
        # adam's published agent: his account reads it.
        (["agents:order-holds:read"], ["order-holds"]),
        # adam's draft is his alone, not his account's (sa:ci-nightly).
        (["agents:holds-draft:read"], []),
    ],
)
def test_the_bulk_view_lists_the_agents_an_account_may_read(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    listed: None,
    scopes: list[str],
    ids: list[str],
) -> None:
    """As agno's ``GET /agents``: a per-agent read scope lists that agent,
    the global or wildcard one every agent the account sees (the code agent,
    the published ones and the shared one)."""
    _call_as(client, callers, ADAM_SA, scopes)

    views = client.get("/agents:runtime")

    assert views.status_code == 200, views.text
    assert [v["id"] for v in views.json()] == ids
    assert bindings.batches == [ids]
    assert [v["id"] for v in client.get("/full/agents:runtime").json()] == ids


def test_the_bulk_view_lists_the_agents_a_role_may_read(
    client: TestClient,
    callers: Callers,
    roles: Authorization,
    listed: None,
) -> None:
    """A member whose role grants read on one agent, not ``agents:read``."""
    roles.set_role_scopes(
        role_slug("studio-users"),
        ["agents:studio:read", "agents:studio:run"],
        name="studio-users",
    )
    _call_as(client, callers, DEVUSER)

    views = client.get("/agents:runtime")

    assert views.status_code == 200, views.text
    assert [v["id"] for v in views.json()] == ["studio"]
    assert client.get("/agents/studio/runtime").status_code == 200


@pytest.mark.parametrize(
    "scopes",
    [["sessions:read"], ["teams:read"], ["agents:order-holds:run"]],
)
def test_the_bulk_view_refuses_an_account_that_reads_no_agent(
    client: TestClient, callers: Callers, listed: None, scopes: list[str]
) -> None:
    _call_as(client, callers, ADAM_SA, scopes)

    refused = client.get("/agents:runtime")

    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )


def test_the_bulk_view_refuses_a_role_that_reads_no_agent(
    client: TestClient, callers: Callers, roles: Authorization, listed: None
) -> None:
    roles.set_role_scopes(
        role_slug("studio-users"), ["teams:read"], name="studio-users"
    )
    _call_as(client, callers, DEVUSER)

    refused = client.get("/agents:runtime")

    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )


@pytest.mark.parametrize(
    ("principal", "scopes", "found"),
    [
        (ADAM, None, True),
        (ADMIN, None, True),
        (EVE, None, False),
        # adam's own account: the draft is adam's, not sa:ci-nightly's.
        (ADAM_SA, ["agents:read", "connections:write", "components:write"], False),
    ],
)
def test_a_draft_is_its_owners_on_every_single_agent_route(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    wiring: _Wiring,
    listed: None,
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """As on agno's routes: another caller's draft is not found, read or
    changed, and nothing is bound or set on it."""
    bindings.slots_by_agent["holds-draft"] = [Slot("default", None, {})]
    _call_as(client, callers, principal, scopes)

    responses = [
        client.get("/agents/holds-draft/runtime"),
        client.get("/agents/holds-draft/bindings"),
        client.get("/agents/holds-draft/inspect"),
        client.put(
            "/agents/holds-draft/bindings", json={"bindings": {"": "mine@acmedev"}}
        ),
        client.put("/agents/holds-draft/model", json={"model": "anthropic:claude-x"}),
    ]

    if found:
        assert [r.status_code for r in responses[:3]] == [200, 200, 200]
        assert all(r.status_code != 404 for r in responses), responses[-1].text
    else:
        assert [(r.status_code, r.json()["error_id"]) for r in responses] == [
            (404, "agent_not_found")
        ] * 5
        assert (bindings.bind_calls, wiring.overrides) == ([], {})


def test_routes_need_a_principal(
    bindings: _Bindings, wiring: _Wiring, agents: dict[str, Any]
) -> None:
    app = FastAPI()
    app.include_router(router_mod.runtime_router)
    resp = TestClient(app).get("/agents/order-holds/runtime")
    assert resp.status_code == 401
    assert TestClient(app).get("/agents:runtime").status_code == 401
    assert TestClient(app).get("/agents/order-holds/inspect").status_code == 401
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
    client: TestClient, bindings: _Bindings, callers: Callers
) -> None:
    _call_as(client, callers, EVE)
    bindings.defaults["eve"] = replace(MINE, owner="eve")
    resp = client.post("/agents/order-holds/runs")
    assert resp.status_code == 409
    assert resp.json()["detail"] == (
        "order-holds is not runnable: 2 profiles unbound (inspect, release). "
        "Your default connection runs only the agents you applied and those "
        f"shipped with the instance. Run: {BIND_BOTH} (a binding applies to "
        "every user of this instance)"
    )


@pytest.mark.parametrize(
    ("principal", "scopes", "found"),
    [
        (ADAM, None, True),
        (ADMIN, None, True),
        (EVE, None, False),
        # adam's own account: the draft is adam's, not sa:ci-nightly's.
        (ADAM_SA, ["agents:run"], False),
    ],
)
def test_the_guard_finds_only_a_draft_the_caller_may_see(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """The guard reads the agent with the caller's scoped user id, as agno's
    run route does: another caller's draft passes to agno (which answers 404)
    rather than a 409 that names its slots."""
    bindings.slots_by_agent["holds-draft"] = [Slot("default", None, {})]
    bindings.drafts["holds-draft"] = "adam"
    _call_as(client, callers, principal, scopes)

    resp = client.post("/agents/holds-draft/runs", data={"message": "hi"})

    if found:
        assert (resp.status_code, resp.json()["error_id"]) == (409, "profile_unbound")
    else:
        assert resp.json() == {"ran": "holds-draft"}


def test_scheduled_runs_need_every_slot_bound(
    client: TestClient, bindings: _Bindings, callers: Callers
) -> None:
    """The schedule's owner has a default that covers the agent; not enough."""
    _call_as(client, callers, SCHEDULER_PRINCIPAL)
    bindings.defaults["adam"] = MINE
    bindings.bound["order-holds"] = {"inspect": INSPECT}
    resp = client.post("/agents/order-holds/runs")
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": (
            "Run refused: order-holds has 1 profile unbound (release), and "
            "scheduled and Company runs use bindings only, never a default "
            "connection. "
            "Run: ixora agents bind order-holds release=<connection>"
        ),
        "error_id": "bindings_required",
        "unbound": ["release"],
        "bind_command": "ixora agents bind order-holds release=<connection>",
    }
    bindings.bound["order-holds"]["release"] = INSPECT
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}


@pytest.fixture
def builtin(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Whether ibmi-agent is applied with an ibmi source ``system``:
    ``row`` set to its source row, or None (``connection_required``)."""
    import sources.service as sources_mod
    from runtime.agents import ConnectionRequired

    state: dict[str, Any] = {"row": None}

    def builtin_connection() -> Any:
        if state["row"] is None:
            raise ConnectionRequired()
        return state["row"]

    monkeypatch.setattr(sources_mod, "builtin_connection", builtin_connection)
    return state


def test_a_code_team_runs_only_once_ibmi_agent_is_applied(
    client: TestClient,
    callers: Callers,
    runners: dict[tuple[str, str], list[str]],
    builtin: dict[str, Any],
) -> None:
    """The built-in team runs on source system of the applied ibmi-agent:
    with none, every run is 409 connection_required, scheduled or not; with
    one, no binding is asked for."""
    runners[("teams", "ibmi-team")] = ["ibmi-team", "ibm-i-agent"]
    for principal in (ADAM, SCHEDULER_PRINCIPAL):
        _call_as(client, callers, principal)
        resp = client.post("/teams/ibmi-team/runs", data={"message": "hello"})
        assert (resp.status_code, resp.json()["error_id"]) == (
            409,
            "connection_required",
        )
        assert "ixora agents apply --catalog ibmi-agent" in resp.json()["detail"]
    builtin["row"] = SimpleNamespace(connection_id=uuid4(), access="read_only")
    for principal in (ADAM, SCHEDULER_PRINCIPAL):
        _call_as(client, callers, principal)
        resp = client.post("/teams/ibmi-team/runs", data={"message": "hello"})
        assert resp.json() == {"ran": "ibmi-team"}


def test_a_single_slot_agent_is_told_to_bind_without_a_slot_name(
    client: TestClient, bindings: _Bindings
) -> None:
    bindings.slots_by_agent["holds-one"] = [Slot("default", None, {})]
    resp = client.post("/full/agents/holds-one/runs")  # under a mount prefix
    assert resp.status_code == 409
    assert resp.json()["bind_command"] == "ixora agents bind holds-one <connection>"


def test_a_version_pinned_run_is_left_to_its_tool_calls(
    client: TestClient, bindings: _Bindings, callers: Callers
) -> None:
    """The current version is adam's; eve pins one she applied. That version's
    author decides at each tool call, so the guard lets it through."""
    _call_as(client, callers, EVE)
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
    _call_as(client, callers, SCHEDULER_PRINCIPAL)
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
# per-run model
# ---------------------------------------------------------------------------


@pytest.fixture
def catalog(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The instance catalog: model id → what building it gives (an exception
    is raised)."""
    models: dict[str, Any] = {}

    def build(model_id: str) -> Any:
        if isinstance(built := models[model_id], Exception):
            raise built
        return built

    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(models))
    monkeypatch.setattr(models_mod, "build_model", build)
    return models


def test_a_run_picks_a_catalog_model_and_agno_never_sees_the_field(
    client: TestClient,
    bindings: _Bindings,
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    haiku = catalog["anthropic:claude-haiku"] = SimpleNamespace(id="claude-haiku")
    run = "/agents/order-holds/runs"

    resp = client.post(run, data={"message": "hi", "model": "anthropic:claude-haiku"})
    assert resp.json() == {"ran": "order-holds"}
    resp = client.post(
        run,
        data={"message": "hi", "model": "anthropic:claude-haiku", "stream": "false"},
        files={"files": ("a.txt", b"x", "text/plain")},
    )
    assert resp.json() == {"ran": "order-holds"}
    assert received == [
        ({"message": "hi"}, ("order-holds", haiku)),
        (
            {"message": "hi", "stream": "false", "files": "a.txt"},
            ("order-holds", haiku),
        ),
    ]


def test_a_run_without_a_model_keeps_the_agents(
    client: TestClient,
    bindings: _Bindings,
    received: list[tuple[dict[str, Any], Any]],
) -> None:
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    client.post("/agents/order-holds/runs", data={"message": "hi"})
    client.post("/agents/order-holds/runs", data={"message": "hi", "model": ""})
    assert received == [({"message": "hi"}, None)] * 2


@pytest.mark.parametrize(
    ("model", "error_id"),
    [
        ("openai:gpt-x", "model_not_in_catalog"),
        ("anthropic:no-key", "model_unavailable"),
    ],
)
def test_a_run_model_outside_the_catalog_is_refused(
    client: TestClient,
    bindings: _Bindings,
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
    model: str,
    error_id: str,
) -> None:
    catalog["anthropic:claude-haiku"] = SimpleNamespace(id="claude-haiku")
    catalog["anthropic:no-key"] = RuntimeError("ANTHROPIC_API_KEY is not set")
    # Refused before the binding check would answer.
    resp = client.post(
        "/agents/order-holds/runs", data={"message": "hi", "model": model}
    )
    assert resp.status_code == 400
    assert resp.json()["error_id"] == error_id
    assert received == []
    if error_id == "model_not_in_catalog":
        assert resp.json()["detail"] == (
            "Model 'openai:gpt-x' is not in this instance's catalog. An admin can "
            "add it with 'ixora models add openai:gpt-x', or choose one of: "
            "anthropic:claude-haiku, anthropic:no-key"
        )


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
            "release), and scheduled and Company runs use bindings only, never "
            f"a default connection. Run: {BIND_BOTH}"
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
    stored_schedules.append(
        {"id": "s1", "endpoint": "/sessions", "method": "POST", "user_id": "adam"}
    )
    resp = client.patch("/schedules/s1", json=body)
    assert resp.status_code == 200
    assert resp.json() == {"received": body}


def test_repointing_a_schedule_at_an_unbound_agent_is_refused(
    client: TestClient, stored_schedules: list[dict[str, Any]]
) -> None:
    stored_schedules.append(
        {"id": "s1", "endpoint": "/sessions", "method": "POST", "user_id": "adam"}
    )
    resp = client.patch("/schedules/s1", json={"endpoint": "/agents/order-holds/runs"})
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "bindings_required"


def test_an_update_is_checked_against_the_schedule_it_leaves(
    client: TestClient, stored_schedules: list[dict[str, Any]]
) -> None:
    """A method-only PATCH that makes a GET schedule POST to an agent's runs,
    or an endpoint-only PATCH on a POST schedule, runs the agent."""
    stored_schedules.append(
        {
            "id": "s1",
            "endpoint": "/agents/order-holds/runs",
            "method": "GET",
            "user_id": "adam",
        }
    )
    stored_schedules.append(
        {"id": "s2", "endpoint": "/sessions", "method": "GET", "user_id": "adam"}
    )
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
    ("principal", "scopes", "found"),
    [
        (ADAM, None, True),
        (ADMIN, None, True),
        (EVE, None, False),
        # adam's own account: the draft and the schedule are adam's.
        (ADAM_SA, ["schedules:write"], False),
    ],
)
def test_the_schedule_guard_finds_only_what_the_caller_may_see(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    stored_schedules: list[dict[str, Any]],
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """The guard reads the agent and the stored schedule with the caller's
    scoped user id, as agno's schedule routes do: another caller's draft or
    schedule passes to agno rather than a 409 that names its slots."""
    bindings.slots_by_agent["holds-draft"] = [Slot("default", None, {})]
    bindings.drafts["holds-draft"] = "adam"
    stored_schedules.append(
        {
            "id": "s1",
            "endpoint": "/agents/order-holds/runs",
            "method": "GET",
            "user_id": "adam",
        }
    )
    _call_as(client, callers, principal, scopes)

    for resp in (
        client.post("/schedules", json=_schedule("/agents/holds-draft/runs")),
        client.patch("/schedules/s1", json={"method": "POST"}),
    ):
        if found:
            assert (resp.status_code, resp.json()["error_id"]) == (
                409,
                "bindings_required",
            )
        else:
            assert resp.status_code == 200
            assert "received" in resp.json()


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


def test_team_and_workflow_schedules_need_ibmi_agent_applied(
    client: TestClient,
    runners: dict[tuple[str, str], list[str]],
    builtin: dict[str, Any],
) -> None:
    runners[("teams", "ibmi-team")] = ["ibmi-team"]
    runners[("workflows", "no-ibmi")] = []

    resp = client.post("/schedules", json=_schedule("/teams/ibmi-team/runs"))
    assert (resp.status_code, resp.json()["error_id"]) == (409, "connection_required")
    # No IBM i agents, or a stored team (members known only when it runs).
    for endpoint in ("/workflows/no-ibmi/runs", "/teams/stored-team/runs"):
        assert client.post("/schedules", json=_schedule(endpoint)).status_code == 200
    builtin["row"] = SimpleNamespace(connection_id=uuid4(), access="read_only")
    resp = client.post("/schedules", json=_schedule("/teams/ibmi-team/runs"))
    assert resp.status_code == 200


def test_any_runner_picks_a_run_model(
    client: TestClient,
    callers: Callers,
    bindings: _Bindings,
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
) -> None:
    """eve holds ``agents:run``, not ownership: the model is hers for the run."""
    _call_as(client, callers, EVE)
    bindings.bound["order-holds"] = {"inspect": INSPECT, "release": INSPECT}
    haiku = catalog["anthropic:claude-haiku"] = SimpleNamespace(id="claude-haiku")
    resp = client.post(
        "/agents/order-holds/runs",
        data={"message": "hi", "model": "anthropic:claude-haiku"},
    )
    assert resp.json() == {"ran": "order-holds"}
    assert received == [({"message": "hi"}, ("order-holds", haiku))]


# ---------------------------------------------------------------------------
# approval mode
# ---------------------------------------------------------------------------


def test_put_approval_mode_sets_and_clears_an_agents_mode(
    client: TestClient, approval_modes: FakeApprovals
) -> None:
    resp = client.put("/agents/order-holds/approval-mode", json={"mode": "bypass"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"mode": "bypass", "rule": "override"}
    assert approval_modes.modes == {"order-holds": "bypass"}

    approval_modes.stored_default = "bypass"
    resp = client.put("/agents/order-holds/approval-mode", json={"mode": "confirm"})
    assert resp.json() == {"mode": "confirm", "rule": "override"}

    resp = client.put("/agents/order-holds/approval-mode", json={"mode": None})
    assert resp.json() == {"mode": "bypass", "rule": "default"}
    assert approval_modes.modes == {}


def test_a_studio_agent_takes_an_approval_mode(
    client: TestClient, agents: dict[str, Any], approval_modes: FakeApprovals
) -> None:
    """Unlike its model, the approval mode is wiring, not definition."""
    agents["studio"] = StoredAgent("studio", "S", 1, {}, {}, owner="adam")
    resp = client.put("/agents/studio/approval-mode", json={"mode": "bypass"})
    assert resp.json() == {"mode": "bypass", "rule": "override"}


def test_approval_mode_of_an_unknown_agent_or_anothers_draft_is_404(
    client: TestClient,
    agents: dict[str, Any],
    drafts: set[str],
    approval_modes: FakeApprovals,
) -> None:
    agents["eve-draft"] = StoredAgent("eve-draft", "D", 1, {}, {}, owner="eve")
    drafts.add("eve-draft")
    for agent_id in ("nope", "eve-draft"):
        for mode in ("bypass", None):
            resp = client.put(f"/agents/{agent_id}/approval-mode", json={"mode": mode})
            assert resp.status_code == 404
            assert resp.json()["error_id"] == "agent_not_found"
    assert approval_modes.modes == {}


@pytest.mark.parametrize(
    "body", [{}, {"mode": "auto"}, {"mode": 1}, {"mode": "bypass", "agent": "x"}]
)
def test_the_approval_mode_is_known_or_null(client: TestClient, body: dict) -> None:
    resp = client.put("/agents/order-holds/approval-mode", json=body)
    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"


@pytest.mark.parametrize(
    ("agent_id", "principal", "allowed"),
    [
        ("order-holds", ADAM, True),
        ("order-holds", EVE, False),
        ("order-holds", ADAM_SA, False),
        ("order-holds", ADMIN, True),
        ("shared", ADAM, False),
        ("shared", ADMIN, True),
        ("ibmi-agent", ADAM, False),
        ("ibmi-agent", ADMIN, True),
    ],
)
def test_only_the_owner_or_an_admin_changes_the_approval_mode(
    client: TestClient,
    agents: dict[str, Any],
    callers: Callers,
    approval_modes: FakeApprovals,
    agent_id: str,
    principal: Principal,
    allowed: bool,
) -> None:
    agents["shared"] = replace(MANIFEST_AGENT, id="shared", owner=None)
    agents["ibmi-agent"] = _CODE_AGENT
    _call_as(client, callers, principal, ["components:write"])
    resp = client.put(f"/agents/{agent_id}/approval-mode", json={"mode": "bypass"})
    if allowed:
        assert resp.status_code == 200, resp.text
        assert approval_modes.modes == {agent_id: "bypass"}
    else:
        assert resp.status_code == 403
        assert resp.json()["error_id"] == "not_agent_owner"
        assert approval_modes.modes == {}


def test_setting_an_agents_approval_mode_needs_components_write(
    client: TestClient, callers: Callers, approval_modes: FakeApprovals
) -> None:
    _call_as(client, callers, ADAM_SA, ["agents:read"])
    resp = client.put("/agents/order-holds/approval-mode", json={"mode": "bypass"})
    assert resp.status_code == 403
    assert approval_modes.modes == {}


def test_the_runtime_view_shows_the_approval_mode(
    client: TestClient,
    callers: Callers,
    listed: None,
    approval_modes: FakeApprovals,
) -> None:
    approval_modes.stored_default = "bypass"
    approval_modes.modes["order-holds"] = "confirm"

    view = client.get("/agents/order-holds/runtime").json()
    assert view["approval"] == {"mode": "confirm", "rule": "override"}
    views = {v["id"]: v["approval"] for v in client.get("/agents:runtime").json()}
    assert views["order-holds"] == {"mode": "confirm", "rule": "override"}
    assert views["ibmi-agent"] == {"mode": "bypass", "rule": "default"}
    assert views["studio"] == {"mode": "bypass", "rule": "default"}


def test_the_default_approval_mode_is_read_by_members_and_set_by_admins(
    client: TestClient, callers: Callers, approval_modes: FakeApprovals
) -> None:
    assert client.get("/approval-mode").json() == {
        "mode": "confirm",
        "source": "builtin",
    }
    for method, body in (("PUT", {"mode": "bypass"}), ("DELETE", None)):
        refused = client.request(method, "/approval-mode", json=body)
        assert refused.status_code == 403, refused.text
    assert approval_modes.stored_default is None

    _call_as(client, callers, ADMIN)
    resp = client.put("/approval-mode", json={"mode": "bypass"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"mode": "bypass", "source": "api", "previous": "confirm"}
    _call_as(client, callers, ADAM)
    assert client.get("/approval-mode").json() == {"mode": "bypass", "source": "api"}

    _call_as(client, callers, ADMIN)
    assert client.delete("/approval-mode").status_code == 204
    assert approval_modes.stored_default is None
    assert client.get("/approval-mode").json()["source"] == "builtin"


@pytest.mark.parametrize("body", [{}, {"mode": None}, {"mode": "auto"}])
def test_the_default_approval_mode_is_a_known_mode(
    client: TestClient, callers: Callers, body: dict
) -> None:
    _call_as(client, callers, ADMIN)
    resp = client.put("/approval-mode", json=body)
    assert resp.status_code == 422


def test_approval_mode_of_a_team_is_404(
    client: TestClient, agents: dict[str, Any], approval_modes: FakeApprovals
) -> None:
    """The mode applies to agents; a team leader's tools are not covered."""
    agents["ops-team"] = [
        CodeComponent(
            obj=Team(id="ops-team", members=[]), default_model=None, carries_ibmi=False
        )
    ]
    resp = client.put("/agents/ops-team/approval-mode", json={"mode": "bypass"})
    assert (resp.status_code, resp.json()["error_id"]) == (404, "agent_not_found")
    assert approval_modes.modes == {}


def test_a_team_member_copy_shows_its_agents_mode_and_takes_none(
    client: TestClient,
    agents: dict[str, Any],
    bindings: _Bindings,
    approval_modes: FakeApprovals,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ibmi-team's ``ibm-i-agent`` runs with ``ibmi-agent``'s mode."""
    import runtime.agents as agents_mod

    monkeypatch.setattr(agents_mod, "_team_member_of", {"ibm-i-agent": "ibmi-agent"})
    agents["ibm-i-agent"] = [
        CodeComponent(
            obj=Agent(id="ibm-i-agent"), default_model=None, carries_ibmi=False
        )
    ]
    bindings.slots_by_agent["ibm-i-agent"] = []
    approval_modes.modes["ibmi-agent"] = "bypass"

    resp = client.put("/agents/ibm-i-agent/approval-mode", json={"mode": "confirm"})
    assert (resp.status_code, resp.json()["error_id"]) == (404, "agent_not_found")
    assert approval_modes.modes == {"ibmi-agent": "bypass"}
    assert client.get("/agents/ibm-i-agent/runtime").json()["approval"] == {
        "mode": "bypass",
        "rule": "override",
    }


def test_an_owners_bypass_applies_to_the_owners_runs_only(
    client: TestClient,
    callers: Callers,
    listed: None,
    approval_modes: FakeApprovals,
) -> None:
    """An owner who is not an admin cannot remove the pause from another
    person's runs; an admin's setting applies to everyone."""
    _call_as(client, callers, ADAM, ["components:write"])
    resp = client.put("/agents/order-holds/approval-mode", json={"mode": "bypass"})
    assert resp.json() == {"mode": "bypass", "rule": "override"}
    assert approval_modes.only_for == {"order-holds": "adam"}
    assert client.get("/agents/order-holds/runtime").json()["approval"] == {
        "mode": "bypass",
        "rule": "override",
    }

    _call_as(client, callers, EVE)
    assert client.get("/agents/order-holds/runtime").json()["approval"] == {
        "mode": "confirm",
        "rule": "default",
    }

    # The owner's confirm applies to everyone.
    _call_as(client, callers, ADAM, ["components:write"])
    client.put("/agents/order-holds/approval-mode", json={"mode": "confirm"})
    assert approval_modes.only_for == {}

    _call_as(client, callers, ADMIN)
    client.put("/agents/order-holds/approval-mode", json={"mode": "bypass"})
    assert approval_modes.only_for == {}
    _call_as(client, callers, EVE)
    assert client.get("/agents/order-holds/runtime").json()["approval"] == {
        "mode": "bypass",
        "rule": "override",
    }


# ---------------------------------------------------------------------------
# A Studio agent with IBM i tools must be converted to an ixora/v3 manifest
# ---------------------------------------------------------------------------


def test_a_studio_ibmi_agent_is_refused_at_run_schedule_and_continue(
    client: TestClient, agents: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored agent with the IBM i toolkit that no manifest defines has no
    connection: every way to run it is 409 agent_needs_conversion."""
    studio = StoredAgent(
        id="studio-ibmi",
        name="Studio IBM i",
        version=1,
        config={"tools": [{"name": "validate_and_run_sql", "toolkit": "ibmi"}]},
        ixora={},
        owner="adam",
    )
    agents["studio-ibmi"] = studio
    monkeypatch.setattr(
        guard_mod,
        "stored_agent",
        lambda agent_id, user_id=None: (
            agents.get(agent_id)
            if isinstance(agents.get(agent_id), StoredAgent)
            else None
        ),
    )
    for resp in (
        client.post("/agents/studio-ibmi/runs", data={"message": "hi"}),
        client.post("/agents/studio-ibmi/runs/r1/continue"),
        client.post("/schedules", json=_schedule("/agents/studio-ibmi/runs")),
    ):
        assert resp.status_code == 409, resp.text
        assert resp.json()["error_id"] == "agent_needs_conversion"
        assert resp.json()["agent"] == "studio-ibmi"
        assert "ixora/v3 manifest" in resp.json()["detail"]
    # A manifest agent with IBM i tools is not refused for conversion.
    assert client.post("/agents/order-holds/runs/r1/continue").status_code == 200
