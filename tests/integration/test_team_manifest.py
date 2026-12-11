"""Team manifests on real Postgres, next to agno's real components router.

Drives what ``POST /teams:apply``, ``/teams:diff`` and ``GET
/teams/{id}/members`` do and checks what lands in agno's component store: a
published team version whose link rows pin each member, written by agno's
own ``_resolve_member_links``; the team loading through agno's loader with
its members at the pinned versions and the leader on a model ixora built;
re-pinning when a member moved on; the definition guard on agno's routes;
and delete through agno's archive. The members are ixora/v3 agents without
sources, applied through ``POST /manifests:apply``.
"""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.db.base import ComponentType
from agno.models.openai import OpenAIChat
from agno.os.routers.components import get_components_router
from agno.team import Team, get_team_by_id
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

import app._agent_load  # noqa: F401  — installs the from_dict patches
import runtime.models as models_mod
from app.manifest import manifest_router
from app.manifest.guard import DefinitionGuardMiddleware
from auth.dependencies import current_principal
from auth.principals import Principal
from auth.scopes import ADMIN_SCOPE

ALICE = Principal(id=uuid4(), name="alice", role="member", is_admin=False)
BOB = Principal(id=uuid4(), name="bob", role="member", is_admin=False)
TEAM = "p3t-shop-team"
MEMBERS = ("p3t-sales", "p3t-support")
OTHER_TEAM = "p3t-other-team"
BAD_TEAM = "p3t-bad-team"
IDS = (TEAM, OTHER_TEAM, BAD_TEAM, *MEMBERS)


def _agent(agent_id: str, instructions: str = "Answer from your tools.") -> dict:
    return {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": agent_id,
            "name": agent_id.replace("-", " ").title(),
            "instructions": instructions,
            "company": False,
            # These tests load the team without a registry, which cannot
            # resolve the shared learning machine a default agent references.
            "learning": False,
            "filesystem": {"company": "none", "store": "none"},
        }
    }


def _team(**manifest: Any) -> dict[str, Any]:
    return {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Team",
            "id": TEAM,
            "name": "Shop Team",
            "instructions": {"file": "instructions.md"},
            "members": list(MEMBERS),
            **manifest,
        },
        "files": {"instructions.md": "Delegate every data question.\n"},
        "source": {"ref": "main", "commit": "4a814ca", "dirty": False},
    }


def _scoped(user_id: str, *, admin: bool = False) -> dict[str, Any]:
    """``request.state`` of a caller under user isolation, as agno reads it."""
    return {
        "user_id": user_id,
        "scopes": [ADMIN_SCOPE] if admin else ["components:write"],
        # What the caller middleware sets: the scopes the caller acts with.
        "ixora_scopes": [ADMIN_SCOPE] if admin else ["components:write", "agents:run"],
        "admin_scope": ADMIN_SCOPE,
        "user_isolation_enabled": True,
    }


class _State:
    def __init__(self, app: ASGIApp, caller: SimpleNamespace) -> None:
        self.app = app
        self.caller = caller

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {}).update(self.caller.state)
        await self.app(scope, receive, send)


