"""Manifest apply on real Postgres, next to agno's real components router.

Drives what ``ixora agents apply | diff | versions | rollback`` do over HTTP
and checks what lands in agno's component store: a published version per
changed definition, its git source, compare-and-set, rollback, the definition
guard on agno's own edit routes, who applied each version, who owns the agent
(and may change it, as agno's own routes decide), the stored agent loading
with its sources, and the requires a diff derives. The connections and
sources services are the real ones on Postgres: the order-holds fixture's two
ibmi sources name the instance connection ``acmedev``, whose IBM i is faked
(statements parse to their first table, and every authority is held).
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
import uvicorn
import yaml
from agno.agent.agent import get_agent_by_id
from agno.db.base import ComponentType
from agno.os.routers.components import get_components_router
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from starlette.types import ASGIApp, Receive, Scope, Send

import app._agent_load  # noqa: F401  — installs the from_dict patch
import app.manifest.apply as apply_mod
import app.manifest.checks as checks_mod
import runtime.authority as authority_mod
from app.manifest import manifest_router
from app.manifest.guard import DefinitionGuardMiddleware
from auth.dependencies import current_principal
from auth.principals import Principal
from app.manifest.checks import PARSE_STATEMENT
from auth.scopes import ADMIN_SCOPE
from runtime.agents import ixora_metadata
from runtime.authority import SYSTEM_TABLE_NAMES
from tests.fixtures.manifests import ORDER_HOLDS_DIR, load_bundle
from tests.integration.conftest import add_principal

AGENT = "order-holds"
ADAM = Principal(id=uuid4(), name="adam", role="member", is_admin=False)
EVE = Principal(id=uuid4(), name="eve", role="member", is_admin=False)
BEA = Principal(id=uuid4(), name="bea", role="member", is_admin=False)
ADMIN = Principal(id=uuid4(), name="admin", role="admin", is_admin=True)


class _IbmI:
    """The IBM i behind ``acmedev``: statements parse to their first table
    (or the procedure they call), and the profile holds every authority a
    check asks about."""

    def target(self, connection_id: Any, *, agent_id: str | None = None) -> Any:
        return SimpleNamespace(name="acmedev", user="AGENTSVC")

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
def stored(bound_engine, monkeypatch) -> SimpleNamespace:  # type: ignore[no-untyped-def]
    """adam, eve, bea and admin; admin's instance IBM i connection
    ``acmedev``; the real connections and sources services, with the IBM i
    behind ``acmedev`` faked by :class:`_IbmI` (``install`` swaps it)."""
    import os

    from pydantic import SecretStr

    import connections.service as connections_mod
    import sources.service as sources_mod
    from connections.service import ConnectionsService
    from connections.signon import SignOn
    from db.tables import connections as connections_table
    from sources.service import SourcesService
    from vault.keyring import KEY_BYTES, Keyring
    from vault.service import Vault

    with bound_engine.begin() as tx:
        for p in (ADAM, EVE, BEA, ADMIN):
            add_principal(tx, p.id, p.name, p.role)
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    service = ConnectionsService(engine=bound_engine, vault=vault)

    async def presented(server: Any, person: str) -> tuple[str, str]:
        return server.fingerprint or "", "192.0.2.10"

    async def sign_on(server: Any, options: Any, address: Any) -> SignOn:
        return SignOn(
            system_name="ACMEDEV",
            user=server.user,
            release="7.5",
            special_authorities=["*JOBCTL"],
            group_profile=None,
        )

    monkeypatch.setattr(connections_mod, "_presented", presented)
    monkeypatch.setattr(connections_mod, "sign_on", sign_on)
    connection = service.add(
        ADMIN,
        name="acmedev",
        scope="instance",
        document={
            "type": "ibmi",
            "host": "acmedev.example.com",
            "port": 8076,
            "user": "agentsvc",
            "password": "${PASSWORD}",
            "fingerprint": "sha256:" + "a" * 64,
        },
        secrets={"PASSWORD": SecretStr("not-a-real-password")},
    ).id
    sources = SourcesService(engine=bound_engine, vault=vault)
    for module in (apply_mod, checks_mod, authority_mod, sources_mod):
        monkeypatch.setattr(module, "get_connections_service", lambda: service)
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: sources)
    monkeypatch.setattr(sources_mod, "get_engine", lambda: bound_engine)

    def install(ibmi: _IbmI) -> None:
        monkeypatch.setattr(service, "target", ibmi.target)
        monkeypatch.setattr(service, "query", ibmi.query)

    def special(*authorities: str) -> None:
        with bound_engine.begin() as tx:
            tx.execute(
                update(connections_table)
                .where(connections_table.c.id == connection)
                .values(special_authorities=list(authorities))
            )

    install(_IbmI())
    return SimpleNamespace(
        connection=connection, service=service, sources=sources, install=install,
        special=special,
    )  # fmt: skip


@pytest.fixture
def agno_db(test_engine, bound_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    db = get_postgres_db()
    db.delete_component(AGENT, hard_delete=True)  # a previous failed run
    yield db
    db.delete_component(AGENT, hard_delete=True)


@pytest.fixture
def caller() -> SimpleNamespace:
    """Who applies; tests may swap the principal and set the ``request.state``
    agno scopes callers by (none: user isolation off)."""
    return SimpleNamespace(principal=ADAM, state={})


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
def client(agno_db, stored, caller) -> Iterator[TestClient]:  # type: ignore[no-untyped-def]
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
    assert {s["name"] for s in created["sources"]} == {"inspect", "release"}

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
    client, agno_db, bound_engine
) -> None:
    from db.tables import agent_sources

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

    # A v3 agent rolls back through ixora, which checks its sources.
    resp = client.post(f"/components/{AGENT}/configs/1/set-current")
    assert (resp.status_code, resp.json()["error_id"]) == (409, "definition_managed")

    assert client.delete(f"/components/{AGENT}").status_code == 204
    # Deleting the agent forgets its sources.
    with bound_engine.connect() as db:
        assert (
            db.execute(
                select(agent_sources).where(agent_sources.c.agent_id == AGENT)
            ).all()
            == []
        )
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
    assert "is an agent no manifest defines" in resp.json()["detail"]
    # The guard leaves components no manifest defines alone.
    assert client.patch(f"/components/{AGENT}", json={"name": "S"}).status_code == 200


def test_the_stored_agent_loads_with_its_sources(client, agno_db, stored) -> None:
    from registry import create_registry

    apply(client, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0"))
    agent = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert agent is not None
    assert str(agent.instructions).startswith("You manage order holds")
    deps = agent.dependencies or {}
    assert deps["ibmi_tool_sources"]["release_hold"] == "release"
    assert {
        name: (source["type"], source["connection"])
        for name, source in deps["sources"].items()
    } == {
        "inspect": ("ibmi", str(stored.connection)),
        "release": ("ibmi", str(stored.connection)),
    }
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


def _author(agno_db: Any, version: int | None = None) -> Any:
    config = agno_db.get_config(AGENT, version=version)["config"]
    return ixora_metadata(config).get("applied_by")


def test_each_version_names_who_applied_it(client, agno_db, caller) -> None:
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert _author(agno_db) == "adam"
    assert agno_db.get_component(AGENT)["metadata"]["ixora"]["applied_by"] == "adam"

    # An identical apply by eve writes nothing: v1 stays adam's.
    caller.principal = EVE
    same = apply(client, load_bundle(ORDER_HOLDS_DIR, ref="main", commit="beef"))
    assert (same["action"], same["version"]) == ("unchanged", 1)
    assert _author(agno_db) == "adam"

    changed = apply(client, edited("main", "c0ffee"))
    assert (changed["action"], changed["version"]) == ("updated", 2)
    assert (_author(agno_db), _author(agno_db, 1)) == ("eve", "adam")


def test_a_version_without_its_learning_mode_is_applied_again(
    client, agno_db, bound_engine
) -> None:
    """A version stored before learning modes runs as ``shared``. The same
    manifest applied again stores its mode, though the digest is the same."""
    from sqlalchemy import text

    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["learning"] = True
    created = apply(client, body)
    assert agno_db.get_config(AGENT)["config"]["dependencies"]["learning"] == "own"
    assert apply(client, body)["action"] == "unchanged"
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                f"UPDATE {agno_db.db_schema}.{agno_db.component_configs_table_name} "
                "SET config = config #- '{dependencies,learning}' "
                "WHERE component_id = :id"
            ),
            {"id": AGENT},
        )

    again = apply(client, body)

    assert (again["action"], again["version"]) == ("updated", created["version"] + 1)
    assert agno_db.get_config(AGENT)["config"]["dependencies"]["learning"] == "own"


def test_the_creator_owns_the_agent_and_agnos_rule_decides_who_changes_it(
    client, agno_db, caller
) -> None:
    caller.state = _scoped("adam")
    apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert agno_db.get_component(AGENT)["user_id"] == "adam"

    # eve may run and read it, not change it: ixora's routes refuse her, and
    # agno's own set-current route refuses everyone a v3 agent's rollback.
    caller.principal = EVE
    caller.state = _scoped("eve")
    refused = [
        client.post("/manifests:apply", json=edited("main", "c0ffee")),
        client.post(f"/agents/{AGENT}/versions/1/current"),
    ]
    assert [(r.status_code, r.json()["error_id"]) for r in refused] == [
        (403, "not_agent_owner")
    ] * 2
    agnos = client.post(f"/components/{AGENT}/configs/1/set-current")
    assert (agnos.status_code, agnos.json()["error_id"]) == (409, "definition_managed")
    assert [c["version"] for c in agno_db.list_configs(AGENT)] == [1]

    # An admin may change it; the owner stays.
    caller.principal = ADMIN
    caller.state = _scoped("admin", admin=True)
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
    # The person behind the account applied it.
    assert _author(agno_db) == "adam"

    caller.state = _scoped("adam")
    refused = client.post("/manifests:apply", json=edited("main", "c0ffee"))
    assert (refused.status_code, refused.json()["error_id"]) == (403, "not_agent_owner")


def test_only_manifest_apply_writes_the_stamp(client, agno_db) -> None:
    """The stamp says a manifest defines the agent and who applied it: agno's
    own component routes refuse to write it."""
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


def _allobj(result: dict[str, Any]) -> list[str]:
    return [c["source"] for c in result["checks"] if "*ALLOBJ" in c["message"]]


def test_a_diff_derives_requires_even_when_nothing_changed(
    client, agno_db, stored
) -> None:
    stored.special("*ALLOBJ", "*JOBCTL")

    created = apply(client, load_bundle(ORDER_HOLDS_DIR))
    # The first apply checks both sources through acmedev, whose profile has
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
    client, agno_db, stored
) -> None:
    created = apply(client, load_bundle(ORDER_HOLDS_DIR))
    assert created["findings"] and _allobj(created) == []


@pytest.fixture
def catalog(agno_db, stored, no_provider_env):  # type: ignore[no-untyped-def]
    """The catalog, and the admin who changes it."""

    from runtime.models import ModelCatalog

    return SimpleNamespace(service=ModelCatalog(), admin=ADMIN)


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


# ---------------------------------------------------------------------------
# F20 (B1): a person's check runs, two at a time, kept until the response is read
# ---------------------------------------------------------------------------


class _Gated(_IbmI):
    """acmedev's IBM i; its statements parse only once ``gate`` opens, so a
    diff holds its check place meanwhile."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.waiting = 0  # statements waiting at the gate

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        if sql == PARSE_STATEMENT:
            self.waiting += 1
            await self.gate.wait()
        return await super().query(target, sql, params)


