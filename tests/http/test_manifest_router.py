"""HTTP-tier tests for the manifest routes: apply, diff, schema, versions,
rollback.

agno's component store is a ``MagicMock`` shaped like its rows; binding
rows, connections, and ``check_requires`` are faked at the names
``app.manifest.apply``, ``app.manifest.checks``, ``runtime.bindings``, and
``runtime.authority`` import, so ``BindingsService.targets`` and
``check_slots`` run as is. The real store is exercised in
``tests/integration/test_manifest_apply.py``.

Requests authenticate as in token mode (the ``callers`` fixture): user
isolation is on, so agno scopes every non-admin caller to their own identity.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from agno.db.base import ComponentType, ComponentVersionConflictError
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.manifest.apply as apply_mod
import app.manifest.checks as checks_mod
import app.manifest.router as router_mod
import runtime.authority as authority_mod
import runtime.bindings as bindings_mod
from app.manifest import Bundle, compile_bundle, manifest_router
from auth.principals import Principal
from connections.service import ConnectionNotFound
from runtime.agents import definition_surface
from runtime.authority import Finding
from runtime.bindings import Binding, BindingsService
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    ORDER_HOLDS_FILE,
    load_bundle,
    stub_platform,
)
from tests.http.conftest import Callers

_GRANT = "GRTOBJAUT OBJ(ORDLIB/ORDDTL) OBJTYPE(*FILE) USER(OHINSPECT) AUT(*USE)"
_LINE_ITEMS = """
  line_items:
    profile: inspect
    description: "Lines of one order."
    parameters:
      - { name: order_id, type: integer }
    statement: SELECT * FROM ORDLIB.ORDDTL WHERE ORDNO = :order_id
    security: { readOnly: true }
"""


class _Bindings(BindingsService):
    """The real service over an in-memory slot → connection id map; a
    binding covers ``surface`` (``None``: an earlier definition's)."""

    def __init__(self) -> None:
        super().__init__()
        self.bound: dict[str, UUID] = {}
        self.surface: str | None = None
        self.reconfirmed: list[tuple[str, str]] = []
        self.surfaces: list[str] = []

    def rows(self, agent_id: str) -> dict[str, Binding]:
        return {slot: Binding(cid, self.surface) for slot, cid in self.bound.items()}

    def reconfirm(self, principal: Principal, agent_id: str, surface: str) -> None:
        self.reconfirmed.append((principal.name, agent_id))
        self.surfaces.append(surface)


class _Connections:
    """``by_id`` / ``target`` / ``default`` for the wiring and ``query`` for
    PARSE_STATEMENT."""

    def __init__(self) -> None:
        self.broken: set[UUID] = set()
        self.owners: dict[UUID, str] = {}
        self.defaults: dict[str, UUID] = {}
        # Connections whose user profile has *ALLOBJ.
        self.allobj: set[UUID] = set()

    def _special(self, connection_id: UUID) -> list[str]:
        return ["*ALLOBJ"] if connection_id in self.allobj else []

    def default(self, owner: Principal) -> Any:
        connection_id = self.defaults.get(owner.name)
        if connection_id is None:
            return None
        return SimpleNamespace(
            id=connection_id,
            name=f"{owner.name}@acmedev",
            user=owner.name.upper(),
            special_authorities=self._special(connection_id),
        )

    def by_id(self, connection_id: UUID) -> Any:
        return SimpleNamespace(
            owner=self.owners.get(connection_id, "adam"),
            name=f"conn-{connection_id}",
            user="OHINSPECT",
            special_authorities=self._special(connection_id),
        )

    def target(self, connection_id: UUID, *, agent_id: str | None = None) -> Any:
        if connection_id in self.broken:
            raise ConnectionNotFound(f"connection {connection_id} not found")
        return SimpleNamespace(name=f"conn-{connection_id}", user="OHINSPECT")

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        if sql == authority_mod.SYSTEM_TABLE_NAMES:
            return []  # compare names as written
        (statement,) = params
        table = (
            statement.split("FROM ", 1)[1].split()[0] if "FROM " in statement else ""
        )
        if "." not in table:
            return []
        schema, name = table.split(".")
        return [
            {
                "NAME_TYPE": "TABLE",
                "SCHEMA": schema,
                "NAME": name,
                "USAGE_TYPE": "QUERY",
            }
        ]


@pytest.fixture
def db(monkeypatch) -> MagicMock:
    store = MagicMock()
    store.get_component.return_value = None
    store.list_configs.return_value = []
    store.create_component_with_config.return_value = ({}, {"version": 1})
    monkeypatch.setattr(apply_mod, "get_postgres_db", lambda: store)
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda: store)
    return store


