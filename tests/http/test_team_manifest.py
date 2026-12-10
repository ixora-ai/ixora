"""HTTP-tier tests for team manifests: ``POST /teams:apply``, ``POST
/teams:diff`` and ``GET /teams/{id}/members``.

agno's component store is :class:`_Store`, an in-memory copy of the calls
the routes make (components, config versions, member link rows). The real
store, with agno's own link rows and loader, is exercised in
``tests/integration/test_team_manifest.py``.

Requests authenticate as in token mode (the ``callers`` fixture): user
isolation is on, so agno scopes every non-admin caller to their own identity.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from agno.db.base import ComponentType
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.manifest.apply as apply_mod
import app.manifest.team as team_mod
import runtime.agents as agents_mod
from app.manifest import manifest_router
from auth.principals import Principal
from tests.http.conftest import Callers

ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
ALICE_SA = Principal(
    ALICE.id, "alice", "member", False, via="sa:ci", credential_id=str(uuid4())
)

INSTRUCTIONS = "Send sales questions to the Sales Analyst.\n"


def _agent_config(agent_id: str, *, tools: list[str] | None = None) -> dict[str, Any]:
    """A member's config as an ixora/v3 apply stores it, with a Toolbox
    source whose tools are ``tools``."""
    return {
        "id": agent_id,
        "name": agent_id.title(),
        "metadata": {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}},
        "dependencies": {
            "sources": {},
            "toolbox": {
                "sources": {"shop": {"type": "postgres"}},
                "tools": {name: {"source": "shop"} for name in tools or ["whoami"]},
            },
        },
    }


class _Store:
    """agno's component store, as the team routes call it."""

    def __init__(self) -> None:
        self.components: dict[str, dict[str, Any]] = {}
        self.configs: dict[str, dict[int, dict[str, Any]]] = {}
        self.links: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.writes: list[dict[str, Any]] = []

    def put(
        self,
        component_id: str,
        component_type: str,
        config: dict[str, Any],
        *,
        owner: str | None = None,
        private: bool = False,
        deleted: bool = False,
        links: list[dict[str, Any]] | None = None,
    ) -> int:
        """Add a published version of ``component_id`` and make it current."""
        versions = self.configs.setdefault(component_id, {})
        version = max(versions, default=0) + 1
        versions[version] = {"version": version, "config": config, "stage": "published"}
        self.links[(component_id, version)] = list(links or [])
        self.components[component_id] = {
            "component_id": component_id,
            "component_type": component_type,
            "name": config.get("name"),
            "current_version": version,
            "metadata": config.get("metadata"),
            "user_id": owner,
            "private": private,
            "deleted_at": 1 if deleted else None,
        }
        return version

    def get_component(
        self,
        component_id: str,
        component_type: Any = None,
        user_id: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        row = self.components.get(component_id)
        if row is None or (row["deleted_at"] and not include_deleted):
            return None
        if component_type is not None and row["component_type"] != component_type.value:
            return None
        if user_id is not None and row["private"] and row["user_id"] != user_id:
            return None
        return row

    def get_config(
        self, component_id: str, version: int | None = None
    ) -> dict[str, Any] | None:
        row = self.components.get(component_id)
        if version is None:
            version = None if row is None else row["current_version"]
        return self.configs.get(component_id, {}).get(version) if version else None

    def get_links(self, component_id: str, version: int) -> list[dict[str, Any]]:
        return self.links.get((component_id, version), [])

    def create_component_with_config(self, **kwargs: Any) -> tuple[Any, Any]:
        self.writes.append(kwargs)
        version = self.put(
            kwargs["component_id"],
            kwargs["component_type"].value,
            kwargs["config"],
            owner=kwargs["user_id"],
            links=kwargs["links"],
        )
        return {}, {"version": version}

    def upsert_config(self, component_id: str, **kwargs: Any) -> dict[str, Any]:
        self.writes.append({"component_id": component_id, **kwargs})
        row = self.components[component_id]
        version = self.put(
            component_id,
            row["component_type"],
            kwargs["config"],
            owner=row["user_id"],
            links=kwargs["links"],
        )
        return {"version": version}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    """The store, with alice's postgres-sales and bob's mysql-support applied
    (published, so anyone may name them)."""
    db = _Store()
    db.put("postgres-sales", "agent", _agent_config("postgres-sales"), owner="alice")
    db.put("mysql-support", "agent", _agent_config("mysql-support"), owner="bob")
    for module in (team_mod, agents_mod):
        monkeypatch.setattr(module, "get_postgres_db", lambda: db)
    monkeypatch.setattr(team_mod, "catalog_model_ids", lambda: ["anthropic:claude-x"])
    return db


@pytest.fixture
def client(store: _Store, callers: Callers) -> TestClient:
    app = FastAPI()
    app.include_router(manifest_router)
    return callers.client(app, ALICE)


def _call_as(
    client: TestClient,
    callers: Callers,
    principal: Principal,
    scopes: list[str] | None = None,
) -> None:
    client.headers.update(callers.headers(principal, scopes))


def _bundle(**manifest: Any) -> dict[str, Any]:
    return {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Team",
            "id": "shop-team",
            "name": "Shop Team",
            "description": "Answers questions about sales and support.",
            "instructions": {"file": "instructions.md"},
            "model": "anthropic:claude-x",
            "members": ["postgres-sales", "mysql-support"],
            **manifest,
        },
        "files": {"instructions.md": INSTRUCTIONS},
        "source": {"ref": "main", "commit": "4a814ca", "dirty": False},
    }


