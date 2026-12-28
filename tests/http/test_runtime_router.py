"""``/agents/{id}/model|runtime|inspect`` and the run and schedule guard, over
HTTP.

Requests authenticate as in token mode (the ``callers`` fixture): an access
JWT, a service-account token or the scheduler's internal token, through
agno's ``AuthMiddleware`` and ixora's caller middleware, with user isolation
on. ``/full/...`` reaches a second app mounted under a path prefix, each with
its own auth and run guard.

The services behind the routes are faked: the stored connections a manifest
agent's sources name (``conns``), its source views, and agno's components.
"""

from __future__ import annotations

import json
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

import db.session as db_session
import runtime.agents as agents_mod
import runtime.guard as guard_mod
import runtime.models as models_mod
import runtime.router as router_mod
import toolbox.runtime as toolbox_runtime
from auth.principals import SCHEDULER_PRINCIPAL, Principal
from auth.roles import role_slug
from connections.service import Connection
from filesystems.stores import FileStore
from runtime.agents import CodeComponent, StoredAgent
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
)
_MANIFEST_STAMP = {
    "manifest": "ixora/v3",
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
        # Both ibmi sources run on adam's connection INSPECT.
        "dependencies": {
            "sources": {
                source: {
                    "type": "ibmi",
                    "connection": str(INSPECT.id),
                    "inline": False,
                    "access": "read_only",
                }
                for source in ("inspect", "release")
            },
            "ibmi_tool_sources": {},
        },
    },
    ixora=_MANIFEST_STAMP,
    owner="adam",
)
# Applied as an ixora/v2 manifest: it no longer runs.
_V2_STAMP = {**_MANIFEST_STAMP, "manifest": "ixora/v2"}
V2_AGENT = StoredAgent(
    id="old-holds",
    name="Old Holds",
    version=2,
    config={"metadata": {"ixora": _V2_STAMP}},
    ixora=_V2_STAMP,
    owner="adam",
)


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

    def get_config(self, component_id: str, version: int | None = None) -> None:
        return None


@pytest.fixture
def conns(monkeypatch: pytest.MonkeyPatch) -> dict[UUID, Connection]:
    """The stored connections by id: INSPECT unless a test takes it away.
    The source views read nothing."""
    import connections.service as connections_mod

    rows: dict[UUID, Connection] = {INSPECT.id: INSPECT}
    fake = SimpleNamespace(
        by_ids=lambda ids: {i: rows[i] for i in ids if i in rows},
    )
    monkeypatch.setattr(connections_mod, "get_connections_service", lambda: fake)
    monkeypatch.setattr(
        router_mod,
        "get_sources_service",
        lambda: SimpleNamespace(views_of=lambda configs, principal: {}),
    )
    return rows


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

    def stored_components(user_id: str | None, exclude: Any) -> dict[str, Any]:
        return {
            a: {"component_id": a}
            for a, v in registry.items()
            if isinstance(v, StoredAgent) and a not in exclude and visible(v, user_id)
        }

    def file_markers(user_id: str | None) -> list[tuple[str, dict[str, Any]]]:
        return [(a, registry[a].config) for a in stored_components(user_id, ())]

    def stored_agent(agent_id: str, user_id: str | None = None) -> StoredAgent | None:
        agent = registry.get(agent_id)
        if isinstance(agent, StoredAgent) and visible(agent, user_id):
            return agent
        return None

    monkeypatch.setattr(router_mod, "stored_components", stored_components)
    monkeypatch.setattr(
        router_mod,
        "stored_agents",
        lambda components: [registry[a] for a in components],
    )
    monkeypatch.setattr(router_mod, "file_markers", file_markers)

    def code_components(agent_id: str) -> list[Any]:
        found = registry.get(agent_id)
        return found if isinstance(found, list) else []

    # The view, the guard and the Toolbox refusal judge what agno serves
    # through the real served_components, on these code components.
    for module in (router_mod, agents_mod):
        monkeypatch.setattr(module, "code_components", code_components)
    monkeypatch.setattr(router_mod, "stored_agent", stored_agent)
    # The guard and the Toolbox refusal read the agent that runs too.
    monkeypatch.setattr(guard_mod, "stored_agent", stored_agent)
    monkeypatch.setattr(agents_mod, "stored_agent", stored_agent)
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: _Schedules([]))
    monkeypatch.setattr(db_session, "get_postgres_db", lambda: _Schedules([]))
    monkeypatch.setattr(toolbox_runtime, "stamped_version", lambda *_: None)
    return registry