@pytest.fixture
def wiring(monkeypatch) -> SimpleNamespace:
    bindings, connections = _Bindings(), _Connections()
    checked: list[tuple[str, dict]] = []

    async def check_requires(target, slot, requires):
        checked.append((slot, requires))
        return [
            Finding(
                slot=slot,
                kind="object",
                target="ORDLIB/ORDDTL",
                required="*USE",
                status="missing",
                fix=_GRANT,
            )
        ]

    monkeypatch.setattr(apply_mod, "get_bindings_service", lambda: bindings)
    monkeypatch.setattr(router_mod, "get_bindings_service", lambda: bindings)
    monkeypatch.setattr(apply_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(checks_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(bindings_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(authority_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(authority_mod, "check_requires", check_requires)
    # A v2 apply asks whether the agent still has ixora/v3 source rows.
    import sources.service as sources_mod

    monkeypatch.setattr(
        sources_mod, "get_sources_service", lambda: SimpleNamespace(rows=lambda _: {})
    )
    return SimpleNamespace(bindings=bindings, connections=connections, checked=checked)


ADAM = Principal(uuid4(), "adam", "member", False, credential_id=str(uuid4()))
EVE = Principal(uuid4(), "eve", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
# adam's service account, acting for adam; its agno identity is sa:ci-nightly.
ADAM_SA = Principal(
    ADAM.id, "adam", "member", False, via="sa:ci-nightly", credential_id=str(uuid4())
)
SA_SCOPES = ["components:read", "components:write"]


@pytest.fixture
def client(monkeypatch, db, wiring, callers: Callers) -> TestClient:
    """Calls as adam; ``_call_as`` switches the caller."""
    stub_platform(monkeypatch)
    app = FastAPI()
    app.include_router(manifest_router)
    return callers.client(app, ADAM)


def _call_as(client: TestClient, callers: Callers, principal: Principal) -> None:
    scopes = SA_SCOPES if principal.via else None
    client.headers.update(callers.headers(principal, scopes))


def _as_current(
    db: MagicMock,
    body: dict[str, Any],
    *,
    version: int,
    owner: str | None = "adam",
) -> None:
    """Make ``db`` answer as if ``owner`` had applied ``body`` as ``version``."""
    compiled = compile_bundle(Bundle.model_validate(body))
    db.get_component.return_value = {
        "component_id": compiled.agent_id,
        "component_type": "agent",
        "current_version": version,
        "deleted_at": None,
        "metadata": compiled.config["metadata"],
        "user_id": owner,
    }
    db.get_config.return_value = {"version": version, "config": compiled.config}
    db.list_configs.return_value = [{"version": version}]
    db.upsert_config.return_value = {"version": version + 1}


# --------------------------------------------------------------------------
# apply and diff
# --------------------------------------------------------------------------


def test_apply_creates_the_folder_agent(client, db) -> None:
    """J1: applied as version 1, not runnable until both slots are bound."""
    body = load_bundle(ORDER_HOLDS_DIR, ref="main", commit="3f9c2e1")
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "agent_id": "order-holds",
        "action": "created",
        "version": 1,
        "previous_version": None,
        "source": {"ref": "main", "commit": "3f9c2e1", "dirty": False},
        "previous_source": None,
        "changes": [],
        "warnings": [],
        "unbound": ["inspect", "release"],
        "default_connection": None,
        "defaulted": [],
        "covered": True,
        "bind_command": (
            "ixora agents bind order-holds inspect=<connection> release=<connection>"
        ),
        "findings": [],
        "checks": [
            {
                "tool": None,
                "slot": "inspect",
                "level": "note",
                "message": "profile 'inspect' is not bound: its tools were not checked",
            },
            {
                "tool": None,
                "slot": "release",
                "level": "note",
                "message": "profile 'release' is not bound: its tools were not checked",
            },
        ],
        "suggested_requires": {},
        "references": [],
        "toolkits": [],
        "skills": [],
        "sources": [],
        "lends": [],
    }
    kwargs = db.create_component_with_config.call_args.kwargs
    assert kwargs["component_id"] == "order-holds"
    assert kwargs["component_type"] is ComponentType.AGENT
    assert kwargs["stage"] == "published"
    # The git source is the version's stamp; agno labels are not written.
    assert "label" not in kwargs
    assert kwargs["config"]["metadata"]["ixora"]["source"] == {
        "ref": "main",
        "commit": "3f9c2e1",
        "dirty": False,
    }
    assert kwargs["notes"] == "3f9c2e1"
    assert kwargs["metadata"]["ixora"]["managed_by"] == "manifest"
    assert kwargs["config"]["ixora_definition"]["id"] == "order-holds"
    # Who applied it is stamped on the version, outside the digest.
    assert kwargs["config"]["metadata"]["ixora"]["applied_by"] == "adam"
    assert kwargs["metadata"]["ixora"]["applied_by"] == "adam"
    compiled = compile_bundle(Bundle.model_validate(body))
    assert kwargs["config"]["metadata"]["ixora"]["digest"] == compiled.digest
    assert "applied_by" not in compiled.config["metadata"]["ixora"]
    # The creator owns it.
    assert kwargs["user_id"] == "adam"


@pytest.mark.parametrize(
    ("principal", "owner"),
    [
        (ADAM, "adam"),
        (ADAM_SA, "sa:ci-nightly"),
        # An admin is unscoped: agno falls back to the caller's user_id.
        (ADMIN, "admin"),
    ],
)
def test_the_first_apply_makes_the_creator_the_owner(
    client, db, callers: Callers, principal: Principal, owner: str
) -> None:
    _call_as(client, callers, principal)
    resp = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR))
    assert resp.status_code == 200, resp.text
    assert db.create_component_with_config.call_args.kwargs["user_id"] == owner


@pytest.mark.parametrize(
    ("owner", "principal", "allowed"),
    [
        ("adam", ADAM, True),
        ("adam", EVE, False),
        ("adam", ADAM_SA, False),
        ("sa:ci-nightly", ADAM_SA, True),
        ("adam", ADMIN, True),
        (None, ADAM, False),  # shared: admin-only
        (None, ADMIN, True),
    ],
)
def test_only_the_owner_or_an_admin_applies_to_an_agent(
    client,
    db,
    wiring,
    callers: Callers,
    owner: str | None,
    principal: Principal,
    allowed: bool,
) -> None:
    """Any apply to an agent that exists, changed or not, and rollback."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3, owner=owner)
    db.set_current_version.return_value = True
    _call_as(client, callers, principal)
    requests = [
        client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR)),
        client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR, ref="x")),
        client.post("/agents/order-holds/versions/2/current"),
    ]
    if allowed:
        assert [r.status_code for r in requests] == [200, 200, 200]
        return
    assert [r.status_code for r in requests] == [403, 403, 403]
    assert {r.json()["error_id"] for r in requests} == {"not_agent_owner"}
    db.upsert_config.assert_not_called()
    db.set_current_version.assert_not_called()
    assert wiring.bindings.reconfirmed == []
    # A diff writes nothing: anyone may preview.
    assert client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_DIR)).is_success


def test_a_refusal_names_the_owner(client, db, callers: Callers) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    _call_as(client, callers, EVE)
    resp = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR))
    assert resp.json() == {
        "detail": "order-holds is owned by adam: only its owner or an admin may change it",
        "error_id": "not_agent_owner",
    }


def test_diff_answers_like_apply_without_writing(client, db) -> None:
    resp = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert body["version"] is None
    assert body["bind_command"] == "ixora agents bind order-holds <connection>"
    db.create_component_with_config.assert_not_called()
    db.upsert_config.assert_not_called()


def test_diff_names_the_scope_each_skill_and_toolkit_resolved_to(
    client, db, callers: Callers, monkeypatch
) -> None:
    """adam has his own ``ops`` skill and ``github`` toolkit; eve gets the
    instance ones."""
    from datetime import UTC, datetime

    from skills.store import SkillRecord
    from toolkits.service import WEB_TOOLKIT

    def skill(scope: str, owner: str | None, version: int) -> SkillRecord:
        return SkillRecord(
            id=f"{scope}-{version}",
            name="ops",
            version=version,
            scope=scope,  # type: ignore[arg-type]
            owner=owner,
            description="d",
            instructions="i",
            frontmatter={},
            files={"SKILL.md": "x"},
            content_hash="h",
            created_at=datetime(2026, 9, 24, tzinfo=UTC),
        )

    skills = {("personal", "adam"): skill("personal", "adam", 2)}
    skills[("instance", None)] = skill("instance", None, 1)

    class Store:
        def resolve(self, name, *, person, scope=None):
            for key in (("personal", person), ("instance", None)):
                if scope in (None, key[0]) and key in skills:
                    return key
            return None

        def get(self, name, *, scope, owner=None, version=None):
            return skills.get((scope, owner))

    def toolkit(scope: str, owner: str | None, host: str) -> Any:
        return replace(
            WEB_TOOLKIT,
            id=uuid4(),
            name="github",
            scope=scope,
            owner=owner,
            builtin=False,
            host=host,
        )

    class Toolkits:
        def get(self, principal, name, *, scope=None):
            if name == "web":
                return WEB_TOOLKIT
            if principal.name == "adam" and scope in (None, "personal"):
                return toolkit("personal", "adam", "api.githubcopilot.com")
            return toolkit("instance", None, "ghe.acmedev.example.com")

    monkeypatch.setattr("skills.router.get_skills_store", Store)
    monkeypatch.setattr("toolkits.service.get_toolkits_service", Toolkits)
    body = load_bundle(ORDER_HOLDS_FILE)
    body["manifest"]["skills"] = ["ops"]
    body["manifest"]["tools"]["toolkits"] = ["github", "web"]

    adam = client.post("/manifests:diff", json=body).json()
    assert adam["skills"] == [
        {"name": "ops", "scope": "personal", "owner": "adam", "version": 2}
    ]
    assert adam["toolkits"] == [
        {
            "name": "github",
            "scope": "personal",
            "owner": "adam",
            "host": "api.githubcopilot.com",
            "builtin": False,
        },
        {
            "name": "web",
            "scope": "builtin",
            "owner": None,
            "host": "search.parallel.ai",
            "builtin": True,
        },
    ]

    _call_as(client, callers, EVE)
    eve = client.post("/manifests:diff", json=body).json()
    assert eve["skills"] == [
        {"name": "ops", "scope": "instance", "owner": None, "version": 1}
    ]
    assert [(t["scope"], t["owner"], t["host"]) for t in eve["toolkits"]] == [
        ("instance", None, "ghe.acmedev.example.com"),
        ("builtin", None, "search.parallel.ai"),
    ]


def test_reapply_of_the_same_definition_is_unchanged(client, db, wiring) -> None:
    _as_current(
        db, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0", commit="aaa1111"), version=3
    )
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    resp = client.post(
        "/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR, ref="main", commit="beef")
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["action"], body["version"], body["previous_version"]) == (
        "unchanged",
        3,
        3,
    )
    # The source is the running version's, not this bundle's.
    stamp = {"ref": "v1.0.0", "commit": "aaa1111", "dirty": False}
    assert (body["source"], body["previous_source"]) == (stamp, stamp)
    assert (body["unbound"], body["bind_command"]) == ([], None)
    # An unchanged apply writes nothing, so it checks nothing.
    assert body["checks"] == body["findings"] == body["references"] == []
    assert body["suggested_requires"] == {}
    db.upsert_config.assert_not_called()
    assert wiring.checked == []


def test_a_diff_of_an_unchanged_definition_still_derives_requires(
    client, db, wiring
) -> None:
    """The profile step reads suggested_requires from an agent applied earlier."""
    body = load_bundle(ORDER_HOLDS_DIR)
    _as_current(db, body, version=3)
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    wiring.bindings.surface = _surface(body)

    result = client.post("/manifests:diff", json=body).json()

    assert (result["action"], result["version"]) == ("unchanged", 3)
    assert set(result["suggested_requires"]) == {"inspect", "release"}
    # (The fake parser names each statement's first table only.)
    assert [(r["tool"], r["object"]) for r in result["references"]] == [
        ("customer_credit", "ORDLIB.CUSTMAS"),
        ("list_holds", "ORDLIB.ORDHDR"),
        ("order_history", "ORDLIB.HOLDLOG"),
    ]
    # No authority changed: no findings.
    assert result["findings"] == [] and wiring.checked == []


def test_authority_change_writes_a_version_with_findings(client, db, wiring) -> None:
    """J4: line_items reads ORDDTL; inspect is bound and lacks the grant."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0"), version=3)
    wiring.bindings.bound = {"inspect": uuid4()}
    body = load_bundle(ORDER_HOLDS_DIR, ref="v1.1.0", commit="c0ffee")
    body["files"]["tools/holds.yaml"] += _LINE_ITEMS
    body["manifest"]["profiles"]["inspect"]["requires"]["objects"].append(
        {"object": "ORDLIB/ORDDTL", "type": "*FILE", "authority": "*USE"}
    )
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["action"] == "updated"
    assert (result["version"], result["previous_version"]) == (4, 3)
    assert (result["source"], result["previous_source"]) == (
        {"ref": "v1.1.0", "commit": "c0ffee", "dirty": False},
        {"ref": "v1.0.0", "commit": None, "dirty": False},
    )
    assert result["changes"] == [
        {"class": "surface", "summary": "+ line_items (inspect)"},
        {"class": "authority", "summary": "+ ORDLIB/ORDDTL *FILE *USE → inspect"},
    ]
    assert result["findings"] == [
        {
            "slot": "inspect",
            "kind": "object",
            "target": "ORDLIB/ORDDTL",
            "required": "*USE",
            "status": "missing",
            "fix": _GRANT,
        }
    ]
    # Only the bound slot whose requires changed is checked as its user.
    assert [slot for slot, _ in wiring.checked] == ["inspect"]
    assert wiring.checked[0][1]["objects"][-1]["object"] == "ORDLIB/ORDDTL"
    assert result["unbound"] == ["release"]
    assert (
        result["bind_command"] == "ixora agents bind order-holds release=<connection>"
    )
    assert [c["slot"] for c in result["checks"]] == ["release"]  # inspect is clean
    kwargs = db.upsert_config.call_args.kwargs
    assert kwargs["expected_current_version"] == 3
    assert "label" not in kwargs
    assert (kwargs["notes"], kwargs["stage"]) == ("c0ffee", "published")


