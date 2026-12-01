"""Manifest apply on real Postgres, next to agno's real components router.

Drives what ``ixora agents apply | diff | versions | rollback`` do over HTTP
and checks what lands in agno's component store: a published version per
changed definition, its git source, compare-and-set, rollback, the definition
guard on agno's own edit routes, who applied each version, who owns the agent
(and may change it, as agno's own routes decide), the stored agent loading
with its slot wiring, and the requires a diff derives. Bindings are another
unit's; they are faked as "nothing bound" here, and the IBM i behind the
applier's default connection is faked where a test needs one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent.agent import get_agent_by_id
from agno.db.base import ComponentType
from agno.os.routers.components import get_components_router
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

import app._agent_load  # noqa: F401  — installs the from_dict patch
import app.manifest.apply as apply_mod
import app.manifest.checks as checks_mod
import app.manifest.guard as guard_mod
import runtime.authority as authority_mod
from app.manifest import manifest_router
from app.manifest.guard import DefinitionGuardMiddleware
from auth.dependencies import current_principal
from auth.principals import Principal
from app.manifest.checks import PARSE_STATEMENT
from auth.scopes import ADMIN_SCOPE
from runtime.agents import AUTHOR_KEY, ixora_metadata
from runtime.authority import SYSTEM_TABLE_NAMES
from runtime.bindings import Binding, BindingsService
from tests.fixtures.manifests import ORDER_HOLDS_DIR, load_bundle
from tests.integration.conftest import add_principal

AGENT = "order-holds"


class _Unbound(BindingsService):
    """The real service with no slot bound; records forgotten agents."""

    def __init__(self) -> None:
        super().__init__()
        self.forgotten: list[str] = []

    def rows(self, agent_id: str) -> dict[str, Binding]:
        return {}

    def forget_agent(self, agent_id: str) -> None:
        self.forgotten.append(agent_id)


@pytest.fixture
def agno_db(test_engine, bound_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    db = get_postgres_db()
    db.delete_component(AGENT, hard_delete=True)  # a previous failed run
    yield db
    db.delete_component(AGENT, hard_delete=True)


@pytest.fixture
def bindings(monkeypatch) -> _Unbound:
    fake = _Unbound()
    monkeypatch.setattr(apply_mod, "get_bindings_service", lambda: fake)
    monkeypatch.setattr(guard_mod, "get_bindings_service", lambda: fake)
    return fake


@pytest.fixture
def caller() -> SimpleNamespace:
    """Who applies; tests may swap the principal and set the ``request.state``
    agno scopes callers by (none: user isolation off)."""
    return SimpleNamespace(
        principal=Principal(id=uuid4(), name="adam", role="member", is_admin=False),
        state={},
    )


def _scoped(user_id: str, *, admin: bool = False) -> dict[str, Any]:
    """``request.state`` of a caller under user isolation, as agno reads it."""
    return {
        "user_id": user_id,
        "scopes": [ADMIN_SCOPE] if admin else ["components:write"],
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
def client(agno_db, bindings, caller) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
    from registry import create_registry

    app = FastAPI()
    app.include_router(manifest_router)
    app.include_router(get_components_router(os_db=agno_db, registry=create_registry()))
    app.add_middleware(DefinitionGuardMiddleware)
    app.add_middleware(_State, caller=caller)
    app.dependency_overrides[current_principal] = lambda: caller.principal
    with TestClient(app) as test_client:
        yield test_client


def apply(client: TestClient, body: dict[str, Any], *, dry_run: bool = False) -> Any:
    resp = client.post("/manifests:diff" if dry_run else "/manifests:apply", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def edited(ref: str, commit: str) -> dict[str, Any]:
    body = load_bundle(ORDER_HOLDS_DIR, ref=ref, commit=commit)
    body["files"]["instructions.md"] += "- Be terse.\n"
    return body


V1 = {"ref": "v1.0.0", "commit": "aaa1111", "dirty": False}


def test_apply_diff_versions_and_rollback(client, agno_db) -> None:
    created = apply(
        client, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0", commit="aaa1111")
    )
    assert (created["action"], created["version"], created["source"]) == (
        "created",
        1,
        V1,
    )
    assert created["previous_source"] is None
    assert created["unbound"] == ["inspect", "release"]

    row = agno_db.get_component(AGENT)
    assert row["current_version"] == 1
    assert row["name"] == "Order Holds"
    assert row["user_id"] is None  # no caller identity (isolation off): no owner
    assert row["metadata"]["ixora"]["managed_by"] == "manifest"
    stored = agno_db.get_config(AGENT, version=1)
    # No agno label: the git source lives in the version's stamp.
    assert (stored["stage"], stored["label"], stored["notes"]) == (
        "published",
        None,
        "aaa1111",
    )
    assert stored["config"]["ixora_definition"]["id"] == AGENT

    # Same definition from another commit: nothing to write; the running
    # version keeps its source.
    again = apply(client, load_bundle(ORDER_HOLDS_DIR, ref="main", commit="bbb2222"))
    assert (again["action"], again["version"], again["source"]) == (
        "unchanged",
        1,
        V1,
    )

    # diff shows the change and writes nothing.
    preview = apply(client, edited("v1.0.0", "ccc3333"), dry_run=True)
    assert (preview["action"], preview["version"], preview["previous_version"]) == (
        "updated",
        None,
        1,
    )
    assert preview["changes"] == [
        {"class": "content", "summary": "instructions ~1 line"}
    ]
    assert agno_db.get_component(AGENT)["current_version"] == 1

    # apply writes version 2 from the same ref: each version names its commit.
    updated = apply(client, edited("v1.0.0", "ccc3333"))
    assert (updated["action"], updated["version"], updated["source"]) == (
        "updated",
        2,
        {**V1, "commit": "ccc3333"},
    )
    assert updated["previous_source"] == V1

    # An apply that expected version 1 lost the race.
    stale = client.post(
        "/manifests:apply", json={**edited("main", "ddd"), "expected_version": 1}
    )
    assert stale.status_code == 409
    assert stale.json()["current_version"] == 2

    versions = client.get(f"/agents/{AGENT}/versions").json()
    assert [
        (v["version"], v["stage"], v["ref"], v["commit"], v["current"])
        for v in versions
    ] == [
        (2, "published", "v1.0.0", "ccc3333", True),
        (1, "published", "v1.0.0", "aaa1111", False),
    ]
    assert all("label" not in v for v in versions)

    rolled = client.post(f"/agents/{AGENT}/versions/1/current").json()
    assert rolled == {
        "agent_id": AGENT,
        "version": 1,
        "previous_version": 2,
        "source": V1,
    }
    assert agno_db.get_component(AGENT)["current_version"] == 1

    # Re-applying the newer source after a rollback compares with version 1.
    forward = apply(client, edited("main", "eee5555"))
    assert (forward["action"], forward["version"], forward["previous_version"]) == (
        "updated",
        3,
        1,
    )


def test_manifest_agents_are_read_only_through_agno_routes(
    client, agno_db, bindings
) -> None:
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    config = agno_db.get_config(AGENT, version=1)["config"]
    refused = [
        client.patch(f"/components/{AGENT}", json={"name": "Renamed"}),
        client.post(
            f"/components/{AGENT}/configs",
            json={"config": config, "stage": "published"},
        ),
        client.patch(f"/components/{AGENT}/configs/1", json={"notes": "x"}),
    ]
    assert [r.status_code for r in refused] == [409, 409, 409]
    assert "defined by a manifest" in refused[0].json()["detail"]
    assert agno_db.get_component(AGENT)["name"] == "Order Holds"

    resp = client.post(f"/components/{AGENT}/configs/1/set-current")
    assert resp.status_code == 200, resp.text

    assert client.delete(f"/components/{AGENT}").status_code == 204
    assert bindings.forgotten == [AGENT]
    archived = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR))
    assert archived.status_code == 409
    assert "is archived" in archived.json()["detail"]


def test_an_id_taken_by_another_component_is_refused(client, agno_db) -> None:
    agno_db.create_component_with_config(
        component_id=AGENT,
        component_type=ComponentType.AGENT,
        name="Studio-made",
        config={"name": "Studio-made", "instructions": "x"},
        stage="published",
    )
    resp = client.post("/manifests:apply", json=load_bundle(ORDER_HOLDS_DIR))
    assert resp.status_code == 409
    assert "was not defined by a manifest" in resp.json()["detail"]
    # The guard leaves components no manifest defines alone.
    assert client.patch(f"/components/{AGENT}", json={"name": "S"}).status_code == 200


def test_the_stored_agent_loads_with_its_slot_wiring(client, agno_db) -> None:
    from registry import create_registry

    apply(client, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0"))
    agent = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert agent is not None
    assert str(agent.instructions).startswith("You manage order holds")
    deps = agent.dependencies or {}
    assert deps["ibmi_tool_profiles"]["release_hold"] == "release"
    assert [p["name"] for p in deps["ibmi_profiles"]] == ["inspect", "release"]
    assert "release_hold:" in deps["ibmi_tools"]
    # release_hold writes, so it runs through run_write_tool, which confirms.
    tools = {getattr(tool, "name", None): tool for tool in agent.tools or []}
    assert tools["run_write_tool"].requires_confirmation is True
    # The small stamp travels with the agent (and its runs); the definition
    # stays in the stored config only.
    stamp = (agent.metadata or {})["ixora"]
    assert stamp["source"]["ref"] == "v1.0.0"
    assert set(stamp) == {
        "manifest",
        "managed_by",
        "digest",
        "source",
        "model_hint",
        "applied_by",
    }
    # Coverage reads who applied it from what the load stamped.
    assert deps[AUTHOR_KEY] == "adam"


def _author(agno_db: Any, version: int | None = None) -> Any:
    config = agno_db.get_config(AGENT, version=version)["config"]
    return ixora_metadata(config).get("applied_by")


def test_each_version_names_who_applied_it(client, agno_db, caller) -> None:
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert _author(agno_db) == "adam"
    assert agno_db.get_component(AGENT)["metadata"]["ixora"]["applied_by"] == "adam"

    # An identical apply by eve writes nothing: v1 stays adam's.
    caller.principal = Principal(id=uuid4(), name="eve", role="member", is_admin=False)
    same = apply(client, load_bundle(ORDER_HOLDS_DIR, ref="main", commit="beef"))
    assert (same["action"], same["version"]) == ("unchanged", 1)
    assert _author(agno_db) == "adam"

    changed = apply(client, edited("main", "c0ffee"))
    assert (changed["action"], changed["version"]) == ("updated", 2)
    assert (_author(agno_db), _author(agno_db, 1)) == ("eve", "adam")


def test_the_creator_owns_the_agent_and_agnos_rule_decides_who_changes_it(
    client, agno_db, caller
) -> None:
    caller.state = _scoped("adam")
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert agno_db.get_component(AGENT)["user_id"] == "adam"

    # eve may run and read it, not change it: ixora's routes and agno's own
    # set-current route refuse her alike.
    caller.principal = Principal(id=uuid4(), name="eve", role="member", is_admin=False)
    caller.state = _scoped("eve")
    refused = [
        client.post("/manifests:apply", json=edited("main", "c0ffee")),
        client.post(f"/agents/{AGENT}/versions/1/current"),
    ]
    assert [(r.status_code, r.json()["error_id"]) for r in refused] == [
        (403, "not_agent_owner")
    ] * 2
    agnos = client.post(f"/components/{AGENT}/configs/1/set-current")
    assert agnos.status_code == 403
    assert agnos.json()["detail"] == "Cannot modify component owned by another user"
    assert [c["version"] for c in agno_db.list_configs(AGENT)] == [1]

    # An admin may change it; the owner stays.
    caller.principal = Principal(id=uuid4(), name="root", role="admin", is_admin=True)
    caller.state = _scoped("root", admin=True)
    assert apply(client, edited("main", "c0ffee"))["version"] == 2
    assert agno_db.get_component(AGENT)["user_id"] == "adam"

    # So may its owner.
    caller.state = _scoped("adam")
    assert client.post(f"/agents/{AGENT}/versions/1/current").status_code == 200


def test_an_agent_a_service_account_applies_is_the_accounts(
    client, agno_db, caller
) -> None:
    """Its agno identity owns it: not even the account's owner may change it."""
    caller.state = _scoped("sa:ci-nightly")
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert agno_db.get_component(AGENT)["user_id"] == "sa:ci-nightly"
    # The person behind the account applied it: their default runs it.
    assert _author(agno_db) == "adam"

    caller.state = _scoped("adam")
    refused = client.post("/manifests:apply", json=edited("main", "c0ffee"))
    assert (refused.status_code, refused.json()["error_id"]) == (403, "not_agent_owner")


