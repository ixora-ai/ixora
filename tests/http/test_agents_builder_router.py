"""HTTP-tier tests for the agents builder router (``POST /agents:apply`` +
``DELETE /agents/{id}``).

The agno ``db`` layer is mocked so these stay fast and deterministic — they
exercise the NEW logic (mode branching, friendly→agno assembly, validation,
tool-YAML writing, the apply-diff). The real component round-trip + rehydration
is proven by the end-to-end workflow against the live stack.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agents.tools.ibmi_studio_shared as shared_mod
import app.agents_builder_router as router_mod
import registry.databases as databases_mod
from agents.tools.ibmi_studio_shared import _IBMI_CLI_TOOLS

_MODEL = "anthropic:claude-sonnet-4-6"
_INLINE_TOOL = {
    "long_running_sql": {
        "source": "default",
        "description": "Long running SQL",
        "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1 FETCH FIRST :limit ROWS ONLY",
        "parameters": [{"name": "limit", "type": "integer", "default": 1, "min": 1}],
        "security": {"readOnly": True},
    }
}


@pytest.fixture
def tools_dir(tmp_path, monkeypatch):
    """Point the legacy on-disk USER_TOOLS_DIR at a temp dir."""
    monkeypatch.setattr(shared_mod, "USER_TOOLS_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def client(tools_dir) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.agents_builder_router)
    return TestClient(app)


@pytest.fixture
def known_knowledge(monkeypatch):
    """Stub the knowledge registry so name validation needs no Postgres."""
    monkeypatch.setattr(
        databases_mod,
        "create_knowledge_entries",
        lambda: [SimpleNamespace(name="User Documents")],
    )


def mock_db(
    monkeypatch,
    *,
    existing: dict[str, Any] | None = None,
    current_config: dict[str, Any] | None = None,
    deleted: bool = True,
) -> MagicMock:
    db = MagicMock()
    db.id = "agentos-db"
    db.to_dict.return_value = {"id": "agentos-db", "type": "PostgresDb"}
    db.get_component.return_value = existing
    db.get_config.return_value = current_config
    db.create_component_with_config.return_value = (
        {"component_id": "x"},
        {"version": 1},
    )
    db.upsert_config.return_value = {"version": 2}
    db.delete_component.return_value = deleted
    monkeypatch.setattr(router_mod, "get_postgres_db", lambda *a, **k: db)
    return db


# --------------------------------------------------------------------------
# create / apply
# --------------------------------------------------------------------------


def test_create_new_builds_agno_config(client, monkeypatch):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={"name": "Active Jobs Monitor", "mode": "create", "model": _MODEL},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["component_id"] == "active-jobs-monitor"
    assert body["action"] == "created"
    assert body["stage"] == "published"

    kwargs = db.create_component_with_config.call_args.kwargs
    assert kwargs["component_id"] == "active-jobs-monitor"
    assert kwargs["component_type"] == router_mod.DbComponentType.AGENT
    cfg = kwargs["config"]
    # The fixed IBM i CLI toolkit, in contract order.
    assert [t["name"] for t in cfg["tools"]] == [t["name"] for t in _IBMI_CLI_TOOLS]
    assert cfg["model"]["provider"] == "Anthropic"
    assert cfg["dependencies"]["ibmi_toolsets"] == []
    # db reference enriched by _resolve_db_in_config.
    assert cfg["db"]["id"] == "agentos-db"


def test_create_with_options_passthrough(client, monkeypatch):
    """create-mode ``options`` splits into named builder kwargs + arbitrary
    agno passthrough (config_overrides). Mirrors the update-path coverage in
    ``test_update_options_and_db`` for the create path the CLI ``--options``
    flag exercises.
    """
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "Configured Agent",
            "mode": "create",
            "model": _MODEL,
            "options": {"num_history_runs": 5, "markdown": True},
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    assert cfg["num_history_runs"] == 5  # known builder option → named kwarg
    assert cfg["markdown"] is True  # unknown option → passthrough override


def test_create_duplicate_returns_409(client, monkeypatch):
    mock_db(monkeypatch, existing={"component_id": "active-jobs-monitor"})
    resp = client.post(
        "/agents:apply",
        json={"id": "active-jobs-monitor", "name": "X", "mode": "create"},
    )
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"]


def test_apply_absent_creates(client, monkeypatch):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post("/agents:apply", json={"name": "Foo", "mode": "apply"})
    assert resp.status_code == 200
    assert resp.json()["action"] == "created"
    db.create_component_with_config.assert_called_once()


def test_apply_unchanged_skips_new_version(client, monkeypatch):
    body = {"id": "foo", "name": "Foo", "mode": "apply", "model": _MODEL}
    # First call (create path) to capture the canonical assembled config.
    db1 = mock_db(monkeypatch, existing=None)
    client.post("/agents:apply", json=body)
    built = db1.create_component_with_config.call_args.kwargs["config"]

    # Now it "exists" with byte-identical config → unchanged, no upsert.
    db2 = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config={"config": built, "version": 1, "stage": "published"},
    )
    resp = client.post("/agents:apply", json=body)
    assert resp.status_code == 200
    assert resp.json()["action"] == "unchanged"
    assert resp.json()["version"] == 1
    db2.upsert_config.assert_not_called()


def test_apply_diff_creates_new_version(client, monkeypatch):
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config={
            "config": {"name": "stale"},
            "version": 1,
            "stage": "published",
        },
    )
    resp = client.post(
        "/agents:apply", json={"id": "foo", "name": "Foo", "mode": "apply"}
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "updated"
    assert resp.json()["version"] == 2
    db.upsert_config.assert_called_once()


# --------------------------------------------------------------------------
# update (sparse merge)
# --------------------------------------------------------------------------


def test_update_absent_returns_404(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply", json={"id": "ghost", "mode": "update", "stage": "draft"}
    )
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]


def test_update_partial_preserves_unset_fields(client, monkeypatch):
    current = {
        "name": "Original",
        "instructions": "old mission",
        "model": {"id": "claude-sonnet-4-6", "name": "Claude", "provider": "Anthropic"},
        "db": {"id": "agentos-db"},
        "tools": [dict(t) for t in _IBMI_CLI_TOOLS],
        "dependencies": {"ibmi_toolsets": ["daily_health"], "ibmi_extra_tools": []},
    }
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config={"config": current, "version": 3, "stage": "published"},
    )
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "instructions": "new mission",
            "stage": "draft",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["action"] == "updated"

    new_cfg = db.upsert_config.call_args.kwargs["config"]
    assert new_cfg["instructions"] == "new mission"
    assert new_cfg["name"] == "Original"  # untouched
    assert new_cfg["dependencies"]["ibmi_toolsets"] == ["daily_health"]  # untouched
    assert db.upsert_config.call_args.kwargs["stage"] == "draft"


# --------------------------------------------------------------------------
# validation / errors
# --------------------------------------------------------------------------


def test_unsupported_kind_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post("/agents:apply", json={"name": "T", "kind": "Team"})
    assert resp.status_code == 400
    assert "only 'Agent'" in resp.json()["detail"]


def test_bad_model_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply", json={"name": "Foo", "model": "notaprovider:notamodel"}
    )
    assert resp.status_code == 400


def test_unknown_toolset_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply", json={"name": "Foo", "toolsets": ["does-not-exist"]}
    )
    assert resp.status_code == 400
    assert "Unknown toolsets" in resp.json()["detail"]


def test_missing_name_and_id_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post("/agents:apply", json={"mode": "create"})
    assert resp.status_code == 400


# --------------------------------------------------------------------------
# knowledge
# --------------------------------------------------------------------------


def test_create_with_knowledge_stores_name_dict(client, monkeypatch, known_knowledge):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "KB Agent",
            "mode": "create",
            "model": _MODEL,
            "knowledge": "User Documents",
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    assert cfg["knowledge"] == {"name": "User Documents"}


def test_create_with_unknown_knowledge_400(client, monkeypatch, known_knowledge):
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={"name": "Foo", "mode": "create", "knowledge": "Nope"},
    )
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "Unknown knowledge base" in detail
    assert "User Documents" in detail  # lists available names


# --------------------------------------------------------------------------
# ibmiTools
# --------------------------------------------------------------------------


def test_inline_tool_stored_in_config_and_scoped(client, monkeypatch, tools_dir):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "id": "jobs",
            "name": "Jobs",
            "mode": "create",
            "ibmiTools": [_INLINE_TOOL],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tools_written"] == 1

    # Custom tools travel in the config, not on disk.
    assert not (tools_dir / "jobs" / "tools.yaml").exists()
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    deps = cfg["dependencies"]
    assert "long_running_sql" in deps["ibmi_extra_tools"]
    assert "long_running_sql" in deps["ibmi_tools"]
    # No durable path reference and no credential-shaped placeholders in the DB.
    assert "ibmi_tools_dir" not in deps
    assert "${DB2i_" not in deps["ibmi_tools"]


def test_invalid_tool_yaml_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    # Missing the schema-required 'description' and 'source'.
    bad = {"broken_tool": {"statement": "SELECT 1"}}
    resp = client.post("/agents:apply", json={"name": "Foo", "ibmiTools": [bad]})
    assert resp.status_code == 400
    assert "Invalid IBM i tool YAML" in resp.json()["detail"]


# --------------------------------------------------------------------------
# delete
# --------------------------------------------------------------------------


def test_delete_existing_204(client, monkeypatch):
    db = mock_db(monkeypatch, existing={"component_id": "foo"}, deleted=True)
    resp = client.delete("/agents/foo")
    assert resp.status_code == 204
    # Archive (agno 3.0 semantics), never hard delete: the archived row is what
    # lets agno refuse to re-enable the schedules the cascade disabled (#254).
    db.delete_component.assert_called_once_with("foo")


def test_delete_pinned_by_live_team_409(client, monkeypatch):
    from agno.db.base import ComponentDependencyError

    db = mock_db(monkeypatch, existing={"component_id": "foo"})
    db.delete_component.side_effect = ComponentDependencyError(
        "Cannot delete foo: referenced by ops-team"
    )
    resp = client.delete("/agents/foo")
    assert resp.status_code == 409
    assert "referenced by ops-team" in resp.json()["detail"]


@pytest.mark.parametrize("mode", ["create", "apply", "update"])
def test_archived_id_409_names_restore(client, monkeypatch, mode):
    # The plain read hides an archived row, so without the include_deleted probe
    # this would surface as "already exists" (create/apply) or "not found" (update).
    db = mock_db(monkeypatch, existing=None)
    db.get_component.side_effect = lambda cid, **kw: (
        {"component_id": cid, "deleted_at": 1700000000}
        if kw.get("include_deleted")
        else None
    )
    resp = client.post(
        "/agents:apply", json={"id": "gone", "name": "Gone", "mode": mode}
    )
    assert resp.status_code == 409
    assert "archived" in resp.json()["detail"]
    assert "/components/gone/restore" in resp.json()["detail"]
    db.create_component_with_config.assert_not_called()
    db.upsert_config.assert_not_called()


def test_create_duplicate_valueerror_maps_to_409(client, monkeypatch):
    # get_component sees nothing (e.g. a soft-deleted row), but the underlying
    # create raises ValueError on the duplicate id — must surface as 409, not 500.
    db = mock_db(monkeypatch, existing=None)
    db.create_component_with_config.side_effect = ValueError("already exists")
    resp = client.post(
        "/agents:apply", json={"id": "dup", "name": "Dup", "mode": "apply"}
    )
    assert resp.status_code == 409
    assert "already exists" in resp.json()["detail"]


def test_delete_absent_404(client, monkeypatch):
    mock_db(monkeypatch, deleted=False)
    resp = client.delete("/agents/ghost")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]


# --------------------------------------------------------------------------
# update merge — exercise every field branch in _merge_partial_config
# --------------------------------------------------------------------------


def _existing_current() -> dict[str, Any]:
    return {
        "config": {
            "name": "Original",
            "instructions": "old",
            "model": {
                "id": "claude-sonnet-4-6",
                "name": "Claude",
                "provider": "Anthropic",
            },
            "db": {"id": "agentos-db"},
            "tools": [dict(t) for t in _IBMI_CLI_TOOLS],
            "dependencies": {"ibmi_toolsets": ["daily_health"], "ibmi_extra_tools": []},
        },
        "version": 5,
        "stage": "published",
    }


def test_update_model_and_metadata(client, monkeypatch):
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "model": _MODEL,
            "metadata": {"owner": "ops"},
            "description": "fresh",
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert cfg["model"]["provider"] == "Anthropic"
    assert cfg["metadata"] == {"owner": "ops"}
    assert cfg["description"] == "fresh"
    assert cfg["name"] == "Original"  # untouched


def test_update_options_and_db(client, monkeypatch):
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "db": "default",  # resolves to primary
            "options": {"num_history_runs": 7, "custom_flag": True},
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert cfg["db"]["id"] == "agentos-db"
    assert cfg["num_history_runs"] == 7
    assert cfg["custom_flag"] is True  # unknown option → passthrough


def test_update_toolsets_rebuilds_dependencies(client, monkeypatch):
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply",
        json={"id": "foo", "mode": "update", "toolsets": ["db_performance"]},
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert cfg["dependencies"]["ibmi_toolsets"] == ["db_performance"]


def test_update_unknown_db_400(client, monkeypatch):
    mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply", json={"id": "foo", "mode": "update", "db": "nope-db"}
    )
    assert resp.status_code == 400
    assert "Unknown db" in resp.json()["detail"]


def test_update_memory_exclusivity_400(client, monkeypatch):
    mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "options": {"enable_agentic_memory": True, "update_memory_on_run": True},
        },
    )
    assert resp.status_code == 400
    assert "mutually exclusive" in resp.json()["detail"]


def test_create_with_toolsets_and_file_fragment(client, monkeypatch, tools_dir):
    """ibmiTools given as a tools-file fragment (top-level 'tools'/'sources')."""
    db = mock_db(monkeypatch, existing=None)
    fragment = {
        "sources": {
            "default": {"host": "h", "user": "u", "password": "p", "port": 8076}
        },
        "tools": {
            "active_jobs": {
                "source": "default",
                "description": "Active jobs",
                "statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1",
                "security": {"readOnly": True},
            }
        },
    }
    resp = client.post(
        "/agents:apply",
        json={
            "id": "ops",
            "name": "Ops",
            "mode": "create",
            "toolsets": ["daily_health"],
            "ibmiTools": [fragment],
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tools_written"] == 1
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    assert cfg["dependencies"]["ibmi_toolsets"] == ["daily_health"]
    assert "active_jobs" in cfg["dependencies"]["ibmi_extra_tools"]


def test_invalid_mode_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post("/agents:apply", json={"name": "Foo", "mode": "sync"})
    assert resp.status_code == 400
    assert "mode must be" in resp.json()["detail"]


def test_unknown_manifest_key_422(client, monkeypatch):
    # extra='forbid' → a typo'd/unknown top-level key is rejected, not silently
    # dropped (which would yield a misconfigured agent).
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={"name": "Foo", "mode": "create", "instructionz": "typo"},
    )
    assert resp.status_code == 422


# --------------------------------------------------------------------------
# edge cases (second-pass review)
# --------------------------------------------------------------------------


def test_update_invalid_stage_400(client, monkeypatch):
    # Update path used to skip stage validation → a bad stage 500'd at
    # upsert_config. Stage is now validated for all modes up front.
    mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply", json={"id": "foo", "mode": "update", "stage": "garbage"}
    )
    assert resp.status_code == 400
    assert "stage must be one of" in resp.json()["detail"]


def test_apply_stage_change_creates_new_version(client, monkeypatch):
    # Byte-identical config but a different requested stage must NOT short-circuit
    # to "unchanged" — the stage change has to be persisted.
    body = {"id": "foo", "name": "Foo", "mode": "apply", "model": _MODEL}
    db1 = mock_db(monkeypatch, existing=None)
    client.post("/agents:apply", json=body)
    built = db1.create_component_with_config.call_args.kwargs["config"]

    db2 = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config={"config": built, "version": 1, "stage": "published"},
    )
    resp = client.post("/agents:apply", json={**body, "stage": "draft"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"] == "updated"
    db2.upsert_config.assert_called_once()
    assert db2.upsert_config.call_args.kwargs["stage"] == "draft"


def test_unknown_toolset_error_has_no_python_list_repr(client, monkeypatch):
    # The detail is surfaced verbatim by the CLI; it must not leak ['x'] reprs.
    mock_db(monkeypatch, existing=None)
    resp = client.post("/agents:apply", json={"name": "Foo", "toolsets": ["nope-zzz"]})
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "['" not in detail and "']" not in detail
    assert "nope-zzz" in detail


def test_update_empty_toolsets_wipes_scope(client, monkeypatch):
    # Explicit empty list (sparse update) clears the toolset scope — intended.
    db = mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),  # starts with ["daily_health"]
    )
    resp = client.post(
        "/agents:apply", json={"id": "foo", "mode": "update", "toolsets": []}
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert cfg["dependencies"]["ibmi_toolsets"] == []


def test_update_invalid_toolset_writes_no_orphan_tools_yaml(
    client, monkeypatch, tools_dir
):
    # ibmiTools + a bad toolset: validation must run BEFORE the tools.yaml write
    # so a rejected update leaves no orphan file out of sync with the config.
    mock_db(
        monkeypatch,
        existing={"component_id": "foo"},
        current_config=_existing_current(),
    )
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "ibmiTools": [_INLINE_TOOL],
            "toolsets": ["does-not-exist-zzz"],
        },
    )
    assert resp.status_code == 400
    assert "Unknown toolsets" in resp.json()["detail"]
    assert not (tools_dir / "foo" / "tools.yaml").exists()


def test_delete_keeps_legacy_tool_scope_dir(client, monkeypatch, tools_dir):
    # Archive is reversible: a restored legacy agent must still find its
    # on-disk tools. The id stays reserved, so no other agent can inherit them.
    mock_db(monkeypatch, existing={"component_id": "foo"}, deleted=True)
    tool_dir = tools_dir / "foo"
    tool_dir.mkdir()
    (tool_dir / "tools.yaml").write_text("tools: {}\n")

    resp = client.delete("/agents/foo")
    assert resp.status_code == 204
    assert (tool_dir / "tools.yaml").exists()


# --------------------------------------------------------------------------
# toolsets catalog (read-only; no db)
# --------------------------------------------------------------------------


def test_list_toolsets_returns_catalog(client):
    from agents.utils.tools import list_toolsets

    resp = client.get("/toolsets")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body) == len(list_toolsets())
    # Curated metadata projection — no raw entry internals leak.
    for item in body:
        assert set(item) == {"name", "title", "description", "tool_count"}


def test_get_toolset_returns_raw_entry(client):
    resp = client.get("/toolsets/daily_health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Raw passthrough: the toolsets.json entry exactly as stored.
    assert isinstance(body["tools"], list) and body["tools"]
    assert "source" in body
    assert "tool_metadata" in body
    assert body["title"]
    # Raw entry is NOT enriched with the metadata-only tool_count field.
    assert "tool_count" not in body


def test_get_toolset_unknown_404(client):
    resp = client.get("/toolsets/__nope__")
    assert resp.status_code == 404
    detail = resp.json()["detail"]
    assert detail == "Toolset '__nope__' not found"
    assert "[" not in detail  # no Python list repr


# --------------------------------------------------------------------------
# learning — the Studio knobs author config["learning"] as a registry reference
# --------------------------------------------------------------------------


def test_create_enable_learning_stores_registry_reference(client, monkeypatch):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "Learner",
            "mode": "create",
            "model": _MODEL,
            "options": {"enable_learning": True},
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    # The shared machine, by name — resolved from the registry on load.
    assert cfg["learning"] == {"name": "ixora"}
    # The knobs are authored into `learning`, never stored under their own names.
    assert "enable_learning" not in cfg
    assert "learning_name" not in cfg


def test_create_learning_name_stores_registry_reference(client, monkeypatch):
    db = mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "Learner",
            "mode": "create",
            "model": _MODEL,
            "options": {"learning_name": "ixora"},
        },
    )
    assert resp.status_code == 200, resp.text
    cfg = db.create_component_with_config.call_args.kwargs["config"]
    assert cfg["learning"] == {"name": "ixora"}


def test_create_unknown_learning_name_400(client, monkeypatch):
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "Learner",
            "mode": "create",
            "model": _MODEL,
            "options": {"learning_name": "shared-brain"},
        },
    )
    assert resp.status_code == 400
    assert "Unknown learning machine 'shared-brain'" in resp.json()["detail"]


def test_create_learning_with_legacy_memory_400(client, monkeypatch):
    """Both register update_user_memory; the legacy tool would shadow the store's."""
    mock_db(monkeypatch, existing=None)
    resp = client.post(
        "/agents:apply",
        json={
            "name": "Learner",
            "mode": "create",
            "model": _MODEL,
            "options": {"enable_learning": True, "enable_agentic_memory": True},
        },
    )
    assert resp.status_code == 400
    assert "mutually exclusive" in resp.json()["detail"]