def _apply(client: TestClient, body: dict[str, Any], *, diff: bool = False) -> Any:
    resp = client.post("/teams:diff" if diff else "/teams:apply", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _pins(result: dict[str, Any]) -> list[tuple[str, Any, Any, str]]:
    return [
        (m["agent_id"], m["pinned_version"], m["current_version"], m["state"])
        for m in result["members"]
    ]


# --------------------------------------------------------------------------
# apply and diff
# --------------------------------------------------------------------------


def test_apply_creates_a_team_that_pins_each_member(client, store) -> None:
    result = _apply(client, _bundle())

    assert (result["team_id"], result["action"], result["version"]) == (
        "shop-team",
        "created",
        1,
    )
    assert result["source"] == {"ref": "main", "commit": "4a814ca", "dirty": False}
    assert result["warnings"] == []
    assert _pins(result) == [
        ("postgres-sales", 1, 1, "current"),
        ("mysql-support", 1, 1, "current"),
    ]
    (write,) = store.writes
    assert write["component_type"] is ComponentType.TEAM
    assert (write["stage"], write["notes"], write["user_id"]) == (
        "published",
        "4a814ca",
        "alice",
    )
    # agno's own link rows: each member pinned at its current version.
    assert [
        (link["link_kind"], link["child_component_id"], link["child_version"])
        for link in write["links"]
    ] == [("member", "postgres-sales", 1), ("member", "mysql-support", 1)]
    config = write["config"]
    assert config["members"] == [
        {"type": "agent", "agent_id": "postgres-sales"},
        {"type": "agent", "agent_id": "mysql-support"},
    ]
    assert (config["mode"], config["instructions"]) == ("coordinate", INSTRUCTIONS)
    # No model is stored: the leader's is resolved when the team loads.
    assert "model" not in config
    assert "tools" not in config
    stamp = config["metadata"]["ixora"]
    assert (stamp["managed_by"], stamp["kind"], stamp["manifest"]) == (
        "manifest",
        "Team",
        "ixora/v3",
    )
    assert (stamp["model_hint"], stamp["applied_by"]) == ("anthropic:claude-x", "alice")
    assert config["ixora_definition"]["members"] == ["postgres-sales", "mysql-support"]


def test_diff_answers_like_apply_without_writing(client, store) -> None:
    result = _apply(client, _bundle(), diff=True)
    assert (result["action"], result["version"]) == ("created", None)
    assert _pins(result)[0] == ("postgres-sales", 1, 1, "current")
    assert store.writes == []


def test_the_same_file_again_is_unchanged_and_an_edit_is_classified(
    client, store
) -> None:
    _apply(client, _bundle())
    again = _apply(client, {**_bundle(), "source": {"commit": "bbb"}})
    assert (again["action"], again["version"], again["source"]["commit"]) == (
        "unchanged",
        1,
        "4a814ca",
    )
    edited = _bundle(mode="route", members=["mysql-support", "postgres-sales"])
    edited["files"]["instructions.md"] += "Be brief.\n"
    result = _apply(client, edited)
    assert (result["action"], result["version"], result["previous_version"]) == (
        "updated",
        2,
        1,
    )
    assert [(c["class"], c["summary"]) for c in result["changes"]] == [
        ("content", "instructions ~1 line"),
        ("surface", "mode coordinate → route"),
        ("surface", "members reordered"),
    ]


def test_a_member_that_moved_on_is_repinned_by_the_same_file(client, store) -> None:
    """An instructions-only member change leaves the team on the old version
    (stale); a change of its Toolbox tools blocks the team's runs. Applying
    the same file again pins the members' current versions."""
    _apply(client, _bundle())
    store.put("postgres-sales", "agent", _agent_config("postgres-sales"), owner="alice")
    store.put(
        "mysql-support",
        "agent",
        _agent_config("mysql-support", tools=["whoami", "ping"]),
        owner="bob",
    )

    members = client.get("/teams/shop-team/members")
    assert members.status_code == 200, members.text
    assert [
        (m["agent_id"], m["pinned_version"], m["current_version"], m["state"])
        for m in members.json()
    ] == [("postgres-sales", 1, 2, "stale"), ("mysql-support", 1, 2, "blocked")]

    preview = _apply(client, _bundle(), diff=True)
    assert (preview["action"], preview["version"]) == ("repinned", None)
    result = _apply(client, _bundle())
    assert (result["action"], result["version"], result["changes"]) == (
        "repinned",
        2,
        [],
    )
    assert [
        (m["agent_id"], m["previous_pinned_version"], m["pinned_version"], m["state"])
        for m in result["members"]
    ] == [("postgres-sales", 1, 2, "current"), ("mysql-support", 1, 2, "current")]
    assert _apply(client, _bundle())["action"] == "unchanged"


def _ibmi_config(agent_id: str, tools: list[str], instructions: str) -> dict[str, Any]:
    """A member with IBM i tools only (an ibmi source, no Toolbox one)."""
    return {
        "id": agent_id,
        "name": agent_id.title(),
        "instructions": instructions,
        "metadata": {"ixora": {"managed_by": "manifest", "manifest": "ixora/v3"}},
        "tools": [{"name": t, "toolkit": "ibmi"} for t in tools],
        "dependencies": {
            "sources": {"system": {"type": "ibmi", "connection": str(uuid4())}},
            "ibmi_tools": {t: {"statement": f"SELECT '{t}'"} for t in tools},
            "ibmi_tool_sources": dict.fromkeys(tools, "system"),
        },
    }


def test_a_member_whose_ibmi_tools_changed_blocks_the_team(client, store) -> None:
    """The surface decides for a member with IBM i tools only: other
    instructions leave the pin stale; other tools block it until the team
    is applied again."""
    sources = {"system": {"type": "ibmi", "connection": str(uuid4())}}

    def ops(tools: list[str], instructions: str) -> dict[str, Any]:
        config = _ibmi_config("ibmi-ops", tools, instructions)
        config["dependencies"]["sources"] = sources
        return config

    store.put("ibmi-ops", "agent", ops(["active_jobs"], "Be careful."), owner="alice")
    _apply(client, _bundle(members=["ibmi-ops"]))

    store.put("ibmi-ops", "agent", ops(["active_jobs"], "Be brief."), owner="alice")
    listed = client.get("/teams/shop-team/members").json()
    assert _pins({"members": listed}) == [("ibmi-ops", 1, 2, "stale")]

    store.put("ibmi-ops", "agent", ops(["active_jobs", "end_job"], "Be brief."))
    listed = client.get("/teams/shop-team/members").json()
    assert _pins({"members": listed}) == [("ibmi-ops", 1, 3, "blocked")]

    repinned = _apply(client, _bundle(members=["ibmi-ops"]))
    assert _pins(repinned) == [("ibmi-ops", 3, 3, "current")]


def test_an_archived_member_is_gone_and_the_file_is_refused(client, store) -> None:
    _apply(client, _bundle())
    store.components["mysql-support"]["deleted_at"] = 1

    members = client.get("/teams/shop-team/members").json()
    assert [(m["agent_id"], m["state"]) for m in members] == [
        ("postgres-sales", "current"),
        ("mysql-support", "gone"),
    ]
    resp = client.post("/teams:apply", json=_bundle())
    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")


def test_a_model_outside_the_catalog_is_a_warning(client) -> None:
    result = _apply(client, _bundle(model="openai:gpt-elsewhere"))
    assert result["warnings"] == [
        "model 'openai:gpt-elsewhere' is not in this instance's catalog; the "
        "leader runs on the instance default."
    ]


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "manifest",
    [
        {"sources": {"shop": {"type": "postgres"}}},
        {"tools": {}},
        {"toolkits": ["web"]},
        {"skills": ["x"]},
        {"members": []},
        {"members": ["postgres-sales", "postgres-sales"]},
        {"mode": "tasks"},
        {"kind": "Agent"},
    ],
    ids=[
        "sources",
        "tools",
        "toolkits",
        "skills",
        "no-members",
        "twice",
        "tasks-mode",
        "agent-kind",
    ],
)
def test_the_schema_refuses_what_a_team_cannot_carry(
    client, store, manifest: dict[str, Any]
) -> None:
    """As for an agent manifest, a schema refusal is 422 ``invalid_request``."""
    resp = client.post("/teams:apply", json=_bundle(**manifest))
    assert (resp.status_code, resp.json()["error_id"]) == (422, "invalid_request")
    assert store.writes == []