def test_only_manifest_apply_writes_the_stamp(client, agno_db) -> None:
    """The stamp decides whose default connection runs an agent: agno's own
    component routes refuse to write it."""
    stamp = {"ixora": {"managed_by": "manifest", "applied_by": "adam"}}
    config = {"name": "Forged", "instructions": "x", "metadata": stamp}
    forged = client.post(
        "/components",
        json={
            "name": "Forged",
            "component_id": AGENT,
            "component_type": "agent",
            "config": config,
            "stage": "published",
        },
    )
    assert (forged.status_code, forged.json()["error_id"]) == (400, "metadata_reserved")
    assert agno_db.get_component(AGENT) is None

    created = client.post(
        "/components",
        json={
            "name": "Studio-made",
            "component_id": AGENT,
            "component_type": "agent",
            "config": {"name": "Studio-made", "instructions": "x"},
            "stage": "published",
        },
    )
    assert created.status_code == 201, created.text
    restamped = client.post(
        f"/components/{AGENT}/configs", json={"config": config, "stage": "published"}
    )
    assert (restamped.status_code, restamped.json()["error_id"]) == (
        400,
        "metadata_reserved",
    )
    assert _author(agno_db) is None


def test_unbound_slots_follow_the_manifest_order(client, agno_db) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    profiles = body["manifest"]["profiles"]
    body["manifest"]["profiles"] = {"release": profiles["release"], **profiles}

    created = apply(client, body)

    assert created["unbound"] == ["release", "inspect"]
    assert created["bind_command"] == (
        "ixora agents bind order-holds release=<connection> inspect=<connection>"
    )
    deps = agno_db.get_config(AGENT)["config"]["dependencies"]
    assert [p["name"] for p in deps["ibmi_profiles"]] == ["release", "inspect"]