def test_update_enable_learning_drops_legacy_memory_pair(client, monkeypatch):
    """Switching an agent to learning clears the pair it carried (Studio semantics)."""
    current = _existing_current()
    current["config"]["enable_agentic_memory"] = True
    db = mock_db(monkeypatch, existing={"component_id": "foo"}, current_config=current)
    resp = client.post(
        "/agents:apply",
        json={"id": "foo", "mode": "update", "options": {"enable_learning": True}},
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert cfg["learning"] == {"name": "ixora"}
    assert "enable_agentic_memory" not in cfg


def test_update_learning_name_empty_detaches(client, monkeypatch):
    current = _existing_current()
    current["config"]["learning"] = {"name": "ixora"}
    db = mock_db(monkeypatch, existing={"component_id": "foo"}, current_config=current)
    resp = client.post(
        "/agents:apply",
        json={"id": "foo", "mode": "update", "options": {"learning_name": ""}},
    )
    assert resp.status_code == 200, resp.text
    cfg = db.upsert_config.call_args.kwargs["config"]
    assert "learning" not in cfg


def test_update_legacy_flag_on_learning_agent_400(client, monkeypatch):
    current = _existing_current()
    current["config"]["learning"] = {"name": "ixora"}
    mock_db(monkeypatch, existing={"component_id": "foo"}, current_config=current)
    resp = client.post(
        "/agents:apply",
        json={
            "id": "foo",
            "mode": "update",
            "options": {"enable_agentic_memory": True},
        },
    )
    assert resp.status_code == 400
    assert "mutually exclusive" in resp.json()["detail"]