def test_content_change_needs_no_authority_check(client, db, wiring) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0"), version=3)
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    body = load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0")  # the same ref again
    body["files"]["instructions.md"] += "- Be terse.\n"
    result = client.post("/manifests:apply", json=body).json()
    assert result["changes"] == [
        {"class": "content", "summary": "instructions ~1 line"}
    ]
    assert result["source"]["ref"] == result["previous_source"]["ref"] == "v1.0.0"
    assert result["findings"] == [] and wiring.checked == []


def test_an_unusable_connection_is_reported_and_skipped(client, wiring) -> None:
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    wiring.connections.broken.add(wiring.bindings.bound["release"])

    result = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR)).json()
    release_id = wiring.bindings.bound["release"]
    assert result["checks"] == [
        {
            "tool": None,
            "slot": "release",
            "level": "note",
            "message": "checks skipped: the bound connection is unusable: "
            f"connection {release_id} not found",
        }
    ]
    # First apply: every slot with requires is checked; the unusable one is skipped.
    assert [slot for slot, _ in wiring.checked] == ["inspect"]
    assert result["warnings"] == []


def _surface(body: dict[str, Any]) -> str:
    return definition_surface(compile_bundle(Bundle.model_validate(body)).config)


def test_an_apply_by_the_owner_keeps_their_bindings(client, db, wiring) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/holds.yaml"] += _LINE_ITEMS

    result = client.post("/manifests:apply", json=body).json()

    assert result["unbound"] == [] and result["warnings"] == []
    assert wiring.bindings.reconfirmed == [("adam", "order-holds")]
    # A diff writes nothing, so it reconfirms nothing.
    client.post("/manifests:diff", json=body)
    assert wiring.bindings.reconfirmed == [("adam", "order-holds")]