class _Default:
    """adam's default connection, and the IBM i behind it: statements parse
    to their first table (or the procedure they call), and ADAM holds every
    authority a check asks about."""

    def __init__(self, special_authorities: list[str]) -> None:
        self.connection = SimpleNamespace(
            id=uuid4(),
            name="adam@acmedev",
            user="ADAM",
            special_authorities=special_authorities,
        )

    def default(self, owner: Principal) -> Any:
        return self.connection if owner.name == "adam" else None

    def target(self, connection_id: Any, *, agent_id: str | None = None) -> Any:
        return SimpleNamespace(name="adam@acmedev", user="ADAM")

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        if sql == PARSE_STATEMENT:
            words = params[0].split()
            call = words[0] == "CALL"
            name = words[1].split("(")[0] if call else words[words.index("FROM") + 1]
            schema, _, obj = name.partition(".")
            kind, usage = ("PROC", "TARGET PROCEDURE") if call else ("TABLE", "QUERY")
            return [
                {"NAME_TYPE": kind, "SCHEMA": schema, "NAME": obj, "USAGE_TYPE": usage}
            ]
        if sql == SYSTEM_TABLE_NAMES:
            return []
        if "SYSROUTINES" in sql:
            return [{"EXTERNAL_NAME": "ORDLIB/RELEASE"}]
        return [{"RC": 1}]


