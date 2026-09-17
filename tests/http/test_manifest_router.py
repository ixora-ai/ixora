"""HTTP-tier tests for ``POST /components:compile`` and ``GET /manifests/schema``.

The compile route is read-only, so only the registry database handle is
mocked (its id is what ``_resolve_db_in_config`` stamps). Toolsets and models
come from the real catalogs; the knowledge registry is stubbed so name
validation needs no Postgres.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.manifest.compile as compile_mod
import registry.databases as databases_mod
from agents.tools.ibmi_studio_shared import _IBMI_CLI_TOOLS
from app.manifest import manifest_router

_MODEL = "anthropic:claude-sonnet-4-6"
_TOOL = {
    "source": "default",
    "description": "Long running SQL",
    "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1 FETCH FIRST :limit ROWS ONLY",
    "parameters": [{"name": "limit", "type": "integer", "default": 1, "min": 1}],
    "security": {"readOnly": True},
}


@pytest.fixture
def client(monkeypatch) -> TestClient:
    db = MagicMock()
    db.id = "agentos-db"
    db.to_dict.return_value = {"id": "agentos-db", "type": "PostgresDb"}
    monkeypatch.setattr(compile_mod, "get_postgres_db", lambda *a, **k: db)
    monkeypatch.setattr(databases_mod, "create_db_entries", lambda: [db])
    monkeypatch.setattr(
        databases_mod,
        "create_knowledge_entries",
        lambda: [SimpleNamespace(name="User Documents")],
    )
    app = FastAPI()
    app.include_router(manifest_router)
    return TestClient(app)


def compile_(client: TestClient, manifest: dict[str, Any], **extra: Any) -> Any:
    return client.post("/components:compile", json={"manifest": manifest, **extra})


# --------------------------------------------------------------------------
# full compile
# --------------------------------------------------------------------------


def test_compile_minimal_manifest(client):
    resp = compile_(client, {"name": "Active Jobs Monitor", "model": _MODEL})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    component = body["component"]
    # No id in the manifest → agno mints one; the body is a ComponentCreate.
    assert component["component_id"] is None
    assert component["component_type"] == "agent"
    assert component["name"] == "Active Jobs Monitor"
    assert component["stage"] == "published"
    assert component["metadata"] == {"ixora": {"manifest_version": "ixora/v1"}}
    cfg = component["config"]
    assert [t["name"] for t in cfg["tools"]] == [t["name"] for t in _IBMI_CLI_TOOLS]
    assert cfg["model"]["provider"] == "Anthropic"
    assert cfg["db"]["id"] == "agentos-db"
    assert cfg["dependencies"] == {
        "ibmi_toolsets": [],
        "ibmi_extra_tools": [],
        "ibmi_extra_inventory": [],
    }
    assert body["warnings"] == []
    assert body["resolved"] == {"model": _MODEL, "toolsets": [], "ibmi_tools": 0}


def test_compile_full_manifest(client):
    manifest = {
        "apiVersion": "ixora/v1",
        "kind": "Agent",
        "id": "active-jobs-monitor",
        "name": "Active Jobs Monitor",
        "description": "Monitors active jobs",
        "model": _MODEL,
        "instructions": "Prefer named SQL tools.",
        "tools": {"toolsets": ["daily_health"], "ibmi": {"long_running_sql": _TOOL}},
        "knowledge": "User Documents",
        "learning": True,
        "stage": "draft",
        "options": {"num_history_runs": 3, "markdown": True, "tools": ["x"]},
        "metadata": {"owner": "ops"},
    }
    resp = compile_(client, manifest)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    component = body["component"]
    assert component["component_id"] == "active-jobs-monitor"
    assert component["stage"] == "draft"
    assert component["description"] == "Monitors active jobs"
    assert component["metadata"] == {
        "owner": "ops",
        "ixora": {"manifest_version": "ixora/v1"},
    }
    cfg = component["config"]
    assert cfg["instructions"] == "Prefer named SQL tools."
    assert cfg["knowledge"] == {"name": "User Documents"}
    assert cfg["learning"] == {"name": "ixora"}
    assert cfg["num_history_runs"] == 3
    assert cfg["markdown"] is True
    assert cfg["metadata"] == {"owner": "ops"}
    deps = cfg["dependencies"]
    assert deps["ibmi_toolsets"] == ["daily_health"]
    assert deps["ibmi_extra_tools"] == ["long_running_sql"]
    assert deps["ibmi_extra_inventory"][0]["parameters"] == ["limit"]
    assert "long_running_sql:" in deps["ibmi_tools"]
    # The protected override never reaches the config; it is reported instead.
    assert [t["name"] for t in cfg["tools"]] == [t["name"] for t in _IBMI_CLI_TOOLS]
    assert body["warnings"] == ["options.tools ignored: protected key"]
    assert body["resolved"] == {
        "model": _MODEL,
        "toolsets": ["daily_health"],
        "ibmi_tools": 1,
    }


def test_compile_learning_by_name_and_detach(client):
    on = compile_(client, {"name": "A", "model": _MODEL, "learning": "ixora"})
    assert on.json()["component"]["config"]["learning"] == {"name": "ixora"}
    off = compile_(client, {"name": "A", "model": _MODEL, "learning": False})
    assert "learning" not in off.json()["component"]["config"]


@pytest.mark.parametrize(
    ("manifest", "fragment"),
    [
        ({"model": _MODEL}, "name: required"),
        ({"name": "A", "id": "bad id"}, "id: component_id must not contain whitespace"),
        ({"name": "A", "model": "claude-sonnet-4-6"}, "model:"),
        ({"name": "A", "model": "nope:not-a-model"}, "model:"),
        ({"name": "A", "tools": {"toolsets": ["nope"]}}, "tools.toolsets: unknown"),
        ({"name": "A", "tools": {"ibmi_files": ["./t.yaml"]}}, "tools.ibmi_files"),
        ({"name": "A", "tools": {"ibmi": {"t": {"source": "default"}}}}, "tools.ibmi:"),
        ({"name": "A", "instructions": {"file": "./i.md"}}, "instructions: unresolved"),
        ({"name": "A", "knowledge": "Nope"}, "knowledge: unknown"),
        ({"name": "A", "learning": "other"}, "learning: unknown"),
        ({"name": "A", "db": "other-db"}, "db: unknown"),
        ({"name": "A", "options": {"enable_learning": True}}, "top-level `learning`"),
        (
            {
                "name": "A",
                "options": {
                    "enable_agentic_memory": True,
                    "update_memory_on_run": True,
                },
            },
            "mutually exclusive",
        ),
        (
            {"name": "A", "learning": True, "options": {"enable_agentic_memory": True}},
            "mutually exclusive",
        ),
    ],
)
def test_compile_rejects_platform_invalid_manifests(client, manifest, fragment):
    resp = compile_(client, manifest)
    assert resp.status_code == 400, resp.text
    assert fragment in resp.json()["detail"]


def test_compile_rejects_unknown_keys_with_422(client):
    resp = compile_(client, {"name": "A", "instructionz": "typo"})
    assert resp.status_code == 422
    resp = compile_(client, {"name": "A", "tools": {"toolsetz": []}})
    assert resp.status_code == 422
    resp = compile_(client, {"name": "A", "apiVersion": "ixora/v2"})
    assert resp.status_code == 422
    resp = compile_(client, {"name": "A", "kind": "Team"})
    assert resp.status_code == 422


# --------------------------------------------------------------------------
# sparse merge (update)
# --------------------------------------------------------------------------


def _base_config(client) -> dict[str, Any]:
    manifest = {
        "name": "Base",
        "model": _MODEL,
        "instructions": "old",
        "tools": {"toolsets": ["daily_health"], "ibmi": {"long_running_sql": _TOOL}},
        "knowledge": "User Documents",
        "options": {"num_history_runs": 2},
        "metadata": {"owner": "ops"},
    }
    resp = compile_(client, manifest)
    assert resp.status_code == 200, resp.text
    return resp.json()["component"]["config"]


def test_merge_touches_only_provided_fields(client):
    base = _base_config(client)
    base["tools"] = [{"name": "stale"}]  # a pre-3.0 stored tool list heals

    resp = compile_(client, {"instructions": "new"}, base=base)
    assert resp.status_code == 200, resp.text
    component = resp.json()["component"]
    cfg = component["config"]
    assert cfg["instructions"] == "new"
    assert cfg["name"] == "Base"
    assert cfg["knowledge"] == {"name": "User Documents"}
    assert cfg["num_history_runs"] == 2
    assert cfg["dependencies"] == base["dependencies"]
    assert [t["name"] for t in cfg["tools"]] == [t["name"] for t in _IBMI_CLI_TOOLS]
    assert component["name"] == "Base"
    assert component["component_id"] is None
    assert component["metadata"] == {
        "owner": "ops",
        "ixora": {"manifest_version": "ixora/v1"},
    }


def test_merge_toolsets_change_keeps_custom_tools(client):
    base = _base_config(client)
    resp = compile_(
        client, {"id": "base", "tools": {"toolsets": ["db_performance"]}}, base=base
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    deps = body["component"]["config"]["dependencies"]
    assert deps["ibmi_toolsets"] == ["db_performance"]
    assert deps["ibmi_tools"] == base["dependencies"]["ibmi_tools"]
    assert deps["ibmi_extra_tools"] == ["long_running_sql"]
    assert body["component"]["component_id"] == "base"
    assert body["resolved"]["toolsets"] == ["db_performance"]


def test_merge_replaces_custom_tools_and_detaches_knowledge(client):
    base = _base_config(client)
    resp = compile_(
        client,
        {"tools": {"ibmi": {}}, "knowledge": None, "learning": True},
        base=base,
    )
    assert resp.status_code == 200, resp.text
    cfg = resp.json()["component"]["config"]
    assert "ibmi_tools" not in cfg["dependencies"]
    assert cfg["dependencies"]["ibmi_toolsets"] == ["daily_health"]
    assert "knowledge" not in cfg
    assert cfg["learning"] == {"name": "ixora"}


def test_merge_learning_drops_legacy_pair_but_not_the_reverse(client):
    base = _base_config(client)
    base["enable_agentic_memory"] = True
    # Switching to learning drops the legacy flag it carried (agno Studio rule).
    resp = compile_(client, {"learning": True}, base=base)
    assert resp.status_code == 200, resp.text
    cfg = resp.json()["component"]["config"]
    assert cfg["learning"] == {"name": "ixora"}
    assert "enable_agentic_memory" not in cfg
    # Adding a legacy flag to a learning agent is refused instead.
    resp = compile_(client, {"options": {"enable_agentic_memory": True}}, base=cfg)
    assert resp.status_code == 400
    assert "mutually exclusive" in resp.json()["detail"]


def test_merge_rejects_empty_name(client):
    base = _base_config(client)
    resp = compile_(client, {"name": "  "}, base=base)
    assert resp.status_code == 400
    assert "name: cannot be empty" in resp.json()["detail"]


def test_merge_options_overlay_reports_protected_keys(client):
    base = _base_config(client)
    resp = compile_(
        client,
        {"options": {"markdown": True, "dependencies": {}, "num_history_runs": 5}},
        base=base,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    cfg = body["component"]["config"]
    assert cfg["markdown"] is True
    assert cfg["num_history_runs"] == 5
    assert cfg["dependencies"] == base["dependencies"]
    assert body["warnings"] == ["options.dependencies ignored: protected key"]


# --------------------------------------------------------------------------
# schema
# --------------------------------------------------------------------------


def test_manifest_schema_route(client):
    resp = client.get("/manifests/schema")
    assert resp.status_code == 200
    schema = resp.json()
    assert schema["title"] == "Ixora agent manifest (ixora/v1)"
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) >= {"apiVersion", "kind", "tools", "options"}