@pytest.mark.parametrize("key", ["secrets", "pins", "connections", "confirm_lend"])
def test_the_bundle_takes_no_agent_only_field(client, store, key: str) -> None:
    resp = client.post("/teams:apply", json={**_bundle(), key: {}})
    assert (resp.status_code, resp.json()["error_id"]) == (422, "invalid_request")
    assert store.writes == []


@pytest.mark.parametrize(
    ("member", "detail"),
    [
        ("nobody", "no agent 'nobody' that you may see"),
        ("bobs-draft", "no agent 'bobs-draft' that you may see"),
        ("studio-agent", "was not applied from an ixora/v3 manifest"),
        ("v2-agent", "was not applied from an ixora/v3 manifest"),
        ("other-team", "'other-team' is a team"),
        ("code-agent", "is a code-defined agent or team"),
    ],
)
def test_a_member_must_be_an_applied_v3_agent_the_applier_sees(
    client, store, monkeypatch: pytest.MonkeyPatch, member: str, detail: str
) -> None:
    store.put("bobs-draft", "agent", _agent_config("bobs-draft"), owner="bob")
    store.components["bobs-draft"]["private"] = True
    store.put("studio-agent", "agent", {"id": "studio-agent", "name": "Studio"})
    v2 = _agent_config("v2-agent")
    v2["metadata"]["ixora"]["manifest"] = "ixora/v2"
    store.put("v2-agent", "agent", v2)
    store.put("other-team", "team", {"id": "other-team", "name": "Other"})
    monkeypatch.setattr(
        team_mod, "code_components", lambda i: [object()] if i == "code-agent" else []
    )

    resp = client.post("/teams:apply", json=_bundle(members=["postgres-sales", member]))

    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")
    assert detail in resp.json()["detail"]
    assert store.writes == []