@pytest.fixture
def default(monkeypatch) -> Callable[..., _Default]:
    def install(*special_authorities: str) -> _Default:
        fake = _Default(list(special_authorities))
        for module in (apply_mod, checks_mod, authority_mod):
            monkeypatch.setattr(module, "get_connections_service", lambda: fake)
        return fake

    return install


def _allobj(result: dict[str, Any]) -> list[str]:
    return [c["slot"] for c in result["checks"] if "*ALLOBJ" in c["message"]]


def test_a_diff_derives_requires_even_when_nothing_changed(
    client, agno_db, default
) -> None:
    default("*ALLOBJ", "*JOBCTL")

    created = apply(client, load_bundle(ORDER_HOLDS_DIR))
    # The first apply checks both slots through adam's default, which has
    # *ALLOBJ: every finding is ok, and a note says that proves nothing.
    assert {(f["slot"], f["status"]) for f in created["findings"]} == {
        ("inspect", "ok"),
        ("release", "ok"),
    }
    assert _allobj(created) == ["inspect", "release"]
    assert set(created["suggested_requires"]) == {"inspect", "release"}

    # An unchanged apply writes nothing and checks nothing.
    again = apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert again["action"] == "unchanged"
    assert (again["references"], again["suggested_requires"], again["checks"]) == (
        [],
        {},
        [],
    )

    # An unchanged diff still derives what the tools need; no authority
    # changed, so there are no findings and no *ALLOBJ note.
    preview = apply(client, load_bundle(ORDER_HOLDS_DIR), dry_run=True)
    assert preview["action"] == "unchanged"
    assert [(r["tool"], r["object"]) for r in preview["references"]] == [
        ("customer_credit", "ORDLIB.CUSTMAS"),
        ("list_holds", "ORDLIB.ORDHDR"),
        ("order_history", "ORDLIB.HOLDLOG"),
        ("release_hold", "ORDLIB.RELEASE_HOLD"),
    ]
    assert preview["suggested_requires"]["release"]["sql_privileges"] == [
        {"privilege": "EXECUTE", "on": "PROCEDURE ORDLIB.RELEASE_HOLD"}
    ]
    assert preview["findings"] == [] and _allobj(preview) == []