def test_an_unchanged_apply_keeps_the_running_versions_surface(
    client, db, wiring
) -> None:
    """Nothing is written, so the owner reconfirms what runs: the stored
    config's surface, even where this compiler would build it differently."""
    body = load_bundle(ORDER_HOLDS_DIR)
    _as_current(db, body, version=3)
    stored = db.get_config.return_value["config"]
    stored["tools"] = [*stored["tools"], {"name": "older_builtin"}]
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}

    result = client.post("/manifests:apply", json=body).json()

    assert result["action"] == "unchanged"
    assert wiring.bindings.surfaces == [definition_surface(stored)]
    assert wiring.bindings.surfaces != [_surface(body)]


def test_a_surface_change_under_anothers_binding_unbinds_it(client, db, wiring) -> None:
    """eve bound both slots to v3; adam's apply adds a tool she never saw."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    wiring.bindings.surface = _surface(load_bundle(ORDER_HOLDS_DIR))
    for connection_id in wiring.bindings.bound.values():
        wiring.connections.owners[connection_id] = "eve"
    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["tools/holds.yaml"] += _LINE_ITEMS

    result = client.post("/manifests:apply", json=body).json()

    assert result["unbound"] == ["inspect", "release"]
    inspect = wiring.bindings.bound["inspect"]
    assert result["warnings"][0] == (
        f"profile 'inspect': eve's connection conn-{inspect} was bound to other "
        "tools; eve must bind it again"
    )
    assert wiring.checked == []


def test_checks_run_only_through_the_callers_own_connections(
    client, db, wiring, callers: Callers
) -> None:
    """A check runs as the connection's user: its answer is that profile's
    authority, which only its owner (or an admin) may probe."""
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    body = load_bundle(ORDER_HOLDS_DIR)
    wiring.bindings.surface = _surface(body)
    inspect = wiring.bindings.bound["inspect"]
    wiring.connections.owners[inspect] = "eve"

    result = client.post("/manifests:diff", json=body).json()

    assert result["unbound"] == []
    assert {
        "tool": None,
        "slot": "inspect",
        "level": "note",
        "message": f"checks skipped: conn-{inspect} belongs to eve",
    } in result["checks"]
    assert [slot for slot, _ in wiring.checked] == ["release"]

    wiring.checked.clear()
    _call_as(client, callers, ADMIN)
    client.post("/manifests:diff", json=body)
    assert [slot for slot, _ in wiring.checked] == ["inspect", "release"]


# --------------------------------------------------------------------------
# the applier's default connection
# --------------------------------------------------------------------------


def _note(slot: str, message: str) -> dict[str, Any]:
    return {"tool": None, "slot": slot, "level": "note", "message": message}


@pytest.mark.parametrize("path", ["/manifests:apply", "/manifests:diff"])
def test_the_appliers_default_runs_and_checks_unbound_slots(
    client, db, wiring, path
) -> None:
    """J1 with a default: runnable for adam at once; others need the bind."""
    wiring.connections.defaults["adam"] = uuid4()

    result = client.post(path, json=load_bundle(ORDER_HOLDS_DIR)).json()

    assert result["unbound"] == ["inspect", "release"]
    assert result["bind_command"] == (
        "ixora agents bind order-holds inspect=<connection> release=<connection>"
    )
    assert result["default_connection"] == "adam@acmedev"
    assert result["defaulted"] == ["inspect", "release"]
    # Checked through adam's own default: static checks and authority.
    assert result["checks"][:2] == [
        _note(
            "inspect",
            "profile 'inspect' is not bound: checked through your default "
            "connection adam@acmedev",
        ),
        _note(
            "release",
            "profile 'release' is not bound: checked through your default "
            "connection adam@acmedev",
        ),
    ]
    assert not any(
        "its tools were not checked" in c["message"] for c in result["checks"]
    )
    assert [slot for slot, _ in wiring.checked] == ["inspect", "release"]
    assert [f["slot"] for f in result["findings"]] == ["inspect", "release"]
    assert not any("*ALLOBJ" in c["message"] for c in result["checks"])


def test_findings_checked_as_allobj_carry_a_note(client, wiring) -> None:
    """adam's default has *ALLOBJ: every object check passes for it."""
    default = wiring.connections.defaults["adam"] = uuid4()
    wiring.connections.allobj.add(default)

    result = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_DIR)).json()

    assert [c["message"] for c in result["checks"] if "*ALLOBJ" in c["message"]] == [
        f"profile '{slot}' was checked as ADAM (adam@acmedev), which has *ALLOBJ: "
        "every object check passes, so these findings say nothing about least "
        "privilege. Check it under a profile without *ALLOBJ."
        for slot in ("inspect", "release")
    ]


