"""HTTP-tier tests for the manifest routes: apply, diff, schema, versions,
rollback.

agno's component store is a ``MagicMock`` shaped like its rows; binding
lookups, connections, and ``check_requires`` are faked at the names
``app.manifest.apply``, ``app.manifest.checks``, and ``runtime.bindings``
import, so the shared ``BindingsService.check_authority`` runs as is. The real
store is exercised in ``tests/integration/test_manifest_apply.py``.
"""

from __future__ import annotations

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
import runtime.bindings as bindings_mod
from app.manifest import Bundle, compile_bundle, manifest_router
from auth.dependencies import current_principal
from auth.principals import Principal
from connections.service import ConnectionNotFound
from runtime.authority import Finding
from runtime.bindings import BindingsService
from tests.fixtures.manifests import (
    ORDER_HOLDS_DIR,
    ORDER_HOLDS_FILE,
    load_bundle,
    stub_platform,
)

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
    """The real service over an in-memory slot → connection id map."""

    def __init__(self) -> None:
        super().__init__()
        self.bound: dict[str, UUID] = {}

    def connection_id(self, agent_id: str, slot: str) -> UUID | None:
        return self.bound.get(slot)


class _Connections:
    """``target`` for the wiring lookup and ``query`` for PARSE_STATEMENT."""

    def __init__(self) -> None:
        self.broken: set[UUID] = set()

    def target(self, connection_id: UUID, *, agent_id: str | None = None) -> Any:
        if connection_id in self.broken:
            raise ConnectionNotFound(f"connection {connection_id} not found")
        return SimpleNamespace(name=f"conn-{connection_id}")

    async def query(self, target: Any, sql: str, params: Any = ()) -> list[dict]:
        (statement,) = params
        table = (
            statement.split("FROM ", 1)[1].split()[0] if "FROM " in statement else ""
        )
        if "." not in table:
            return []
        schema, name = table.split(".")
        return [{"NAME_TYPE": "TABLE", "SCHEMA": schema, "NAME": name}]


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
    monkeypatch.setattr(apply_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(checks_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(bindings_mod, "get_connections_service", lambda: connections)
    monkeypatch.setattr(bindings_mod, "check_requires", check_requires)
    return SimpleNamespace(bindings=bindings, connections=connections, checked=checked)


@pytest.fixture
def client(monkeypatch, db, wiring) -> TestClient:
    stub_platform(monkeypatch)
    app = FastAPI()
    app.include_router(manifest_router)
    app.dependency_overrides[current_principal] = lambda: Principal(
        id=uuid4(), name="adam", role="member"
    )
    return TestClient(app)


def _as_current(
    db: MagicMock, body: dict[str, Any], *, version: int, label: str | None
) -> None:
    """Make ``db`` answer as if ``body`` had been applied as ``version``."""
    compiled = compile_bundle(Bundle.model_validate(body))
    db.get_component.return_value = {
        "component_id": compiled.agent_id,
        "component_type": "agent",
        "current_version": version,
        "deleted_at": None,
        "metadata": compiled.config["metadata"],
    }
    db.get_config.return_value = {
        "version": version,
        "label": label,
        "config": compiled.config,
    }
    db.list_configs.return_value = [{"version": version, "label": label}]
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
        "label": "main",
        "previous_label": None,
        "changes": [],
        "warnings": [],
        "unbound": ["inspect", "release"],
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
    }
    kwargs = db.create_component_with_config.call_args.kwargs
    assert kwargs["component_id"] == "order-holds"
    assert kwargs["component_type"] is ComponentType.AGENT
    assert kwargs["stage"] == "published"
    assert kwargs["label"] == "main"
    assert kwargs["notes"] == "3f9c2e1"
    assert kwargs["metadata"]["ixora"]["managed_by"] == "manifest"
    assert kwargs["config"]["ixora_definition"]["id"] == "order-holds"


def test_diff_answers_like_apply_without_writing(client, db) -> None:
    resp = client.post("/manifests:diff", json=load_bundle(ORDER_HOLDS_FILE))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert body["version"] is None
    assert body["bind_command"] == "ixora agents bind order-holds <connection>"
    db.create_component_with_config.assert_not_called()
    db.upsert_config.assert_not_called()


def test_reapply_of_the_same_definition_is_unchanged(client, db, wiring) -> None:
    _as_current(
        db, load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0"), version=3, label="v1.0.0"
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
    assert (body["label"], body["unbound"], body["bind_command"]) == (
        "v1.0.0",
        [],
        None,
    )
    assert body["checks"] == body["findings"] == []
    db.upsert_config.assert_not_called()
    assert wiring.checked == []


def test_authority_change_writes_a_version_with_findings(client, db, wiring) -> None:
    """J4: line_items reads ORDDTL; inspect is bound and lacks the grant."""
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3, label="v1.0.0")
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
    assert (result["label"], result["previous_label"]) == ("v1.1.0", "v1.0.0")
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
    assert (kwargs["label"], kwargs["notes"], kwargs["stage"]) == (
        "v1.1.0",
        "c0ffee",
        "published",
    )


def test_content_change_needs_no_authority_check(client, db, wiring) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3, label="v1.0.0")
    wiring.bindings.bound = {"inspect": uuid4(), "release": uuid4()}
    body = load_bundle(ORDER_HOLDS_DIR, ref="v1.0.0")  # the label is taken
    body["files"]["instructions.md"] += "- Be terse.\n"
    result = client.post("/manifests:apply", json=body).json()
    assert result["changes"] == [
        {"class": "content", "summary": "instructions ~1 line"}
    ]
    assert result["label"] is None
    assert result["findings"] == [] and wiring.checked == []
    assert db.upsert_config.call_args.kwargs["label"] is None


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