def test_findings_as_a_profile_without_allobj_carry_no_note(
    client, agno_db, default
) -> None:
    default("*JOBCTL")
    created = apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert created["findings"] and _allobj(created) == []


@pytest.fixture
def catalog(agno_db, bound_engine, no_provider_env):  # type: ignore[no-untyped-def]
    """The catalog, and the admin who changes it."""

    from runtime.models import ModelCatalog

    admin = Principal(id=uuid4(), name="admin", role="admin", is_admin=True)
    with bound_engine.begin() as tx:
        add_principal(tx, admin.id, "admin", "admin")
    return SimpleNamespace(service=ModelCatalog(), admin=admin)


def test_a_model_added_after_the_apply_runs_on_the_next_load(
    client, agno_db, catalog
) -> None:
    from registry import create_registry
    from runtime.models import default_model_id

    body = load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0")
    body["manifest"]["model"] = "openai:gpt-4.1-mini"
    apply(client, body)
    before = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert before.model.id == default_model_id().split(":", 1)[1]

    catalog.service.add(catalog.admin, "openai:gpt-4.1-mini")
    added = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert (type(added.model).__name__, added.model.id) == (
        "OpenAIResponses",
        "gpt-4.1-mini",
    )

    catalog.service.remove(catalog.admin, "openai:gpt-4.1-mini")
    removed = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert removed.model.id == default_model_id().split(":", 1)[1]


def test_aliased_tool_yaml_written_through_agnos_config_route_is_not_expanded(
    client, agno_db, caplog
) -> None:
    """An agent no manifest manages takes its config from agno's routes, past
    the manifest's and the builder's checks. Its stored ``ibmi_tools`` is read
    with YAML aliases refused, so it reads as no tools (and says so in the
    log); ``describe_tool`` reads the stored inventory, never the YAML."""
    import logging

    import yaml

    from agents.tools.ibmi.backends.mapepire import find_yaml_tool
    from agents.tools.ibmi.toolkit import IBMiToolkit
    from agents.tools.ibmi_studio_shared import _build_dependencies
    from registry import create_registry

    # Each level lists the one below four times; nine levels of nine would be
    # under a kilobyte and about 390 million values once written out.
    levels = "".join(
        f"      l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 4)}]\n" for n in range(1, 4)
    )
    aliased = (
        "tools:\n"
        "  rows:\n"
        "    metadata:\n"
        "      l0: &l0 [x, x, x, x]\n" + levels + "    description: Rows of one table\n"
        "    statement: SELECT * FROM APPLIB.T\n"
    )
    created = client.post(
        "/components",
        json={
            "name": "Studio-made",
            "component_id": AGENT,
            "component_type": "agent",
            "config": {"name": "Studio-made", "instructions": "x"},
            "stage": "published",
        },
    )
    assert created.status_code == 201, created.text
    config = {
        "name": "Studio-made",
        "instructions": "x",
        "dependencies": {
            "ibmi_toolsets": [],
            "ibmi_extra_tools": ["rows"],
            "ibmi_extra_inventory": [
                {"name": "rows", "description": "Rows of one table", "parameters": []}
            ],
            "ibmi_tools": aliased,
        },
    }
    stored = client.post(
        f"/components/{AGENT}/configs", json={"config": config, "stage": "published"}
    )
    assert stored.status_code == 201, stored.text

    agent = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert agent is not None
    assert agent.dependencies["ibmi_tools"] == aliased

    # Run time: run_tool and run_write_tool look the tool up in this string.
    with caplog.at_level(logging.WARNING):
        assert find_yaml_tool("rows", agent) is None
    assert (
        "ibmi: tool YAML agent.dependencies.ibmi_tools does not parse: anchors "
        "and aliases (&name, *name) are not allowed"
    ) in caplog.text

    # The builder's edit_agent re-derives the scope from the stored string.
    with pytest.raises(yaml.YAMLError, match="anchors and aliases"):
        _build_dependencies(AGENT, [], ibmi_tools_yaml=agent.dependencies["ibmi_tools"])

    # describe_tool answers from the stored inventory (JSON), not the YAML.
    described = IBMiToolkit().describe_tool(
        "rows", run_context=SimpleNamespace(session_state={}), agent=agent
    )
    assert described["ok"] is True, described
    assert described["data"] == {
        "name": "rows",
        "description": "Rows of one table",
        "parameters": [],
        "toolsets": [],
    }