def test_a_bound_slot_keeps_its_binding_beside_the_default(client, wiring) -> None:
    wiring.connections.defaults["adam"] = uuid4()
    wiring.bindings.bound = {"inspect": uuid4()}
    result = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_DIR)).json()
    assert (result["unbound"], result["defaulted"]) == (["release"], ["release"])


def test_an_unusable_default_skips_the_checks(client, wiring) -> None:
    default = wiring.connections.defaults["adam"] = uuid4()
    wiring.connections.broken.add(default)

    result = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_DIR)).json()

    assert result["defaulted"] == ["inspect", "release"]
    assert result["checks"] == [
        _note(
            slot,
            "checks skipped: your default connection adam@acmedev is unusable: "
            f"connection {default} not found",
        )
        for slot in ("inspect", "release")
    ]
    assert wiring.checked == []


def test_an_unchanged_apply_keeps_the_author(
    client, db, wiring, callers: Callers
) -> None:
    """eve (an admin) applied the running version of adam's agent; adam's
    identical re-apply writes nothing, so it stays eve's and adam's default
    does not run it."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    db.get_config.return_value["config"]["metadata"]["ixora"]["applied_by"] = "eve"
    wiring.connections.defaults["adam"] = uuid4()

    result = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR)).json()

    assert result["action"] == "unchanged"
    assert (result["default_connection"], result["defaulted"]) == (
        "adam@acmedev",
        [],
    )
    assert result["covered"] is False
    assert result["unbound"] == ["inspect", "release"]
    assert result["warnings"] == [
        "the running version was applied by eve, so your default connection "
        "does not run its unbound profiles"
    ]
    db.upsert_config.assert_not_called()

    # Its author's re-apply is unchanged too, and her default runs it.
    wiring.connections.defaults["eve"] = uuid4()
    _call_as(client, callers, replace(EVE, role="admin", is_admin=True))
    result = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR)).json()
    assert (result["action"], result["defaulted"]) == (
        "unchanged",
        ["inspect", "release"],
    )
    assert result["covered"] is True
    assert result["warnings"] == []


@pytest.mark.parametrize(
    ("author", "warning"),
    [
        (None, "the running version records no author"),
        ("eve", "the running version was applied by eve"),
    ],
)
def test_without_a_default_an_unchanged_apply_says_a_default_would_not_help(
    client, db, author: str | None, warning: str
) -> None:
    """adam has no default: setting one does not make a version he did not
    apply runnable for him, so the result must not point him at it."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    stamp = db.get_config.return_value["config"]["metadata"]["ixora"]
    stamp.pop("applied_by", None)
    if author is not None:
        stamp["applied_by"] = author

    result = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR)).json()

    assert (result["action"], result["default_connection"]) == ("unchanged", None)
    assert result["covered"] is False
    assert result["warnings"] == [
        f"{warning}, so your default connection does not run its unbound profiles"
    ]