def test_a_credential_in_the_instructions_is_refused(client, store) -> None:
    body = _bundle()
    # A key's shape (skills.secret_scan), not a real key.
    body["files"]["instructions.md"] = "Use the key " + "AKIA" + "Q" * 16 + ".\n"
    resp = client.post("/teams:apply", json=body)
    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")
    assert "credential or password" in resp.json()["detail"]


def test_a_missing_instructions_file_is_refused(client) -> None:
    body = _bundle()
    body["files"] = {}
    resp = client.post("/teams:apply", json=body)
    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")


@pytest.mark.parametrize(
    ("existing", "error_id", "holder"),
    [
        ("agent", "team_id_taken", "an agent defined by a manifest"),
        ("archived-agent", "team_id_taken", "an archived agent defined by a manifest"),
        ("studio-team", "team_id_taken", "a team no manifest defines"),
        ("archived", "team_archived", None),
        ("code", "team_id_taken", "a code-defined agent or team on this instance"),
    ],
)
def test_an_id_a_team_manifest_cannot_take(
    client,
    store,
    monkeypatch: pytest.MonkeyPatch,
    existing: str,
    error_id: str,
    holder: str | None,
) -> None:
    if existing in ("agent", "archived-agent"):
        store.put(
            "shop-team",
            "agent",
            _agent_config("shop-team"),
            owner="alice",
            deleted=existing == "archived-agent",
        )
    elif existing == "studio-team":
        store.put("shop-team", "team", {"id": "shop-team", "name": "S"}, owner="alice")
    elif existing == "archived":
        store.put(
            "shop-team",
            "team",
            {"id": "shop-team", "name": "S", "metadata": {}},
            owner="alice",
            deleted=True,
        )
    else:
        monkeypatch.setattr(apply_mod, "code_components", lambda i: [object()])

    resp = client.post("/teams:apply", json=_bundle())

    assert (resp.status_code, resp.json()["error_id"]) == (409, error_id)
    if holder is not None:
        assert resp.json()["detail"].startswith(f"'shop-team' is {holder}; choose")
    assert store.writes == []