@pytest.fixture
def received() -> list[tuple[dict[str, Any], Any]]:
    """What each run reached agno with: its form fields and the run model."""
    return []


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
    conns: dict[UUID, Connection],
    wiring: _Wiring,
    agents: dict[str, Any],
    callers: Callers,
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
    agents["code-agent"] = [
        CodeComponent(
            obj=code_agent,  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
        )
    ]
    wiring.overrides["code-agent"] = "openai:gpt-x"
    _call_as(client, callers, ADMIN)  # a code agent's default model is admin-only
    resp = client.put("/agents/code-agent/model", json={"model": None})
    assert resp.json() == {"model": "anthropic:claude-code", "rule": "default"}


_CODE_AGENT = [
    CodeComponent(
        obj=SimpleNamespace(name="IBM i", model=None),  # type: ignore[arg-type]
        default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
    )
]


@pytest.mark.parametrize(
    ("agent_id", "principal", "allowed"),
    [
        # order-holds is adam's; shared has no owner; code-agent is code.
        ("order-holds", ADAM, True),
        ("order-holds", EVE, False),
        ("order-holds", ADAM_SA, False),
        ("order-holds", ADMIN, True),
        ("shared", ADAM, False),
        ("shared", ADMIN, True),
        ("code-agent", ADAM, False),
        ("code-agent", ADMIN, True),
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
    agents["code-agent"] = _CODE_AGENT
    _call_as(client, callers, principal, ["components:write"])
    for model in ("openai:gpt-x", None):
        resp = client.put(f"/agents/{agent_id}/model", json={"model": model})
        if allowed:
            assert resp.status_code == 200, resp.text
        else:
            assert resp.status_code == 403
            assert resp.json()["error_id"] == "not_agent_owner"
    assert wiring.overrides == {}  # set, then cleared; or never touched


def test_a_stored_agents_owner_may_not_change_a_code_member_that_shares_its_id(
    client: TestClient,
    callers: Callers,
    approval_modes: FakeApprovals,
    wiring: _Wiring,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The model and approval mode are kept by id, so they reach a code team
    member with the agent's id as well: only an admin sets them, even though
    agno serves adam's stored agent at ``/agents/order-holds``."""
    from agno.agent import Agent

    member = [CodeComponent(obj=Agent(id="order-holds"), default_model=None)]
    monkeypatch.setattr(
        router_mod,
        "code_components",
        lambda agent_id: list(member) if agent_id == "order-holds" else [],
    )
    _call_as(client, callers, ADAM, ["components:write"])
    for path, body in (
        ("model", {"model": "openai:gpt-x"}),
        ("approval-mode", {"mode": "bypass"}),
    ):
        resp = client.put(f"/agents/order-holds/{path}", json=body)
        assert (resp.status_code, resp.json()["error_id"]) == (403, "not_agent_owner")
    assert (wiring.overrides, approval_modes.modes) == ({}, {})


def test_a_refusal_names_the_owner(
    client: TestClient, agents: dict[str, Any], callers: Callers
) -> None:
    agents["code-agent"] = _CODE_AGENT
    _call_as(client, callers, EVE)
    resp = client.put("/agents/order-holds/model", json={"model": "openai:gpt-x"})
    assert resp.json() == {
        "detail": "order-holds is owned by adam: only its owner or an admin may change it",
        "error_id": "not_agent_owner",
    }
    resp = client.put("/agents/code-agent/model", json={"model": "openai:gpt-x"})
    assert resp.json()["detail"] == (
        "code-agent is shared (it has no owner): only an admin may change it"
    )


# ---------------------------------------------------------------------------
# runtime view
# ---------------------------------------------------------------------------


def test_runtime_view_of_a_manifest_agent(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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
    # Its sources' connection exists and its owner is enabled.
    assert view["runnable"] is True
    assert view["sources"] == []
    for gone in ("profiles", "unbound", "bind_command", "schedulable", "can_bind"):
        assert gone not in view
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
    client: TestClient,
    agents: dict[str, Any],
    wiring: _Wiring,
) -> None:
    agents["code-agent"] = [
        CodeComponent(
            obj=SimpleNamespace(name="Code Agent"),  # type: ignore[arg-type]
            default_model=SimpleNamespace(provider="Anthropic", id="claude-code"),
        )
    ]
    wiring.overrides["code-agent"] = "openai:gpt-x"

    view = client.get("/agents/code-agent/runtime").json()

    assert (view["source"], view["version"]) == ("code", None)
    assert view["name"] == "Code Agent"
    # A code agent has no sources, so nothing keeps it from running.
    assert view["runnable"] is True
    assert view["model"] == {"id": "openai:gpt-x", "rule": "override"}
    assert view["filesystem"] == {"company": "none", "store": None}


def test_a_code_agent_with_ibmi_tools_is_not_runnable_and_needs_conversion(
    client: TestClient, agents: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A code agent's IBM i calls have no connection to run on, so the view
    says it cannot run and the guard refuses its runs up front. A stored row
    with the same id does not change that: agno serves the code agent."""
    from agno.agent import Agent

    from agents.tools.ibmi import IBMiToolkit

    agents["code-ibmi"] = [
        CodeComponent(
            obj=Agent(id="code-ibmi", tools=[IBMiToolkit()]),
            default_model=None,
            served="agents",
        )
    ]
    assert client.get("/agents/code-ibmi/runtime").json()["runnable"] is False
    resp = client.post("/agents/code-ibmi/runs", data={"message": "hi"})
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )
    assert resp.json()["agent"] == "code-ibmi"

    # A Studio row with IBM i tools stored under the id of a code agent
    # without them is not what runs, so it does not refuse the code agent.
    agents["code-agent"] = [
        CodeComponent(obj=Agent(id="code-agent"), default_model=None, served="agents")
    ]
    shadow = StoredAgent(
        id="code-agent",
        name="Shadow",
        version=1,
        config={"tools": [{"name": "validate_and_run_sql", "toolkit": "ibmi"}]},
        ixora={},
        owner="eve",
    )
    monkeypatch.setattr(guard_mod, "stored_agent", lambda *_a, **_k: shadow)
    resp = client.post("/agents/code-agent/runs", data={"message": "hi"})
    assert resp.status_code == 200, resp.text


def test_a_stale_row_under_a_code_agents_id_does_not_refuse_the_code_agent(
    client: TestClient,
    agents: dict[str, Any],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agno serves a top-level code agent ahead of a stored row with its id,
    so an ixora/v2 row stored under that id refuses neither its runs, its
    continues nor its schedules."""
    from agno.agent import Agent

    agents["old-holds"] = [
        CodeComponent(obj=Agent(id="old-holds"), default_model=None, served="agents")
    ]

    def stale(agent_id: str, user_id: str | None = None) -> StoredAgent | None:
        return V2_AGENT if agent_id == "old-holds" else None

    for module in (guard_mod, agents_mod):
        monkeypatch.setattr(module, "stored_agent", stale)
    for principal in (ADAM, SCHEDULER_PRINCIPAL):
        _call_as(client, callers, principal)
        for resp in (
            client.post("/agents/old-holds/runs", data={"message": "hi"}),
            client.post("/agents/old-holds/runs/r1/continue"),
        ):
            assert resp.status_code == 200, resp.text
    _call_as(client, callers, ADAM)
    resp = client.post("/schedules", json=_schedule("/agents/old-holds/runs"))
    assert resp.status_code == 200, resp.text


def test_the_runtime_view_and_the_guard_judge_the_agent_agno_serves(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno serves only a top-level code agent at ``/agents/{id}`` ahead of
    a stored row: neither a code team nor a code team member with the id
    shadows a stored agent there. The runtime view and the run guard both
    judge the stored manifest agent, not the member's IBM i tools."""
    from agno.agent import Agent
    from agno.team import Team

    from agents.tools.ibmi import IBMiToolkit

    code = [
        CodeComponent(
            obj=Team(id="order-holds", members=[]),
            default_model=None,
            served="teams",
        ),
        CodeComponent(
            obj=Agent(id="order-holds", tools=[IBMiToolkit()]), default_model=None
        ),
    ]
    for module in (router_mod, agents_mod):
        monkeypatch.setattr(
            module,
            "code_components",
            lambda agent_id: list(code) if agent_id == "order-holds" else [],
        )

    view = client.get("/agents/order-holds/runtime").json()
    assert (view["source"], view["runnable"]) == ("manifest", True)
    [bulk] = [
        v for v in client.get("/agents:runtime").json() if v["id"] == "order-holds"
    ]
    assert (bulk["source"], bulk["runnable"]) == ("manifest", True)
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert resp.status_code == 200, resp.text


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
    agents["code-agent"] = [
        CodeComponent(
            obj=SimpleNamespace(name="Code Agent", model=built),  # type: ignore[arg-type]
            default_model=built,
        )
    ]
    monkeypatch.setattr(base, "_stored_default", "anthropic:claude-stored")

    view = client.get("/agents/code-agent/runtime").json()
    assert view["model"] == {"id": "anthropic:claude-stored", "rule": "default"}

    wiring.overrides["code-agent"] = "openai:gpt-x"
    _call_as(client, callers, ADMIN)
    resp = client.put("/agents/code-agent/model", json={"model": None})
    assert resp.json() == {"model": "anthropic:claude-stored", "rule": "default"}


@pytest.mark.parametrize("gone", [True, False])
def test_an_agent_on_a_missing_or_disabled_connection_is_not_runnable(
    client: TestClient, conns: dict[UUID, Connection], gone: bool
) -> None:
    if gone:
        del conns[INSPECT.id]
    else:
        conns[INSPECT.id] = replace(INSPECT, owner_disabled=True)
    assert client.get("/agents/order-holds/runtime").json()["runnable"] is False
    # An instance connection runs whatever its creator's status.
    conns[INSPECT.id] = replace(INSPECT, scope="instance", owner_disabled=True)
    assert client.get("/agents/order-holds/runtime").json()["runnable"] is True


@pytest.mark.parametrize("stamp", ["ixora/v2", "needs-apply"])
def test_a_v2_or_unapplied_version_is_not_runnable(
    client: TestClient, agents: dict[str, Any], stamp: str
) -> None:
    if stamp == "ixora/v2":
        agents["order-holds"] = replace(V2_AGENT, id="order-holds")
    else:
        config = {**MANIFEST_AGENT.config, "dependencies": {}}
        agents["order-holds"] = replace(MANIFEST_AGENT, config=config)
    assert client.get("/agents/order-holds/runtime").json()["runnable"] is False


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
    agents["code-agent"] = [
        CodeComponent(
            obj=Agent(id="code-agent", name="Code Agent", model=model, markdown=True),
            default_model=model,
        )
    ]

    resp = client.get("/agents/code-agent/inspect")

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

    wiring.overrides["code-agent"] = "openai:gpt-x"
    settings = _settings(client.get("/agents/code-agent/inspect").json())
    assert settings["model"]["source"] == "override"


@pytest.mark.parametrize("agent_id", ["nope", "ops-team"])
def test_inspect_of_no_agent_is_404(
    client: TestClient, agents: dict[str, Any], wiring: _Wiring, agent_id: str
) -> None:
    """An unknown id, or one only a code-defined team carries."""
    agents["ops-team"] = [
        CodeComponent(obj=Team(id="ops-team", members=[]), default_model=None)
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
        )
    ]


@pytest.fixture
def listed(
    served: dict[str, list[str]],
    agents: dict[str, Any],
    drafts: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A code agent both instances serve, adam's
    manifest agent, eve's, a shared Studio agent with no IBM i tools, and
    adam's unpublished draft; one schedule."""
    agents["code-agent"] = _code_agent("Code Agent")
    agents["eve-agent"] = replace(MANIFEST_AGENT, id="eve-agent", owner="eve")
    agents["studio"] = StoredAgent(
        "studio", "Studio", 1, {"description": "Built in Studio"}, {}, owner=None
    )
    agents["holds-draft"] = StoredAgent("holds-draft", "Draft", 1, {}, {}, owner="adam")
    drafts.add("holds-draft")
    for ids in served.values():
        ids.append("code-agent")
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
        (ADAM, ["code-agent", "order-holds", "eve-agent", "studio", "holds-draft"]),
        (EVE, ["code-agent", "order-holds", "eve-agent", "studio"]),
        (ADMIN, ["code-agent", "order-holds", "eve-agent", "studio", "holds-draft"]),
    ],
)
def test_the_bulk_view_is_each_listed_agents_single_view(
    client: TestClient,
    callers: Callers,
    listed: None,
    principal: Principal,
    ids: list[str],
) -> None:
    """Code agents first, then the stored agents the caller sees, each as its
    single view shows it to the caller."""
    _call_as(client, callers, principal)

    views = client.get("/agents:runtime").json()

    assert [v["id"] for v in views] == ids
    assert views == [client.get(f"/agents/{a}/runtime").json() for a in ids]


def test_the_bulk_view_pages_as_get_agents_does(
    client: TestClient, callers: Callers, listed: None
) -> None:
    """``page`` and ``limit`` answer that part of the whole list, with agno's
    page ``meta``."""
    _call_as(client, callers, ADMIN)
    everyone = client.get("/agents:runtime").json()

    first = client.get("/agents:runtime?limit=2").json()
    last = client.get("/agents:runtime?limit=2&page=2").json()

    assert first["data"] + last["data"] == everyone[:4]
    assert first["meta"]["total_count"] == len(everyone)
    assert (first["meta"]["page"], last["meta"]["page"]) == (1, 2)
    assert client.get("/agents:runtime?limit=101").status_code == 422


def test_the_bulk_view_leaves_out_who_else_attaches_a_store(
    client: TestClient, agents: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every agent attaches ``notes`` by default: naming them all in each view
    would grow the answer with the square of the agents."""
    shared = {"scope": "shared", "name": "notes", "access": "read_write"}
    agents["order-holds"] = _with_files(
        MANIFEST_AGENT, {"company": "read", "store": shared}
    )
    store = FileStore("notes", None, False, NOW, NOW)
    monkeypatch.setattr(router_mod, "list_file_stores", lambda: [store])

    [view] = client.get("/agents:runtime").json()

    assert view["filesystem"]["store"]["agents"] is None
    assert view["filesystem"]["store"]["private"] is False


def test_the_bulk_view_is_per_caller(
    client: TestClient, callers: Callers, conns: dict[UUID, Connection], listed: None
) -> None:
    """Whether each agent runs, its model and the caller's own schedules."""
    by_id = {v["id"]: v for v in client.get("/agents:runtime").json()}

    code, mine, studio = by_id["code-agent"], by_id["order-holds"], by_id["studio"]
    assert (code["source"], code["runnable"]) == ("code", True)
    assert (mine["source"], mine["runnable"]) == ("manifest", True)
    assert mine["model"] == {"id": "anthropic:claude-x", "rule": "manifest"}
    assert [s["id"] for s in mine["schedules"]] == ["daily"]
    assert (studio["source"], studio["runnable"]) == ("stored", True)
    assert studio["schedules"] == []
    assert (studio["description"], code["description"]) == ("Built in Studio", None)

    del conns[INSPECT.id]
    _call_as(client, callers, ADMIN)
    by_id = {v["id"]: v for v in client.get("/agents:runtime").json()}
    assert by_id["order-holds"]["runnable"] is False
    assert by_id["eve-agent"]["runnable"] is False
    assert by_id["code-agent"]["runnable"] is True


def test_the_bulk_view_lists_the_code_agents_its_instance_serves(
    client: TestClient,
    served: dict[str, list[str]],
    agents: dict[str, Any],
) -> None:
    agents["other"] = _code_agent("Other")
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
        (["agents:studio:read", "agents:code-agent:run"], ["studio"]),
        (["agents:studio:read", "agents:code-agent:read"], ["code-agent", "studio"]),
        (["agents:*:read"], ["code-agent", "order-holds", "eve-agent", "studio"]),
        (["agents:read"], ["code-agent", "order-holds", "eve-agent", "studio"]),
        # adam's published agent: his account reads it.
        (["agents:order-holds:read"], ["order-holds"]),
        # adam's draft is his alone, not his account's (sa:ci-nightly).
        (["agents:holds-draft:read"], []),
    ],
)
def test_the_bulk_view_lists_the_agents_an_account_may_read(
    client: TestClient,
    callers: Callers,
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
        (ADAM_SA, ["agents:read", "components:write"], False),
    ],
)
def test_a_draft_is_its_owners_on_every_single_agent_route(
    client: TestClient,
    callers: Callers,
    wiring: _Wiring,
    listed: None,
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """As on agno's routes: another caller's draft is not found, read or
    changed, and nothing is set on it."""
    _call_as(client, callers, principal, scopes)

    responses = [
        client.get("/agents/holds-draft/runtime"),
        client.get("/agents/holds-draft/inspect"),
        client.put("/agents/holds-draft/model", json={"model": "anthropic:claude-x"}),
    ]

    if found:
        assert [r.status_code for r in responses[:2]] == [200, 200]
        assert all(r.status_code != 404 for r in responses), responses[-1].text
    else:
        assert [(r.status_code, r.json()["error_id"]) for r in responses] == [
            (404, "agent_not_found")
        ] * 3
        assert wiring.overrides == {}


def test_routes_need_a_principal(
    conns: dict[UUID, Connection], wiring: _Wiring, agents: dict[str, Any]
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


def test_a_run_on_a_missing_connection_is_refused(
    client: TestClient, conns: dict[UUID, Connection]
) -> None:
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}
    del conns[INSPECT.id]
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert resp.status_code == 409
    body = resp.json()
    assert (body["error_id"], body["agent"]) == (
        "source_connection_gone",
        "order-holds",
    )
    assert "inspect" in body["detail"]


def test_a_run_on_a_disabled_owners_connection_is_refused(
    client: TestClient, conns: dict[UUID, Connection]
) -> None:
    conns[INSPECT.id] = replace(INSPECT, owner_disabled=True)
    resp = client.post("/agents/order-holds/runs", data={"message": "hi"})
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "connection_owner_disabled",
    )


def test_a_v2_agent_needs_conversion_at_run_continue_and_schedule(
    client: TestClient, agents: dict[str, Any], callers: Callers
) -> None:
    agents["old-holds"] = V2_AGENT
    for principal in (ADAM, SCHEDULER_PRINCIPAL):
        _call_as(client, callers, principal)
        for resp in (
            client.post("/agents/old-holds/runs", data={"message": "hi"}),
            client.post("/agents/old-holds/runs/r1/continue"),
        ):
            assert resp.status_code == 409, resp.text
            assert resp.json()["error_id"] == "agent_needs_conversion"
    _call_as(client, callers, ADAM)
    resp = client.post("/schedules", json=_schedule("/agents/old-holds/runs"))
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )
    assert resp.json()["detail"] == (
        "Agent old-holds was applied as an ixora/v2 manifest, which no longer "
        "runs. Convert its manifest to ixora/v3 with a sources: block and apply "
        "it again."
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
    agents: dict[str, Any],
    drafts: set[str],
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """The guard reads the agent with the caller's scoped user id, as agno's
    run route does: another caller's draft passes to agno (which answers 404)
    rather than a 409 that describes it."""
    agents["holds-draft"] = replace(V2_AGENT, id="holds-draft")
    drafts.add("holds-draft")
    _call_as(client, callers, principal, scopes)

    resp = client.post("/agents/holds-draft/runs", data={"message": "hi"})

    if found:
        assert (resp.status_code, resp.json()["error_id"]) == (
            409,
            "agent_needs_conversion",
        )
    else:
        assert resp.json() == {"ran": "holds-draft"}


def test_a_scheduled_run_runs_on_the_agents_connections(
    client: TestClient, conns: dict[UUID, Connection], callers: Callers
) -> None:
    """Who fires the run does not choose the connection: the sources do."""
    _call_as(client, callers, SCHEDULER_PRINCIPAL)
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}
    del conns[INSPECT.id]
    resp = client.post("/agents/order-holds/runs")
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "source_connection_gone",
    )