def test_model_warning_is_reported(client) -> None:
    body = load_bundle(ORDER_HOLDS_FILE)
    body["manifest"]["model"] = "openai:gpt-4o"
    result = client.post("/manifests:diff", json=body).json()
    assert result["warnings"][0].startswith("model 'openai:gpt-4o' is not in")


# --------------------------------------------------------------------------
# conflicts and errors
# --------------------------------------------------------------------------


def test_expected_version_must_be_current(client, db) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    body = load_bundle(ORDER_HOLDS_DIR, expected_version=2)
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 409
    assert resp.json() == {
        "detail": "Expected version 2 of 'order-holds' to be current, but it is 3: "
        "another apply landed first.",
        "error_id": "version_conflict",
        "current_version": 3,
    }
    db.upsert_config.assert_not_called()

    db.get_component.return_value = None
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 409
    assert resp.json()["detail"].endswith("but the agent does not exist.")
    db.create_component_with_config.assert_not_called()


def test_a_concurrent_write_is_a_conflict(client, db) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3)
    db.upsert_config.side_effect = ComponentVersionConflictError(
        "Component order-holds current version is 4, expected 3"
    )
    body = load_bundle(ORDER_HOLDS_DIR)
    body["files"]["instructions.md"] += "x\n"
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "version_conflict"
    assert resp.json()["current_version"] == 3
    assert "expected 3" in resp.json()["detail"]


def test_ids_of_other_components_are_refused(client, db) -> None:
    db.get_component.return_value = {
        "component_type": "agent",
        "current_version": 1,
        "deleted_at": None,
        "metadata": {"studio": {}},
    }
    resp = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "agent_id_taken"
    assert "was not defined by a manifest" in resp.json()["detail"]

    db.get_component.return_value = {"deleted_at": 1700000000, "metadata": {}}
    resp = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "agent_archived"
    assert "is archived" in resp.json()["detail"]
    assert resp.json()["current_version"] is None


@pytest.mark.parametrize("deleted_at", [None, 1700000000])
def test_another_members_hidden_id_is_refused_without_telling_why(
    client, db, deleted_at
) -> None:
    """F38: a draft or archived row agno's catalog rule hides from adam gets
    the same vague answer, whether it is live or archived."""
    hidden = {
        "component_type": "team",
        "current_version": None,
        "deleted_at": deleted_at,
        "metadata": {},
        "user_id": "eve",
    }

    def get_component(agent_id, user_id=None, include_deleted=False):
        return hidden if user_id is None else None

    db.get_component.side_effect = get_component
    resp = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "agent_id_taken"
    assert resp.json()["detail"] == "'order-holds' is not available; choose another id."
    assert resp.json()["current_version"] is None


def test_the_id_of_a_code_defined_agent_is_refused(client, db, monkeypatch) -> None:
    monkeypatch.setattr(apply_mod, "code_components", lambda agent_id: [object()])
    resp = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 409
    assert resp.json()["error_id"] == "agent_id_taken"
    assert "code-defined agent" in resp.json()["detail"]
    db.get_component.assert_not_called()