def test_an_agent_manifest_cannot_take_a_team_id(client, store, callers) -> None:
    """The reverse: ``/manifests:apply`` refuses an id a team manifest holds
    (``agent_id_taken``), before it compiles anything."""
    _apply(client, _bundle())
    current = apply_mod._load_current
    with pytest.raises(apply_mod.ApplyConflict) as refused:
        current(store, "shop-team", "alice")
    assert refused.value.error_id == "agent_id_taken"


@pytest.mark.parametrize("principal", [ALICE, ADMIN])
@pytest.mark.parametrize("team_id", sorted(agents_mod.BUILTIN_IDS))
def test_a_reserved_id_is_refused_to_everyone(
    client, store, callers: Callers, principal: Principal, team_id: str
) -> None:
    """The ids of the agents the built-in IBM i team needs never name a
    team, whoever applies it; an admin still applies an agent with one."""
    _call_as(client, callers, principal)
    for path in ("/teams:apply", "/teams:diff"):
        resp = client.post(path, json=_bundle(id=team_id))
        assert resp.status_code == 409
        assert resp.json() == {
            "detail": f"{team_id} is reserved for an agent the built-in IBM i "
            "team needs, so no team may take it. Choose another id.",
            "error_id": "team_id_reserved",
        }
    assert store.writes == []


@pytest.mark.parametrize(
    ("principal", "allowed"), [(ALICE, True), (BOB, False), (ADMIN, True)]
)
def test_only_the_owner_or_an_admin_applies_to_a_team(
    client, store, callers: Callers, principal: Principal, allowed: bool
) -> None:
    _apply(client, _bundle())
    _call_as(client, callers, principal)
    edited = _bundle(mode="broadcast")
    resp = client.post("/teams:apply", json=edited)
    if allowed:
        assert resp.status_code == 200, resp.text
        return
    assert resp.status_code == 403
    assert resp.json() == {
        "detail": "shop-team is owned by alice: only its owner or an admin may change it",
        "error_id": "not_agent_owner",
    }
    # A diff writes nothing: anyone may preview.
    assert client.post("/teams:diff", json=edited).is_success


def test_an_admin_creates_a_team_it_owns(client, store, callers: Callers) -> None:
    _call_as(client, callers, ADMIN)
    _apply(client, _bundle())
    assert store.writes[0]["user_id"] == "admin"


def test_expected_version_must_be_current(client, store) -> None:
    _apply(client, _bundle())
    resp = client.post(
        "/teams:apply", json={**_bundle(mode="route"), "expected_version": 3}
    )
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "version_conflict"
    assert resp.json()["current_version"] == 1


def test_expected_version_zero_creates_only(client, store, callers: Callers) -> None:
    """``expected_version: 0`` is a create: it lands on a free id and is
    refused with 409 ``version_conflict`` on a team that exists, before the
    owner check, so bob learns the id is taken, not that he may not change
    it."""
    created = _apply(client, {**_bundle(), "expected_version": 0}, diff=True)
    assert created["action"] == "created"
    assert _apply(client, {**_bundle(), "expected_version": 0})["version"] == 1

    _call_as(client, callers, BOB)
    for path in ("/teams:apply", "/teams:diff"):
        resp = client.post(path, json={**_bundle(), "expected_version": 0})
        assert resp.status_code == 409
        assert resp.json() == {
            "detail": "Team 'shop-team' already exists at version 1, and this "
            "apply creates a team (expected_version 0). Apply it without "
            "expected_version 0 to change the team, or choose another id.",
            "error_id": "version_conflict",
            "current_version": 1,
        }
    assert len(store.writes) == 1
    resp = client.post("/teams:apply", json={**_bundle(), "expected_version": -1})
    assert (resp.status_code, resp.json()["error_id"]) == (422, "invalid_request")