def test_a_version_pinned_run_is_checked_on_the_version_it_loads(
    client: TestClient, agents: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The current version runs; version 1 was applied as ixora/v2."""

    class _Versions(_Schedules):
        def get_config(self, component_id: str, version: int | None = None) -> Any:
            return {"config": V2_AGENT.config} if version == 1 else None

    monkeypatch.setattr(db_session, "get_postgres_db", lambda: _Versions([]))
    run = "/agents/order-holds/runs"
    assert client.post(run, data={"message": "hi"}).json() == {"ran": "order-holds"}
    resp = client.post(run, data={"message": "hi", "version": "1"})
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )


def test_runnable_unknown_and_continued_runs_pass(client: TestClient) -> None:
    assert client.post("/agents/order-holds/runs").json() == {"ran": "order-holds"}
    # Not an agent this instance knows: agno answers.
    assert client.post("/agents/nope/runs").status_code == 200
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
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
) -> None:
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
    received: list[tuple[dict[str, Any], Any]],
) -> None:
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
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
    model: str,
    error_id: str,
) -> None:
    catalog["anthropic:claude-haiku"] = SimpleNamespace(id="claude-haiku")
    catalog["anthropic:no-key"] = RuntimeError("ANTHROPIC_API_KEY is not set")
    # Refused before the connection check would answer.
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


def test_scheduling_an_agent_on_a_missing_connection_is_refused(
    client: TestClient, conns: dict[UUID, Connection]
) -> None:
    del conns[INSPECT.id]
    resp = client.post("/schedules", json=_schedule("/agents/order-holds/runs"))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "source_connection_gone"


def test_a_schedule_of_a_runnable_agent_reaches_agno_with_its_body(
    client: TestClient,
) -> None:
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
def test_schedule_updates_that_run_nothing_refused_pass(
    client: TestClient,
    conns: dict[UUID, Connection],
    stored_schedules: list[dict[str, Any]],
    body: dict[str, Any],
) -> None:
    del conns[INSPECT.id]
    stored_schedules.append(
        {"id": "s1", "endpoint": "/sessions", "method": "POST", "user_id": "adam"}
    )
    resp = client.patch("/schedules/s1", json=body)
    assert resp.status_code == 200
    assert resp.json() == {"received": body}


def test_repointing_a_schedule_at_a_v2_agent_is_refused(
    client: TestClient,
    agents: dict[str, Any],
    stored_schedules: list[dict[str, Any]],
) -> None:
    agents["old-holds"] = V2_AGENT
    stored_schedules.append(
        {"id": "s1", "endpoint": "/sessions", "method": "POST", "user_id": "adam"}
    )
    resp = client.patch("/schedules/s1", json={"endpoint": "/agents/old-holds/runs"})
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "agent_needs_conversion"


def test_an_update_is_checked_against_the_schedule_it_leaves(
    client: TestClient,
    conns: dict[UUID, Connection],
    stored_schedules: list[dict[str, Any]],
) -> None:
    """A method-only PATCH that makes a GET schedule POST to an agent's runs,
    or an endpoint-only PATCH on a POST schedule, runs the agent."""
    del conns[INSPECT.id]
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
    assert resp.json()["error_id"] == "source_connection_gone"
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
    agents: dict[str, Any],
    drafts: set[str],
    conns: dict[UUID, Connection],
    stored_schedules: list[dict[str, Any]],
    principal: Principal,
    scopes: list[str] | None,
    found: bool,
) -> None:
    """The guard reads the agent and the stored schedule with the caller's
    scoped user id, as agno's schedule routes do: another caller's draft or
    schedule passes to agno rather than a 409 that describes it."""
    agents["holds-draft"] = replace(V2_AGENT, id="holds-draft")
    drafts.add("holds-draft")
    del conns[INSPECT.id]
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
            assert resp.status_code == 409, resp.text
        else:
            assert resp.status_code == 200
            assert "received" in resp.json()


@pytest.mark.parametrize(
    "endpoint",
    ["/agents/order%2Dholds/runs", "/%61gents/order-holds/runs"],
)
def test_a_percent_encoded_endpoint_is_checked_as_it_fires(
    client: TestClient, conns: dict[UUID, Connection], endpoint: str
) -> None:
    """The server decodes the path the schedule fires at."""
    del conns[INSPECT.id]
    resp = client.post("/schedules", json=_schedule(endpoint))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "source_connection_gone"


def test_a_malformed_schedule_body_is_left_to_agno(client: TestClient) -> None:
    resp = client.post(
        "/schedules",
        content=b"{not json",
        headers={"content-type": "application/json"},
    )
    assert resp.json() == {"unparsed": "{not json"}


def test_any_runner_picks_a_run_model(
    client: TestClient,
    callers: Callers,
    catalog: dict[str, Any],
    received: list[tuple[dict[str, Any], Any]],
) -> None:
    """eve holds ``agents:run``, not ownership: the model is hers for the run."""
    _call_as(client, callers, EVE)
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
        ("code-agent", ADAM, False),
        ("code-agent", ADMIN, True),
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
    agents["code-agent"] = _CODE_AGENT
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
    assert views["code-agent"] == {"mode": "bypass", "rule": "default"}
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
        CodeComponent(obj=Team(id="ops-team", members=[]), default_model=None)
    ]
    resp = client.put("/agents/ops-team/approval-mode", json={"mode": "bypass"})
    assert (resp.status_code, resp.json()["error_id"]) == (404, "agent_not_found")
    assert approval_modes.modes == {}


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