def test_invalid_bundles(client) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    del body["files"]["tools/release.yaml"]
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 400
    assert resp.json() == {
        "detail": "tools.ibmi_files[tools/release.yaml]: 'tools/release.yaml' is "
        "not in the bundle.",
        "error_id": "manifest_invalid",
    }
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["stage"] = "draft"
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"
    assert (
        "body.manifest.stage: Extra inputs are not permitted" in (resp.json()["detail"])
    )


def test_a_diff_refuses_yaml_aliases_before_expanding_them(client) -> None:
    """Aliased YAML loads small and expands when the definition is serialized:
    nine levels of nine is under a kilobyte and about 390 million values."""
    levels = "".join(
        f"      l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 4)}]\n" for n in range(1, 4)
    )
    tool_file = (
        "tools:\n"
        "  rows:\n"
        "    description: Rows of one table\n"
        "    statement: SELECT * FROM APPLIB.T\n"
        "    metadata:\n"
        "      l0: &l0 [x, x, x, x]\n" + levels
    )
    body = {
        "manifest": {
            "kind": "Agent",
            "id": "t-agent",
            "name": "T Agent",
            "tools": {"ibmi_files": ["t.yaml"]},
        },
        "files": {"t.yaml": tool_file},
    }
    resp = client.post("/manifests:diff", json=body)
    assert resp.status_code == 400
    assert resp.json()["error_id"] == "manifest_invalid"
    assert (
        "anchors and aliases (&name, *name) are not allowed" in (resp.json()["detail"])
    )


@pytest.mark.parametrize("agent_id", ["superagent", "os-manager-internal"])
def test_an_id_agno_reserves_is_refused(client, db, agent_id: str) -> None:
    """agno 3.2 reserves its manager ids even with the managers off: a
    component stored under one would never load, run or list."""
    body = load_bundle(ORDER_HOLDS_FILE)
    body["manifest"]["id"] = agent_id
    resp = client.post("/manifests:apply", json=body)
    assert resp.status_code == 422
    assert resp.json()["error_id"] == "invalid_request"
    assert f"'{agent_id}' is reserved by agno" in resp.json()["detail"]
    db.create_component_with_config.assert_not_called()


def test_routes_need_a_principal(db, wiring, monkeypatch) -> None:
    stub_platform(monkeypatch)
    app = FastAPI()
    app.include_router(manifest_router)
    bare = TestClient(app)
    resp = bare.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 401
    assert resp.json()["error_id"] == "authentication_required"
    assert bare.get("/agents/order-holds/versions").status_code == 401
    assert bare.get("/manifests/schema").status_code == 200


def test_manifest_schema_route(client) -> None:
    schema = client.get("/manifests/schema").json()
    assert schema["title"] == "Ixora agent manifest (ixora/v2)"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"kind", "id", "name"}
    assert {"profiles", "tools", "skills"} <= set(schema["properties"])
    assert not {"stage", "db"} & set(schema["properties"])


# --------------------------------------------------------------------------
# versions and rollback
# --------------------------------------------------------------------------


def _config(commit: str | None, dirty: bool | None) -> dict[str, Any]:
    source = {"ref": "main", "commit": commit, "dirty": dirty}
    return {"name": "Order Holds", "metadata": {"ixora": {"source": source}}}


# A version records no model preferences unless its manifest named them.
_NO_MODELS = {"model": None, "reasoning_model": None, "followup_model": None}


def test_versions_lists_history_with_git_source(client, db) -> None:
    db.get_component.return_value = {"current_version": 1}
    db.list_configs.return_value = [
        {
            "version": 3,
            "label": "main",  # an agno label an earlier apply wrote: not shown
            "stage": "draft",
            "created_at": 1790000200,
            "config": _config("c3", False),
        },
        {
            "version": 2,
            "stage": "published",
            "created_at": 1790000100,
            "config": _config("b2", True),
        },
        {
            "version": 1,
            "stage": "published",
            "created_at": 1790000000,
            "config": {"name": "Studio-made"},
        },
    ]
    resp = client.get("/agents/order-holds/versions")
    assert resp.status_code == 200, resp.text
    # Every row, whatever its stage, with its git source.
    assert resp.json() == [
        {
            "version": 3,
            "stage": "draft",
            "ref": "main",
            "commit": "c3",
            "dirty": False,
            "created_at": "2026-09-21T14:16:40Z",
            "current": False,
            **_NO_MODELS,
        },
        {
            "version": 2,
            "stage": "published",
            "ref": "main",
            "commit": "b2",
            "dirty": True,
            "created_at": "2026-09-21T14:15:00Z",
            "current": False,
            **_NO_MODELS,
        },
        {
            "version": 1,
            "stage": "published",
            "ref": None,
            "commit": None,
            "dirty": None,
            "created_at": "2026-09-21T14:13:20Z",
            "current": True,
            **_NO_MODELS,
        },
    ]
    db.list_configs.assert_called_once_with("order-holds", include_config=True)