def _served(agno_db: Any, people: dict[str, Principal], base_middleware: bool) -> Any:
    """The manifest routes as the app serves them: ExploreResponseHold
    outermost and, by default, a BaseHTTPMiddleware (agno's trailing-slash
    one) inside it. ``X-Who`` names the caller."""
    from agno.os.middleware.trailing_slash import TrailingSlashMiddleware

    from connections.explore import ExploreResponseHold
    from registry import create_registry

    app = FastAPI()
    app.include_router(manifest_router)
    app.include_router(get_components_router(os_db=agno_db, registry=create_registry()))
    app.add_middleware(DefinitionGuardMiddleware)
    if base_middleware:
        app.add_middleware(TrailingSlashMiddleware)
    app.add_middleware(ExploreResponseHold)

    def who(request: Request) -> Principal:
        return people[request.headers.get("x-who", "adam")]

    app.dependency_overrides[current_principal] = who
    return uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_config=None)
    )


def _raw_diff(who: str) -> bytes:
    body = json.dumps(load_bundle(ORDER_HOLDS_DIR)).encode()
    return (
        f"POST /manifests:diff HTTP/1.1\r\nHost: api\r\nX-Who: {who}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
    ).encode() + body


async def _until(done: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not done():
        assert time.monotonic() < deadline, "never happened"
        await asyncio.sleep(0.02)


@pytest.mark.parametrize(
    "base_middleware", [True, False], ids=["agno-middleware", "bare"]
)
async def test_a_persons_diffs_run_their_checks_two_at_a_time(
    agno_db, stored, base_middleware: bool
) -> None:
    """Two of Adam's diffs run their checks; one's client hangs up, and that
    diff still runs and keeps its place. His third goes ahead unchecked, with
    a note; Bea's runs its checks. The places come back as the diffs end and
    their responses are read."""
    gated = _Gated()
    stored.install(gated)
    server = _served(agno_db, {"adam": ADAM, "bea": BEA}, base_middleware)
    serving = asyncio.create_task(server.serve())
    clients: list[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []
    try:
        await _until(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
        clients += [await asyncio.open_connection("127.0.0.1", port) for _ in range(2)]
        for _, writer in clients:
            writer.write(_raw_diff("adam"))
        await _until(lambda: gated.waiting == 8)  # both parse their 4 tools
        clients.pop()[1].transport.abort()  # one client hangs up
        await asyncio.sleep(0.2)

        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}", timeout=5
        ) as http:
            # The diff whose client left still runs its checks: no third.
            third = (
                await http.post(
                    "/manifests:diff",
                    json=load_bundle(ORDER_HOLDS_DIR),
                    headers={"X-Who": "adam"},
                )
            ).json()
            beas = asyncio.create_task(
                http.post(
                    "/manifests:diff",
                    json=load_bundle(ORDER_HOLDS_DIR),
                    headers={"X-Who": "bea"},
                )
            )
            await _until(lambda: gated.waiting == 12)  # Bea's run its checks
            gated.gate.set()
            beas_diff = (await beas).json()

            reader, _ = clients[0]
            head = await reader.readuntil(b"\r\n\r\n")
            length = int(
                next(
                    line.split(b":")[1]
                    for line in head.split(b"\r\n")
                    if line.lower().startswith(b"content-length")
                )
            )
            first = json.loads(await reader.readexactly(length))
            await _until(lambda: not authority_mod._checking)
            again = (
                await http.post(
                    "/manifests:diff",
                    json=load_bundle(ORDER_HOLDS_DIR),
                    headers={"X-Who": "adam"},
                )
            ).json()
    finally:
        gated.gate.set()
        for _, open_writer in clients:  # a failed test must not hold the server
            open_writer.transport.abort()
        server.should_exit = True
        await serving

    running = (
        "not checked: 2 other diffs or applies of yours are running their "
        "checks; run the diff again for its checks"
    )
    assert third["references"] == [] and third["findings"] == []
    assert [c["message"] for c in third["checks"] if c["message"] == running] == [
        running
    ]
    for checked in (first, beas_diff, again):
        assert len(checked["references"]) == 4
        assert running not in [c["message"] for c in checked["checks"]]


class _Wide(_IbmI):
    """acmedev's IBM i; each ``BIGLIB`` statement names 33 objects, with
    names at their 128-character limit."""

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        if sql == PARSE_STATEMENT and "BIGLIB." in params[0]:
            tool = params[0].rsplit(".", 1)[1]
            return [
                {
                    "NAME_TYPE": "TABLE",
                    "SCHEMA": "BIGLIB",
                    "NAME": f"{tool}_{i:02d}".ljust(128, "X"),
                    "USAGE_TYPE": "QUERY",
                }
                for i in range(33)
            ]
        return await super().query(target, sql, params)


async def test_a_diff_keeps_its_place_until_its_response_has_been_read(
    agno_db, stored
) -> None:
    """A response near the cap (about 2,000 references) that nobody reads
    stays in the server until its client reads it or hangs up, and so does the
    run's place.

    The response is about 1.8 MB. On Linux the kernel's loopback buffers grow
    to several MB on their own, so the whole response would leave the server
    at once and the place would come back (rightly: Python no longer holds
    the bytes). The server's listening socket and the client's socket
    therefore get small buffers: a connection the server accepts inherits its
    listener's SO_SNDBUF, and a fixed size turns the kernel's growth off."""
    stored.install(_Wide())
    adam = ADAM
    body = load_bundle(ORDER_HOLDS_DIR)
    for n in range(60):  # 1,980 objects
        body["manifest"].setdefault("tools", {})[f"wide_{n:02d}"] = {
            "type": "ibmi-sql",
            "source": "inspect",
            "description": "One of many.",
            "statement": f"SELECT * FROM BIGLIB.W{n:02d}",
        }
    payload = json.dumps(body).encode()
    request = (
        "POST /manifests:diff HTTP/1.1\r\nHost: api\r\nX-Who: adam\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(payload)}\r\n\r\n"
    ).encode() + payload
    server = _served(agno_db, {"adam": adam}, True)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    listener.bind(("127.0.0.1", 0))
    serving = asyncio.create_task(server.serve(sockets=[listener]))
    writer: asyncio.StreamWriter | None = None
    try:
        await _until(lambda: server.started)
        port = server.servers[0].sockets[0].getsockname()[1]
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        sock.connect(("127.0.0.1", port))
        sock.setblocking(False)
        reader, writer = await asyncio.open_connection(sock=sock)
        writer.write(request)  # and do not read yet
        await _until(lambda: authority_mod._checking.get(adam.id) == 1)
        await asyncio.sleep(1.0)  # the diff has long finished its checks
        assert authority_mod._checking.get(adam.id) == 1

        head = await reader.readuntil(b"\r\n\r\n")
        length = int(
            next(
                line.split(b":")[1]
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length")
            )
        )
        answer = json.loads(await reader.readexactly(length))
        await _until(lambda: adam.id not in authority_mod._checking)
    finally:
        if writer is not None:  # a failed test must not hold the server
            writer.transport.abort()
        server.should_exit = True
        await serving
    assert len(answer["references"]) == 4 + 60 * 33
    assert length > 1_000_000


# ---------------------------------------------------------------------------
# F20 (B2): a manifest at the real limits is accepted
# ---------------------------------------------------------------------------


def test_a_manifest_at_the_real_limits_is_accepted(client, agno_db) -> None:
    """Bundle files hold 1 MiB in all and 256 KiB each; quotes, backslashes
    and newlines take two bytes each in JSON. Such a request is nearly 2 MiB,
    under the API's 4 MiB body limit (N6). (Skills are not in it: the CLI
    pushes them to the skill store first, and the manifest names them.)"""
    body = load_bundle(ORDER_HOLDS_DIR)
    room = 1024 * 1024 - sum(len(text.encode()) for text in body["files"].values())
    filler = ('"\\\n' * (256 * 1024 // 3))[: 256 * 1024]
    for n in range(4):
        part = filler[: min(len(filler), room)]
        room -= len(part.encode())
        body["files"][f"notes/extra_{n}.md"] = part
    assert sum(len(text.encode()) for text in body["files"].values()) == 1024 * 1024

    resp = client.post("/manifests:diff", json=body)

    assert resp.status_code == 200, resp.text
    assert len(json.dumps(body)) > 1.9 * 1024 * 1024  # nearly twice the files


def _tools(n: int, start: int = 0) -> dict[str, dict[str, str]]:
    return {
        f"t{i:04d}": {
            "type": "ibmi-sql",
            "source": "inspect",
            "description": "x",
            "statement": f"SELECT * FROM ORDLIB.T{i:04d}",
        }
        for i in range(start, start + n)
    }


def _objects(n: int) -> list[dict[str, str]]:
    return [
        {"object": f"ORDLIB/O{i:04d}", "type": "*FILE", "authority": "*USE"}
        for i in range(n)
    ]


def test_a_manifest_over_1000_tools_is_refused_before_compile(client) -> None:
    """Each tool costs compile about 1.8 KB and the checks a query, so a
    manifest holds at most 1,000 (the largest real one holds 6)."""
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["tools"] = _tools(1001)

    resp = client.post("/manifests:diff", json=body)

    assert (resp.status_code, resp.json()["error_id"]) == (422, "invalid_request")
    assert resp.json()["detail"] == (
        "body.manifest: Value error, tools: at most 1,000 entries; this has 1,001"
    )


def test_tools_from_files_count_toward_the_1000(client) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["tools"] = _tools(600)
    body["manifest"]["tool_files"] = ["more.yaml"]
    body["files"]["more.yaml"] = yaml.safe_dump({"tools": _tools(401, start=600)})

    resp = client.post("/manifests:diff", json=body)

    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")
    assert resp.json()["detail"] == (
        "tool_files[more.yaml]: a manifest holds at most 1,000 tools "
        "(tools and tool_files together)."
    )


def test_a_manifest_over_2000_declared_requirements_is_refused(client) -> None:
    """All four kinds, over all sources: MAX_CHECKED, the checks' cap (the
    largest real manifest declares 9)."""
    body = load_bundle(ORDER_HOLDS_DIR)
    sources = body["manifest"]["sources"]
    declared = sum(
        len(p.get("requires", {}).get(kind, []))
        for p in sources.values()
        for kind in (
            "objects",
            "sql_privileges",
            "special_authorities",
            "function_usage",
        )
    )
    sources["inspect"]["requires"]["objects"] += _objects(2001 - declared)

    resp = client.post("/manifests:diff", json=body)

    assert (resp.status_code, resp.json()["error_id"]) == (422, "invalid_request")
    assert resp.json()["detail"] == (
        "body.manifest.sources: Value error, the sources declare at most 2,000 "
        "requirements together (objects, sql_privileges, special_authorities and "
        "function_usage); these declare 2,001"
    )


def test_a_manifest_at_the_tool_and_requirement_limits_is_accepted(client) -> None:
    body = load_bundle(ORDER_HOLDS_DIR)
    manifest = body["manifest"]
    present = len(manifest.get("tools") or {}) + 4  # its two tool files hold 4
    manifest["tools"] = {**(manifest.get("tools") or {}), **_tools(500)}
    manifest["tool_files"] = [*manifest.get("tool_files", []), "more.yaml"]
    body["files"]["more.yaml"] = yaml.safe_dump(
        {"tools": _tools(500 - present, start=500)}
    )
    sources = body["manifest"]["sources"]
    declared = sum(
        len(p.get("requires", {}).get(kind, []))
        for p in sources.values()
        for kind in (
            "objects",
            "sql_privileges",
            "special_authorities",
            "function_usage",
        )
    )
    sources["inspect"]["requires"]["objects"] += _objects(2000 - declared)

    resp = client.post("/manifests:diff", json=body)

    assert resp.status_code == 200, resp.text[:500]


def test_a_refused_manifest_lists_at_most_20_errors(client) -> None:
    """300 invalid declared objects: one error each, of which the 422 lists
    the first 20 and counts the rest."""
    body = load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["sources"]["inspect"]["requires"]["objects"] = [
        {"object": "LIB/O", "authority": "*USE"} for _ in range(300)
    ]

    resp = client.post("/manifests:diff", json=body)

    assert (resp.status_code, resp.json()["error_id"]) == (400, "manifest_invalid")
    problems = resp.json()["detail"].split("; ")
    assert problems[0] == "sources.inspect.requires: objects.0.type: Field required"
    assert len(problems) == 21
    assert problems[-1] == "and 280 more errors"


# --------------------------------------------------------------------------
# filesystem.store: shared stores, their owner and privacy
# --------------------------------------------------------------------------


def _with_store(store: dict[str, Any], **edit: str) -> dict[str, Any]:
    body = edited(**edit) if edit else load_bundle(ORDER_HOLDS_DIR)
    body["manifest"]["filesystem"] = {"company": "read", "store": store}
    return body


SHARED = {"scope": "shared", "name": "common1-perf"}


def test_the_first_apply_makes_the_agents_owner_the_stores(
    client, agno_db, caller
) -> None:
    from filesystems import stores

    caller.state = _scoped("adam")
    apply(client, _with_store(SHARED), dry_run=True)
    assert stores.get("common1-perf") is None  # a diff records nothing

    apply(client, _with_store(SHARED))
    store = stores.get("common1-perf")
    assert store is not None
    assert (store.owner, store.private) == ("adam", False)


def test_a_private_store_refuses_another_owners_agent(client, agno_db, caller) -> None:
    from filesystems import stores

    stores.claim("common1-perf", "perf-watch", "eve")
    stores.set_private("common1-perf", True, "eve")

    caller.state = _scoped("adam")
    for path in ("/manifests:diff", "/manifests:apply"):
        refused = client.post(path, json=_with_store(SHARED))
        assert (refused.status_code, refused.json()["error_id"]) == (
            403,
            "file_store_private",
        )
    assert agno_db.get_component(AGENT) is None

    # Open again, the same apply goes through and the owner stays eve.
    stores.set_private("common1-perf", False, None)
    apply(client, _with_store(SHARED))
    assert stores.get("common1-perf").owner == "eve"  # type: ignore[union-attr]


def test_the_stored_agent_loads_with_its_file_tools(client, agno_db) -> None:
    from agno.fs.toolkit import FileSystemTools
    from agno.tools.company_files import CompanyFileTools

    from filesystems import stores
    from registry import create_registry

    apply(client, _with_store({**SHARED, "access": "read"}))
    agent = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert agent is not None
    kinds = {type(tool) for tool in agent.tools or []}
    assert {CompanyFileTools, FileSystemTools} <= kinds
    [(fs, read_only)] = agent.filesystems
    assert (fs.namespace, read_only) == ("shared/common1-perf", True)

    # Made private to someone else, the next load leaves the store off.
    stores.set_private("common1-perf", True, None)
    from sqlalchemy import update

    from db.engine import get_engine
    from db.tables import file_stores

    with get_engine().begin() as conn:
        conn.execute(update(file_stores).values(owner="eve"))
    reloaded = get_agent_by_id(agno_db, AGENT, registry=create_registry())
    assert reloaded is not None
    assert not any(isinstance(t, FileSystemTools) for t in reloaded.tools or [])


def test_only_the_owner_or_an_admin_changes_a_store(agno_db) -> None:
    from filesystems import stores

    stores.claim("common1-perf", "perf-watch", "adam")

    with pytest.raises(stores.NotStoreOwner):
        stores.set_private("common1-perf", True, "eve")
    assert stores.set_private("common1-perf", True, "adam").private is True
    assert stores.set_private("common1-perf", False, None).private is False
    with pytest.raises(stores.StoreNotFound):
        stores.set_private("nobody-applied-this", True, None)


# -- named sources (phase 2, S2) ----------------------------------------------
#
# The real connections and sources services on Postgres, with the vault;
# Toolbox loads are faked (no binary), and so are host lookups.

CRM_PW = "crm-secret-value"


@pytest.fixture
def s2(client, caller, bound_engine, monkeypatch) -> SimpleNamespace:  # type: ignore[no-untyped-def]
    import os

    import sources.service as sources_mod
    import toolbox.service as toolbox_service
    from connections.service import ConnectionsService
    from sources.service import SourcesService
    from tests.fixtures.dns import fake_source_dns
    from vault.keyring import KEY_BYTES, Keyring
    from vault.service import Vault

    fake_source_dns(monkeypatch)
    people = {
        "devuser": Principal(id=uuid4(), name="devuser", role="member", is_admin=False),
        "bob": Principal(id=uuid4(), name="bob", role="member", is_admin=False),
        "root": Principal(id=uuid4(), name="root", role="admin", is_admin=True),
    }
    with bound_engine.begin() as conn:
        for p in people.values():
            add_principal(conn, p.id, p.name, p.role)
    caller.principal = people["devuser"]
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    connections = ConnectionsService(engine=bound_engine, vault=vault)
    sources = SourcesService(engine=bound_engine, vault=vault)
    loads: list[tuple[dict[str, Any], dict[str, str]]] = []
    supervisor = SimpleNamespace(
        restarted=[],
        drain=lambda match: (
            supervisor.restarted.extend(
                [AGENT]
                if match(toolbox_service.ProcessKey("agent", AGENT, 1, ()))
                else []
            )
            or 0
        ),
        stop=lambda match: 0,
        state=lambda match: ("stopped", 0, None),
    )
    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    monkeypatch.setattr(
        toolbox_service,
        "validate",
        lambda srcs, tools, prebuilt, env: loads.append((srcs, dict(env))),
    )
    monkeypatch.setattr(toolbox_service, "get_supervisor", lambda: supervisor)
    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(apply_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(sources_mod, "get_sources_service", lambda: sources)

    def add(who: str, name: str, scope: str = "personal", **doc: Any) -> Any:
        from pydantic import SecretStr

        return connections.add(
            people[who],
            name=name,
            scope=scope,
            document={
                "type": "postgres",
                "host": "192.0.2.20",
                "port": 5432,
                "database": "crm",
                "user": "crm_reader",
                "password": "${CRM_PASSWORD}",
                **doc,
            },
            secrets={"CRM_PASSWORD": SecretStr(CRM_PW)},
        )

    return SimpleNamespace(
        people=people, connections=connections, sources=sources, loads=loads,
        supervisor=supervisor, add=add, caller=caller,
    )  # fmt: skip


def _v3(sources: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": AGENT,
            "name": "Order holds",
            "sources": sources,
        },
        **extra,
    }


def _named(connection: str, **extra: Any) -> dict[str, Any]:
    return {"type": "postgres", "connection": connection, **extra}


INLINE = {
    "type": "postgres",
    "host": "192.0.2.21",
    "port": 5432,
    "database": "shop",
    "user": "reader",
    "password": "${SHOP_PASSWORD}",
}


def test_a_named_source_runs_on_the_stored_connection(client, agno_db, s2) -> None:
    crm = s2.add("root", "crm", scope="instance")
    result = apply(client, _v3({"crm": _named("crm")}))
    [source] = result["sources"]
    assert source["connection"] == {
        "id": str(crm.id),
        "name": "crm",
        "scope": "instance",
        "owner": "root",
        "agent_owned": False,
    }
    assert (source["access"], source["enforced_by"], result["lends"]) == (
        "read_only",
        "grants",
        [],
    )
    config = agno_db.get_config(AGENT)["config"]
    assert config["dependencies"]["sources"] == {
        "crm": {
            "type": "postgres",
            "connection": str(crm.id),
            "inline": False,
            "access": "read_only",
        }
    }
    assert s2.sources.rows(AGENT)["crm"].connection_id == crm.id
    # The child renders the connection's document under its own names.
    rendered, env = _render(s2, agno_db)
    assert "${IXS0_CRM_PASSWORD}" in rendered and CRM_PW not in rendered
    assert env == {"IXS0_CRM_PASSWORD": CRM_PW}
    # Deleting the agent keeps the named connection and its secret.
    s2.sources.forget(AGENT)
    assert s2.sources.rows(AGENT) == {}
    kept, values = s2.connections.source_values(crm.id, purpose="t", actor=None)
    assert values["CRM_PASSWORD"].get_secret_value() == CRM_PW


def _render(s2: Any, agno_db: Any) -> tuple[str, dict[str, str]]:
    """The YAML and environment of the agent process of the current version."""
    row = agno_db.get_config(AGENT)
    key = s2.sources.agent_key(AGENT, row["version"], row["config"])
    rendered = s2.sources.load(key, s2.caller.principal)
    return rendered.config, rendered.env


def test_a_name_resolves_to_the_appliers_own_connection_first(
    client, agno_db, s2
) -> None:
    """The applier's personal connection of that name, else the instance one;
    never another person's, and an admin is no exception."""
    shared = s2.add("root", "crm", scope="instance")
    s2.add("bob", "bobs")
    assert apply(client, _v3({"crm": _named("crm")}))["sources"][0]["connection"][
        "id"
    ] == str(shared.id)
    for name in ("bobs", "bob/bobs", str(shared.id)):
        resp = client.post("/manifests:diff", json=_v3({"crm": _named(name)}))
        assert (resp.status_code, resp.json()["error_id"]) == (
            400,
            "source_connection_not_found",
        ), name
    s2.caller.principal = s2.people["root"]
    resp = client.post("/manifests:apply", json=_v3({"crm": _named("bobs")}))
    assert resp.json()["error_id"] == "source_connection_not_found"
    # An applier's own connection of the same name moves the source: a change.
    s2.caller.principal = s2.people["devuser"]
    mine = s2.add("devuser", "crm")
    resp = client.post("/manifests:apply", json=_v3({"crm": _named("crm")}))
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "lend_confirmation_required",
    )
    assert resp.json()["lends"] == [
        {
            "source": "crm",
            "connection": "crm",
            "connection_id": str(mine.id),
            "type": "postgres",
            "runners": f"everyone with agents:{AGENT}:run, directly or through a team",
        }
    ]
    diff = apply(client, _v3({"crm": _named("crm")}), dry_run=True)
    assert [lend["connection_id"] for lend in diff["lends"]] == [str(mine.id)]
    moved = apply(client, _v3({"crm": _named("crm")}, confirm_lend=[str(mine.id)]))
    assert (moved["action"], moved["version"]) == ("updated", 2)
    assert [lend["connection_id"] for lend in moved["lends"]] == [str(mine.id)]
    # Held now: applying again lends nothing.
    again = apply(client, _v3({"crm": _named("crm")}))
    assert (again["action"], again["lends"]) == ("unchanged", [])


def test_a_member_may_not_name_an_instance_sqlite_connection(
    client, agno_db, s2, tmp_path
) -> None:
    database = tmp_path / "inventory.db"
    database.write_bytes(b"")
    s2.connections.add(
        s2.people["root"],
        name="inventory",
        scope="instance",
        document={"type": "sqlite", "database": str(database)},
        secrets={},
    )
    source = {"type": "sqlite", "connection": "inventory"}
    for route in ("/manifests:diff", "/manifests:apply"):
        resp = client.post(route, json=_v3({"inv": source}))
        assert (resp.status_code, resp.json()["error_id"]) == (
            403,
            "sqlite_admin_only",
        )
    s2.caller.principal = s2.people["root"]
    assert apply(client, _v3({"inv": source}))["action"] == "created"


def test_an_inline_source_and_a_named_one_trade_places(client, agno_db, s2) -> None:
    crm = s2.add("root", "crm", scope="instance")
    first = apply(client, _v3({"shop": INLINE}, secrets={"SHOP_PASSWORD": "pw"}))
    owned = s2.connections.agent_owned(AGENT)["shop"]
    assert first["sources"][0]["connection"]["id"] == str(owned.id)
    config = agno_db.get_config(AGENT)["config"]
    assert config["dependencies"]["sources"]["shop"]["connection"] == str(owned.id)
    # --connection turns it into a named source: the row moves, the
    # agent-owned connection and its secret go.
    named = apply(client, _v3({"shop": INLINE}, connections={"shop": "crm"}))
    assert named["sources"][0]["status"] == "updated"
    assert s2.sources.rows(AGENT)["shop"].connection_id == crm.id
    assert s2.connections.agent_owned(AGENT) == {}
    with s2.connections._db().connect() as db:
        from sqlalchemy import text

        assert (
            db.scalar(
                text(
                    "SELECT count(*) FROM ixora.vault_secrets "
                    "WHERE kind = 'agent.source.secret'"
                )
            )
            == 0
        )
    # And back to inline: a new agent-owned connection.
    back = apply(client, _v3({"shop": INLINE}, secrets={"SHOP_PASSWORD": "pw"}))
    again = s2.connections.agent_owned(AGENT)["shop"]
    assert again.id != owned.id
    assert back["sources"][0]["connection"]["id"] == str(again.id)
    assert s2.connections.by_id(crm.id).name == "crm"  # never changed


def test_rollback_follows_the_lend_and_ownership_rules(client, agno_db, s2) -> None:
    mine = s2.add("devuser", "mine")
    s2.add("root", "crm", scope="instance")
    apply(client, _v3({"crm": _named("mine")}, confirm_lend=[str(mine.id)]))
    apply(client, _v3({"crm": _named("crm")}))
    # Rule 4: root may roll back, but not onto devuser's connection.
    s2.caller.principal = s2.people["root"]
    resp = client.post(f"/agents/{AGENT}/versions/1/current")
    assert (resp.status_code, resp.json()["error_id"]) == (403, "connection_not_owned")
    # devuser may, once he confirms the lend.
    s2.caller.principal = s2.people["devuser"]
    resp = client.post(f"/agents/{AGENT}/versions/1/current")
    assert (resp.status_code, resp.json()["error_id"]) == (
        409,
        "lend_confirmation_required",
    )
    resp = client.post(
        f"/agents/{AGENT}/versions/1/current", json={"confirm_lend": [str(mine.id)]}
    )
    assert resp.status_code == 200, resp.text
    assert s2.sources.rows(AGENT)["crm"].connection_id == mine.id
    assert AGENT in s2.supervisor.restarted
    # Rule 2: version 2's connection is gone.
    apply(client, _v3({"crm": _named("mine")}))  # version 3, held: no lend
    s2.connections.remove(s2.people["root"], "crm", scope="instance")
    resp = client.post(f"/agents/{AGENT}/versions/2/current")
    assert (resp.status_code, resp.json()["error_id"]) == (409, "sources_changed")
    assert "Apply the manifest again" in resp.json()["detail"]


def test_rollback_needs_the_current_inline_document(client, agno_db, s2) -> None:
    apply(client, _v3({"shop": INLINE}, secrets={"SHOP_PASSWORD": "pw"}))
    # An inline source's process renders its agent-owned connection.
    rendered, env = _render(s2, agno_db)
    assert env == {"IXS0_SHOP_PASSWORD": "pw"} and "pw" not in rendered
    apply(
        client,
        _v3({"shop": {**INLINE, "database": "shop2"}}, secrets={"SHOP_PASSWORD": "pw"}),
    )
    resp = client.post(f"/agents/{AGENT}/versions/1/current")
    assert (resp.status_code, resp.json()["error_id"]) == (409, "sources_changed")


def test_widening_a_connection_keeps_an_applied_agent_narrow(
    client, agno_db, s2
) -> None:
    from pydantic import SecretStr

    crm = s2.add("root", "crm", scope="instance")
    apply(client, _v3({"crm": _named("crm")}))
    updated = s2.connections.update(
        s2.people["root"],
        "crm",
        scope="instance",
        document={**crm.document(), "access": "read_write"},
        secrets={"CRM_PASSWORD": SecretStr(CRM_PW)},
    )
    assert updated.connection.access == "read_write"
    assert updated.agents_kept_narrow == [AGENT]
    assert s2.sources.rows(AGENT)["crm"].access == "read_only"
    rendered, _ = _render(s2, agno_db)
    assert "default_transaction_read_only" in rendered