def test_model_warning_is_reported(client) -> None:
    body = load_bundle(ORDER_HOLDS_FILE)
    body["manifest"]["model"] = "openai:gpt-4o"
    result = client.post("/manifests:diff", json=body).json()
    assert result["warnings"][0].startswith("model 'openai:gpt-4o' is not in")


# --------------------------------------------------------------------------
# conflicts and errors
# --------------------------------------------------------------------------


def test_expected_version_must_be_current(client, db) -> None:
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3, label=None)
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
    _as_current(db, load_bundle(ORDER_HOLDS_DIR), version=3, label=None)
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


def test_versions_lists_history_with_git_source(client, db) -> None:
    db.get_component.return_value = {"current_version": 1}
    db.list_configs.return_value = [
        {
            "version": 2,
            "label": None,
            "stage": "published",
            "created_at": 1790000100,
            "config": _config("b2", True),
        },
        {
            "version": 1,
            "label": "v1.0.0",
            "stage": "published",
            "created_at": 1790000000,
            "config": {"name": "Studio-made"},
        },
    ]
    resp = client.get("/agents/order-holds/versions")
    assert resp.status_code == 200, resp.text
    assert resp.json() == [
        {
            "version": 2,
            "label": None,
            "stage": "published",
            "created_at": "2026-09-21T14:15:00Z",
            "commit": "b2",
            "dirty": True,
            "current": False,
        },
        {
            "version": 1,
            "label": "v1.0.0",
            "stage": "published",
            "created_at": "2026-09-21T14:13:20Z",
            "commit": None,
            "dirty": None,
            "current": True,
        },
    ]
    db.list_configs.assert_called_once_with("order-holds", include_config=True)


def test_versions_of_an_unknown_agent_404(client, db) -> None:
    resp = client.get("/agents/ghost/versions")
    assert resp.status_code == 404
    assert resp.json() == {
        "detail": "Agent 'ghost' not found",
        "error_id": "agent_not_found",
    }


def test_rollback_moves_current_and_the_row_identity(client, db) -> None:
    db.get_component.return_value = {"current_version": 4}
    db.set_current_version.return_value = True
    db.get_config.return_value = {
        "version": 3,
        "label": "v1.0.0",
        "config": {"name": "Order Holds", "description": "", "metadata": {"a": 1}},
    }
    resp = client.post("/agents/order-holds/versions/3/current")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "agent_id": "order-holds",
        "version": 3,
        "previous_version": 4,
        "label": "v1.0.0",
    }
    db.set_current_version.assert_called_once_with("order-holds", 3)
    db.upsert_component.assert_called_once_with(
        component_id="order-holds",
        name="Order Holds",
        description="",
        metadata={"a": 1},
    )


def test_rollback_refusals(client, db) -> None:
    assert client.post("/agents/ghost/versions/1/current").status_code == 404
    db.get_component.return_value = {"current_version": 4}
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