def test_versions_show_each_versions_model_preferences(client, db) -> None:
    db.get_component.return_value = {"current_version": 2}
    roles = {
        "model": "anthropic:claude-sonnet-4-6",
        "reasoning_model": "openai:o3",
        "followup_model": "anthropic:claude-haiku-4-5",
    }
    db.list_configs.return_value = [
        {
            "version": 2,
            "stage": "published",
            "created_at": 1790000100,
            "config": {**_config("b2", False), "ixora_definition": roles},
        },
        {
            "version": 1,
            "stage": "published",
            "created_at": 1790000000,
            "config": {**_config("a1", False), "ixora_definition": {"model": None}},
        },
    ]
    resp = client.get("/agents/order-holds/versions")
    assert resp.status_code == 200, resp.text
    [two, one] = resp.json()
    assert {k: two[k] for k in roles} == roles
    assert {k: one[k] for k in roles} == dict.fromkeys(roles)


def test_versions_of_an_unknown_agent_404(client, db) -> None:
    resp = client.get("/agents/ghost/versions")
    assert resp.status_code == 404
    assert resp.json() == {
        "detail": "Agent 'ghost' not found",
        "error_id": "agent_not_found",
    }


def test_rollback_moves_current_and_the_row_identity(client, db, wiring) -> None:
    db.get_component.return_value = {"current_version": 4, "user_id": "adam"}
    db.set_current_version.return_value = True
    source = {"ref": "v1.0.0", "commit": "aaa1111", "dirty": False}
    metadata = {"a": 1, "ixora": {"source": source}}
    db.get_config.return_value = {
        "version": 3,
        "config": {"name": "Order Holds", "description": "", "metadata": metadata},
    }
    resp = client.post("/agents/order-holds/versions/3/current")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "agent_id": "order-holds",
        "version": 3,
        "previous_version": 4,
        "source": source,
    }
    db.set_current_version.assert_called_once_with("order-holds", 3)
    db.upsert_component.assert_called_once_with(
        component_id="order-holds",
        name="Order Holds",
        description="",
        metadata=metadata,
    )
    # The caller chose version 3: their own bindings cover it.
    assert wiring.bindings.reconfirmed == [("adam", "order-holds")]


@pytest.mark.parametrize(
    ("principal", "found"),
    [(ADAM, True), (ADMIN, True), (EVE, False), (ADAM_SA, False)],
)
def test_a_draft_is_its_owners_on_versions_and_rollback(
    client, db, wiring, callers: Callers, principal: Principal, found: bool
) -> None:
    """As on agno's routes: another caller's draft is not found, its history
    unread and nothing made current. adam's own account is another caller:
    the draft is adam's, not sa:ci-nightly's."""

    def get_component(agent_id, component_type=None, user_id=None):
        # agno's catalog rule for a draft: its owner, or an unscoped caller.
        draft = {"current_version": None, "user_id": "adam"}
        return draft if user_id in (None, "adam") else None

    db.get_component.side_effect = get_component
    db.set_current_version.side_effect = ValueError(
        "Cannot set draft config as current"
    )
    scopes = ["agents:read", *SA_SCOPES] if principal.via else None
    client.headers.update(callers.headers(principal, scopes))

    responses = [
        client.get("/agents/order-holds/versions"),
        client.post("/agents/order-holds/versions/1/current"),
    ]

    if found:
        assert [r.status_code for r in responses] == [200, 400]
        return
    assert [(r.status_code, r.json()["error_id"]) for r in responses] == [
        (404, "agent_not_found")
    ] * 2
    db.list_configs.assert_not_called()
    db.set_current_version.assert_not_called()


@pytest.mark.parametrize(
    ("principal", "owner", "stages"),
    [
        (ADAM, "adam", ["draft", "published"]),
        (ADMIN, "adam", ["draft", "published"]),
        (EVE, "adam", ["published"]),
        # adam's own account: the agent is adam's, not sa:ci-nightly's.
        (ADAM_SA, "adam", ["published"]),
        (EVE, None, ["draft", "published"]),
    ],
)
def test_a_published_agents_draft_versions_are_its_owners(
    client,
    db,
    callers: Callers,
    principal: Principal,
    owner: str | None,
    stages: list[str],
) -> None:
    """As agno's ``GET /components/{id}/configs``: every caller who sees a
    published agent reads its published versions, and only its owner, an
    admin, or anyone for an unowned agent reads its draft versions."""
    db.get_component.return_value = {"current_version": 1, "user_id": owner}
    db.list_configs.return_value = [
        {"version": 2, "stage": "draft", "created_at": 1790000100, "config": {}},
        {"version": 1, "stage": "published", "created_at": 1790000000, "config": {}},
    ]
    scopes = ["agents:read", *SA_SCOPES] if principal.via else None
    client.headers.update(callers.headers(principal, scopes))

    resp = client.get("/agents/order-holds/versions")

    assert resp.status_code == 200, resp.text
    assert [v["stage"] for v in resp.json()] == stages


def test_rollback_refusals(client, db) -> None:
    assert client.post("/agents/ghost/versions/1/current").status_code == 404
    db.get_component.return_value = {"current_version": 4, "user_id": "adam"}
    db.set_current_version.return_value = False
    resp = client.post("/agents/order-holds/versions/9/current")
    assert resp.status_code == 404
    assert resp.json() == {
        "detail": "Agent 'order-holds' has no version 9",
        "error_id": "version_not_found",
    }
    db.set_current_version.side_effect = ValueError(
        "Cannot set draft config as current"
    )
    resp = client.post("/agents/order-holds/versions/5/current")
    assert resp.status_code == 400
    assert resp.json()["error_id"] == "invalid_version"
    assert "draft" in resp.json()["detail"]