@pytest.fixture
def agno_db(test_engine, bound_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    db = get_postgres_db()
    for component_id in IDS:  # a previous failed run
        db.delete_component(component_id, hard_delete=True)
    yield db
    for component_id in IDS:
        db.delete_component(component_id, hard_delete=True)


@pytest.fixture
def caller() -> SimpleNamespace:
    return SimpleNamespace(principal=ALICE, state=_scoped("alice"))


@pytest.fixture
def client(agno_db, caller) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    from registry import create_registry

    app = FastAPI()
    app.include_router(manifest_router)
    app.include_router(get_components_router(os_db=agno_db, registry=create_registry()))
    app.add_middleware(DefinitionGuardMiddleware)
    app.add_middleware(_State, caller=caller)
    app.dependency_overrides[current_principal] = lambda: caller.principal
    with TestClient(app) as test_client:
        yield test_client


def _post(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    resp = client.post(path, json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _members(result: Any) -> list[tuple[str, Any, Any, str]]:
    return [
        (m["agent_id"], m["pinned_version"], m["current_version"], m["state"])
        for m in result
    ]


def test_apply_pins_members_and_the_team_loads_at_its_pins(
    client, agno_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    for member in MEMBERS:
        assert _post(client, "/manifests:apply", _agent(member))["action"] == "created"

    preview = _post(client, "/teams:diff", _team())
    assert (preview["action"], preview["version"]) == ("created", None)
    assert agno_db.get_component(TEAM) is None

    created = _post(client, "/teams:apply", _team())
    assert (created["action"], created["version"]) == ("created", 1)
    assert _members(created["members"]) == [
        ("p3t-sales", 1, 1, "current"),
        ("p3t-support", 1, 1, "current"),
    ]
    row = agno_db.get_component(TEAM)
    assert (row["component_type"], row["user_id"], row["current_version"]) == (
        "team",
        "alice",
        1,
    )
    links = agno_db.get_links(TEAM, 1)
    assert [(link["child_component_id"], link["child_version"]) for link in links] == [
        ("p3t-sales", 1),
        ("p3t-support", 1),
    ]
    assert _post(client, "/teams:apply", _team())["action"] == "unchanged"

    built: list[str] = []

    def _build(model_id: str) -> Any:
        built.append(model_id)
        return OpenAIChat(id=model_id.split(":", 1)[1], api_key="sk-not-required")

    monkeypatch.setattr(models_mod, "build_model", _build)

    # A member's new version: the team still pins version 1 (stale) and
    # runs it, and the same file again re-pins it.
    _post(client, "/manifests:apply", _agent("p3t-sales", "Answer briefly."))
    listed = client.get(f"/teams/{TEAM}/members").json()
    assert _members(listed)[0] == ("p3t-sales", 1, 2, "stale")
    stale = get_team_by_id(agno_db, TEAM, strict=True)
    assert isinstance(stale, Team)
    assert stale.members[0].instructions == "Answer from your tools."
    repinned = _post(client, "/teams:apply", _team())
    assert (repinned["action"], repinned["version"]) == ("repinned", 2)
    assert [
        (link["child_component_id"], link["child_version"])
        for link in agno_db.get_links(TEAM, 2)
    ] == [("p3t-sales", 2), ("p3t-support", 1)]

    # agno's loader: members at the pinned versions, the leader on the
    # model ixora resolved (no model is stored), no tools of its own.
    built.clear()
    team = get_team_by_id(agno_db, TEAM, strict=True)
    assert isinstance(team, Team)
    assert [m.id for m in team.members] == list(MEMBERS)
    assert team.members[0].instructions == "Answer briefly."
    assert built and team.model is not None
    assert "model" not in agno_db.get_config(TEAM)["config"]
    assert not team.tools


def test_a_manifest_team_is_read_only_through_agno_and_deletes_by_archive(
    client, agno_db
) -> None:
    for member in MEMBERS:
        _post(client, "/manifests:apply", _agent(member))
    _post(client, "/teams:apply", _team())
    config = agno_db.get_config(TEAM, version=1)["config"]
    refused = [
        client.patch(f"/components/{TEAM}", json={"name": "Renamed"}),
        client.post(
            f"/components/{TEAM}/configs",
            json={"config": config, "stage": "published"},
        ),
        client.post(f"/components/{TEAM}/configs/1/set-current"),
    ]
    assert [r.status_code for r in refused] == [409, 409, 409]
    assert {r.json()["error_id"] for r in refused} == {"definition_managed"}
    assert "ixora teams apply" in refused[0].json()["detail"]

    # agno refuses to archive a member a live team pins.
    assert client.delete(f"/components/{MEMBERS[0]}").status_code == 409

    assert client.delete(f"/components/{TEAM}").is_success
    assert agno_db.get_component(TEAM) is None
    resp = client.post("/teams:apply", json=_team())
    assert (resp.status_code, resp.json()["error_id"]) == (409, "team_archived")
    # The members are untouched.
    assert [agno_db.get_component(m)["current_version"] for m in MEMBERS] == [1, 1]


def test_only_the_owner_or_an_admin_changes_a_team(client, agno_db, caller) -> None:
    for member in MEMBERS:
        _post(client, "/manifests:apply", _agent(member))
    _post(client, "/teams:apply", _team())

    caller.principal, caller.state = BOB, _scoped("bob")
    resp = client.post("/teams:apply", json=_team(mode="route"))
    assert (resp.status_code, resp.json()["error_id"]) == (403, "not_agent_owner")
    # bob may name alice's published members in a team of his own.
    other = _team(id="p3t-bob-team")
    try:
        created = _post(client, "/teams:apply", other)
        assert created["action"] == "created"
        assert agno_db.get_component("p3t-bob-team")["user_id"] == "bob"
    finally:
        agno_db.delete_component("p3t-bob-team", hard_delete=True)

    caller.principal = Principal(id=ALICE.id, name="admin", role="admin", is_admin=True)
    caller.state = _scoped("admin", admin=True)
    assert _post(client, "/teams:apply", _team(mode="route"))["action"] == "updated"
    assert agno_db.get_component(TEAM)["user_id"] == "alice"


def test_an_agent_manifest_cannot_take_a_team_id(client, agno_db) -> None:
    for member in MEMBERS:
        _post(client, "/manifests:apply", _agent(member))
    _post(client, "/teams:apply", _team())
    resp = client.post("/manifests:apply", json=_agent(TEAM))
    assert (resp.status_code, resp.json()["error_id"]) == (409, "agent_id_taken")
    team = _team(id=MEMBERS[0], members=[MEMBERS[1]])
    resp = client.post("/teams:apply", json=team)
    assert (resp.status_code, resp.json()["error_id"]) == (409, "team_id_taken")
    assert (
        agno_db.get_component(MEMBERS[0])["component_type"] == ComponentType.AGENT.value
    )


def _two_model_catalog(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A catalog of two models, the first the instance default; each built
    model is recorded, and ``openai:p3t-broken`` (also in the catalog) does
    not build."""
    built: list[str] = []

    def _build(model_id: str) -> Any:
        if model_id == "openai:p3t-broken":
            raise RuntimeError("no provider key")
        built.append(model_id)
        return OpenAIChat(id=model_id.split(":", 1)[1], api_key="sk-not-required")

    catalog = ["anthropic:p3t-default", "openai:p3t-other", "openai:p3t-broken"]
    monkeypatch.setattr(models_mod, "build_model", _build)
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: catalog)
    monkeypatch.setattr(models_mod, "default_model_id", lambda: catalog[0])
    return built


def test_the_leader_runs_its_preference_only_while_the_catalog_holds_it(
    client, agno_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With two models in the catalog: a team that prefers a model outside
    it loads on the instance default, and one that prefers the other model
    loads on its preference."""
    built = _two_model_catalog(monkeypatch)
    for member in MEMBERS:
        _post(client, "/manifests:apply", _agent(member))
    _post(client, "/teams:apply", _team(model="google:p3t-elsewhere"))
    _post(client, "/teams:apply", _team(id=OTHER_TEAM, model="openai:p3t-other"))

    off = get_team_by_id(agno_db, TEAM, strict=True)
    assert isinstance(off, Team) and off.model is not None
    assert off.model.id == "p3t-default"
    preferred = get_team_by_id(agno_db, OTHER_TEAM, strict=True)
    assert isinstance(preferred, Team) and preferred.model is not None
    assert preferred.model.id == "p3t-other"
    # The members run the default; only the second team built the other.
    assert built.count("openai:p3t-other") == 1


def test_a_team_whose_leader_model_cannot_be_built_fails_alone(
    client, agno_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stored team whose model does not build does not load, and nothing
    else breaks: agno's listing leaves it out and shows the others, another
    team loads, and an AgentOS over the same database builds and lists."""
    from agno.exceptions import ComponentRehydrationError
    from agno.os import AgentOS
    from agno.team.team import get_teams

    from registry import create_registry

    _two_model_catalog(monkeypatch)
    for member in MEMBERS:
        _post(client, "/manifests:apply", _agent(member))
    _post(client, "/teams:apply", _team())
    agno_db.create_component_with_config(
        component_id=BAD_TEAM,
        component_type=ComponentType.TEAM,
        name="Bad Team",
        config={
            "id": BAD_TEAM,
            "name": "Bad Team",
            "model": "openai:p3t-broken",
            "members": [{"type": "agent", "agent_id": MEMBERS[0]}],
        },
        stage="published",
    )

    with pytest.raises(ComponentRehydrationError, match="cannot be built"):
        get_team_by_id(agno_db, BAD_TEAM, strict=True)
    assert isinstance(get_team_by_id(agno_db, TEAM, strict=True), Team)
    listed = {t.id for t in get_teams(db=agno_db, registry=create_registry())}
    assert TEAM in listed and BAD_TEAM not in listed

    agent_os = AgentOS(id="p3t-os", db=agno_db, telemetry=False)
    with TestClient(agent_os.get_app()) as os_client:
        teams = os_client.get("/teams")
        assert teams.status_code == 200, teams.text
        ids = {t["id"] for t in teams.json()}
        assert TEAM in ids and BAD_TEAM not in ids
        assert os_client.get(f"/teams/{TEAM}").status_code == 200
        assert os_client.get(f"/teams/{BAD_TEAM}").status_code >= 400