# --------------------------------------------------------------------------
# members route and scopes
# --------------------------------------------------------------------------


def test_members_of_a_team_the_caller_may_not_see_is_404(client, store) -> None:
    store.put(
        "private-team",
        "team",
        {"id": "private-team", "members": [{"type": "agent", "agent_id": "x"}]},
        owner="bob",
        private=True,
    )
    for team_id in ("private-team", "ibmi-team", "nothing"):
        resp = client.get(f"/teams/{team_id}/members")
        assert (resp.status_code, resp.json()["error_id"]) == (404, "team_not_found")


def test_a_stored_team_no_manifest_defines_lists_its_pins(client, store) -> None:
    store.put(
        "studio-team",
        "team",
        {
            "id": "studio-team",
            "members": [{"type": "agent", "agent_id": "mysql-support"}],
        },
        links=[
            {
                "link_kind": "member",
                "child_component_id": "mysql-support",
                "child_version": 1,
            }
        ],
    )
    members = client.get("/teams/studio-team/members").json()
    assert [(m["agent_id"], m["pinned_version"], m["state"]) for m in members] == [
        ("mysql-support", 1, "current")
    ]


def test_a_member_the_caller_may_not_see_shows_only_its_pin(
    client, store, callers: Callers
) -> None:
    """agno's catalog rule, per member: bob's draft in a team alice may see
    shows its id and pin, not its name or current version."""
    store.put("bobs-draft", "agent", _agent_config("bobs-draft"), owner="bob")
    store.put("bobs-draft", "agent", _agent_config("bobs-draft"), owner="bob")
    store.components["bobs-draft"]["private"] = True
    members = ["mysql-support", "bobs-draft"]
    store.put(
        "studio-team",
        "team",
        {
            "id": "studio-team",
            "members": [{"type": "agent", "agent_id": m} for m in members],
        },
        links=[
            {"link_kind": "member", "child_component_id": m, "child_version": 1}
            for m in members
        ],
    )
    listed = client.get("/teams/studio-team/members").json()
    assert listed[1] == {
        "agent_id": "bobs-draft",
        "name": None,
        "pinned_version": 1,
        "previous_pinned_version": None,
        "current_version": None,
        "state": "hidden",
    }
    assert (listed[0]["name"], listed[0]["state"]) == ("Mysql-Support", "current")

    # Its owner and an admin see it.
    for principal in (BOB, ADMIN):
        _call_as(client, callers, principal)
        seen = client.get("/teams/studio-team/members").json()[1]
        assert (seen["name"], seen["current_version"], seen["state"]) == (
            "Bobs-Draft",
            2,
            "stale",
        )


def test_the_scopes_each_route_needs(client, store, callers: Callers) -> None:
    _call_as(client, callers, ALICE_SA, ["components:read"])
    assert client.post("/teams:diff", json=_bundle()).status_code == 200
    refused = client.post("/teams:apply", json=_bundle())
    assert refused.status_code == 403
    assert client.get("/teams/shop-team/members").status_code == 403
    _call_as(client, callers, ALICE_SA, ["teams:read"])
    assert client.get("/teams/shop-team/members").status_code == 404


def test_an_apply_needs_the_run_scope_of_every_member(
    client, store, callers: Callers, roles
) -> None:
    """A team's runs need ``agents:<id>:run`` for each member, so its apply
    does too; a diff writes nothing and answers as before."""
    roles.set_role_scopes(
        "role:builder",
        ["components:read", "components:write", "agents:postgres-sales:run"],
        name="builder",
    )
    builder = Principal(uuid4(), "alice", "builder", False, credential_id=str(uuid4()))
    _call_as(client, callers, builder)

    resp = client.post("/teams:apply", json=_bundle())
    assert resp.status_code == 403
    assert resp.json() == {
        "detail": "Team shop-team names agent mysql-support, which you may not "
        "run: a team's members need agents:mysql-support:run, as its runs do.",
        "error_id": "member_run_denied",
    }
    assert store.writes == []
    assert _apply(client, _bundle(), diff=True)["action"] == "created"
