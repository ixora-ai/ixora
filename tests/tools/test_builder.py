"""Tests for :class:`agents.tools.builder.AgentBuilderTools`.

Covers the per-component scope flow where ``register_agent`` writes
tool scope into ``config.dependencies`` — Agno copies that fresh into
``run_context.dependencies`` on every run, and
``IBMiToolkit._resolve_scope`` reads it at call time. The registry
sees the component config as completely plain — no custom tool-dict
keys, no rehydration branch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

import agents.tools.builder as builder_mod
import agents.tools.ibmi_studio_shared as shared_mod
from agents.tools.builder import AgentBuilderTools


class _FakeResponse:
    def __init__(self, status_code: int = 200, body: Any = None) -> None:
        self.status_code = status_code
        self._body = body or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=None)  # type: ignore[arg-type]

    def json(self) -> Any:
        return self._body


@pytest.fixture
def builder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AgentBuilderTools:
    """Builder toolkit pointed at an isolated USER_TOOLS_DIR."""
    monkeypatch.setattr(builder_mod, "USER_TOOLS_DIR", tmp_path)
    # The YAML-scope helpers moved to ibmi_studio_shared; patch its copy too so
    # register_agent/update_agent read the isolated dir, not the real one.
    monkeypatch.setattr(shared_mod, "USER_TOOLS_DIR", tmp_path)
    return AgentBuilderTools()


def _capture_post(
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def _fake_post(url: str, *, json: Any, timeout: int) -> _FakeResponse:
        captured["url"] = url
        captured["json"] = json
        return _FakeResponse(200, body={"version": 2})

    monkeypatch.setattr(httpx, "post", _fake_post)
    return captured


def test_register_agent_writes_dependencies(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The config carries ``dependencies.ibmi_*`` keys and NO tool-dict stash."""
    captured = _capture_post(monkeypatch)

    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="Do charlie things.",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )
    payload = json.loads(result)
    assert payload["ok"] is True

    config = captured["json"]["config"]

    # Scope is in config.dependencies.
    deps = config["dependencies"]
    assert deps["ibmi_toolsets"] == ["daily_health"]
    assert deps["ibmi_extra_tools"] == []
    assert deps["ibmi_extra_inventory"] == []

    # Tool dicts are plain — no _ibmi_* leakage.
    for tool in config["tools"]:
        assert "_ibmi_toolsets" not in tool
        assert "_ibmi_extra_tools" not in tool
        assert "_ibmi_extra_inventory" not in tool


def test_register_agent_reads_custom_yaml_for_inventory(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """YAML-defined tools flow into dependencies.ibmi_extra_inventory with metadata."""
    agent_dir = tmp_path / "charlie"
    agent_dir.mkdir()
    (agent_dir / "tools.yaml").write_text(
        """
sources:
  default:
    host: x
tools:
  charlie_custom:
    source: default
    description: "demo description"
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
    parameters:
      - name: limit
        type: integer
      - name: schema
        type: string
  another_tool:
    source: default
    description: "second tool"
    statement: "SELECT 2 FROM SYSIBM.SYSDUMMY1"
"""
    )

    captured = _capture_post(monkeypatch)

    builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="Do charlie things.",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )

    deps = captured["json"]["config"]["dependencies"]
    assert set(deps["ibmi_extra_tools"]) == {"charlie_custom", "another_tool"}

    inventory_by_name = {e["name"]: e for e in deps["ibmi_extra_inventory"]}
    assert inventory_by_name["charlie_custom"]["description"] == "demo description"
    assert inventory_by_name["charlie_custom"]["parameters"] == ["limit", "schema"]
    assert inventory_by_name["another_tool"]["description"] == "second tool"


def test_register_agent_includes_write_tools_in_tool_list(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Generated agents must include ``validate_and_run_sql`` and ``run_cl``
    in their tool list so the registry's ``_function_lookup`` resolves them
    to the shared ``IBMiToolkit()`` singleton's live Function objects —
    which already carry ``requires_confirmation=True`` for both (wired at
    Toolkit construction time)."""
    captured = _capture_post(monkeypatch)

    builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="Do charlie things.",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )

    config = captured["json"]["config"]
    tool_names = {t["name"] for t in config["tools"]}
    assert "validate_and_run_sql" in tool_names
    assert "run_sql" not in tool_names
    assert "run_cl" in tool_names
    # Plain tool dicts — no dead-code ``requires_confirmation_tools``
    # field at the config root (Agent.__init__ doesn't read it).
    assert "requires_confirmation_tools" not in config


def test_register_agent_rejects_unknown_toolset(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown toolset names short-circuit before the POST."""

    def _never_called(*args: Any, **kwargs: Any) -> _FakeResponse:
        raise AssertionError("httpx.post should not be called on validation failure")

    monkeypatch.setattr(httpx, "post", _never_called)

    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="Do charlie things.",
        toolsets=["not_a_real_toolset"],
        db_id="agentos-db",
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "Unknown toolsets" in payload["error"]


def test_register_agent_no_yaml_is_toolset_only(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Agents without a tools.yaml file register with empty extras."""
    captured = _capture_post(monkeypatch)

    builder.register_agent(
        agent_id="agent_without_yaml",
        name="No YAML",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )

    deps = captured["json"]["config"]["dependencies"]
    assert deps["ibmi_toolsets"] == ["daily_health"]
    assert deps["ibmi_extra_tools"] == []
    assert deps["ibmi_extra_inventory"] == []


def test_update_agent_scope_posts_new_version(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """update_agent_scope fetches current config then POSTs a new version."""
    # Fake the GET /configs/current response — carries everything
    # except dependencies (or a stale scope we want replaced).
    current_config = {
        "name": "Charlie",
        "description": "old",
        "instructions": "old ins",
        "model": {"id": "claude-haiku-4-5"},
        "dependencies": {
            "ibmi_toolsets": ["daily_health"],
            "ibmi_extra_tools": [],
            "ibmi_extra_inventory": [],
        },
        "tools": [{"name": "run_sql"}, {"name": "run_tool"}],
    }

    def _fake_get(url: str, *, timeout: int) -> _FakeResponse:
        assert "charlie-abc123/configs/current" in url
        return _FakeResponse(200, body={"config": current_config})

    captured_post: dict[str, Any] = {}

    def _fake_post(url: str, *, json: Any, timeout: int) -> _FakeResponse:
        captured_post["url"] = url
        captured_post["json"] = json
        return _FakeResponse(201, body={"version": 2})

    monkeypatch.setattr(httpx, "get", _fake_get)
    monkeypatch.setattr(httpx, "post", _fake_post)

    # Write a YAML for charlie so extras get refreshed from disk.
    agent_dir = tmp_path / "charlie"
    agent_dir.mkdir()
    (agent_dir / "tools.yaml").write_text(
        """
tools:
  new_tool:
    source: default
    description: "fresh tool"
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
"""
    )

    result = builder.update_agent_scope(
        component_id="charlie-abc123",
        agent_id="charlie",
        toolsets=["performance"],
    )
    payload = json.loads(result)
    assert payload["ok"] is True
    assert payload["version"] == 2

    # POSTed to configs endpoint (new version), not /components.
    assert "charlie-abc123/configs" in captured_post["url"]
    assert captured_post["json"]["stage"] == "published"

    # Dependencies replaced with the new scope + refreshed extras.
    new_deps = captured_post["json"]["config"]["dependencies"]
    assert new_deps["ibmi_toolsets"] == ["performance"]
    assert new_deps["ibmi_extra_tools"] == ["new_tool"]
    assert new_deps["ibmi_extra_inventory"][0]["description"] == "fresh tool"

    # Non-scope fields preserved from the fetched config.
    posted_config = captured_post["json"]["config"]
    assert posted_config["instructions"] == "old ins"
    assert posted_config["tools"] == current_config["tools"]


def test_get_tool_yaml_schema_flattens_live_schema(
    builder: AgentBuilderTools,
) -> None:
    """The schema guide is derived live from sql-tools-config.schema.json
    — new keys surface automatically, and the ``min``/``max`` short-form
    quirk is included in the mistakes list so the LLM sees it before
    drifting to ``minimum``/``maximum``."""
    result = builder.get_tool_yaml_schema()
    payload = json.loads(result)
    assert payload["ok"] is True

    # Tool-level fields include the required ones from the live schema.
    tool_fields = payload["tool_fields"]
    assert "source" in tool_fields
    assert "(required)" in tool_fields["source"]
    assert "description" in tool_fields
    assert "statement" in tool_fields
    assert "parameters" in tool_fields
    assert "security" in tool_fields

    # Parameter keys include both the required ones and the quirks
    # the LLM keeps drifting on.
    param_fields = payload["parameter_fields"]
    assert "name" in param_fields
    assert "type" in param_fields
    assert "(required)" in param_fields["name"]
    assert "(required)" in param_fields["type"]
    assert "min" in param_fields
    assert "max" in param_fields
    assert "minLength" in param_fields
    assert "maxLength" in param_fields
    assert "enum" in param_fields
    assert "pattern" in param_fields
    assert "itemType" in param_fields
    # The wrong JSON-Schema-draft keys must NOT appear — the schema
    # uses short form and this guide reflects that.
    assert "minimum" not in param_fields
    assert "maximum" not in param_fields

    # Security block surfaces.
    assert "readOnly" in payload["security_fields"]

    # Example is non-empty and not the stale minimum/maximum form.
    assert "min: 1" in payload["example"]
    assert "max: 500" in payload["example"]
    assert "minimum:" not in payload["example"]

    # Common mistakes mention the short-form gotcha specifically.
    joined = " ".join(payload["common_mistakes"]).lower()
    assert "min" in joined and "minimum" in joined


def test_list_available_databases_returns_registry_entries(
    builder: AgentBuilderTools,
) -> None:
    """list_available_databases reads live from registry.databases."""
    result = builder.list_available_databases()
    payload = json.loads(result)
    assert payload["ok"] is True
    ids = [db["id"] for db in payload["databases"]]
    # The project currently registers exactly one postgres db, but
    # the test should keep working if more are added — just assert
    # the expected id is present.
    assert "agentos-db" in ids


def test_register_agent_rejects_unknown_db_id(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown db_id short-circuits before the POST."""

    def _never_called(*args: Any, **kwargs: Any) -> _FakeResponse:
        raise AssertionError("httpx.post should not be called on validation failure")

    monkeypatch.setattr(httpx, "post", _never_called)

    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="not-a-real-db",
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "Unknown db_id" in payload["error"]


def test_register_agent_writes_db_reference(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Registered agent config carries config.db = {id: <db_id>}."""
    captured = _capture_post(monkeypatch)

    builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )

    config = captured["json"]["config"]
    assert config["db"] == {"id": "agentos-db"}


def test_update_agent_scope_rejects_unknown_toolset(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _never_called_get(*args: Any, **kwargs: Any) -> _FakeResponse:
        raise AssertionError("httpx.get should not be called on validation failure")

    def _never_called_post(*args: Any, **kwargs: Any) -> _FakeResponse:
        raise AssertionError("httpx.post should not be called on validation failure")

    monkeypatch.setattr(httpx, "get", _never_called_get)
    monkeypatch.setattr(httpx, "post", _never_called_post)

    result = builder.update_agent_scope(
        component_id="x-y",
        agent_id="x",
        toolsets=["not_a_real_toolset"],
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "Unknown toolsets" in payload["error"]


# ===========================================================================
# register_agent — the 5-section Agno-Studio config surface
# ===========================================================================


def _stub_get_post(
    monkeypatch: pytest.MonkeyPatch,
    current_config: dict[str, Any],
) -> dict[str, Any]:
    """Stub ``httpx.get`` → ``{"config": current_config}`` and ``httpx.post`` →
    capture the new-version payload. Returns the capture dict."""
    captured: dict[str, Any] = {}

    def _fake_get(url: str, *, timeout: int) -> _FakeResponse:
        captured["get_url"] = url
        return _FakeResponse(200, body={"config": current_config})

    def _fake_post(url: str, *, json: Any, timeout: int) -> _FakeResponse:
        captured["post_url"] = url
        captured["json"] = json
        return _FakeResponse(201, body={"version": 3})

    monkeypatch.setattr(httpx, "get", _fake_get)
    monkeypatch.setattr(httpx, "post", _fake_post)
    return captured


def _never_called(*args: Any, **kwargs: Any) -> _FakeResponse:
    raise AssertionError("httpx call should not happen on validation failure")


def test_register_agent_default_model_id(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ``model_id`` → config.model derived from DEFAULT_MODEL_ID."""
    from agents.config import DEFAULT_MODEL_ID

    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )
    model = captured["json"]["config"]["model"]
    assert model["id"] == DEFAULT_MODEL_ID.split(":", 1)[1]
    assert model["provider"] == "Anthropic"


def test_register_agent_custom_model_id(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit provider:model-id is resolved and serialized into config."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        model_id="anthropic:claude-haiku-4-5",
    )
    model = captured["json"]["config"]["model"]
    assert model["id"] == "claude-haiku-4-5"
    assert model["provider"] == "Anthropic"


def test_register_agent_bad_model_id_short_circuits(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unresolvable model id errors before the POST."""
    monkeypatch.setattr(httpx, "post", _never_called)
    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        model_id="bogus-provider:nothing",
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "could not be resolved" in payload["error"]


def test_register_agent_context_management_knobs(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§Context Management knobs land in config when set, absent when not."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        num_history_runs=10,
        add_history_to_context=True,
    )
    config = captured["json"]["config"]
    assert config["num_history_runs"] == 10
    assert config["add_history_to_context"] is True

    captured2 = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="d",
        name="D",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )
    config2 = captured2["json"]["config"]
    assert "num_history_runs" not in config2
    assert "add_history_to_context" not in config2


def test_register_agent_session_state_knobs(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§Session State knobs land in config; session_state stays a dict."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        session_state={"counter": 0},
        add_session_state_to_context=True,
        enable_agentic_state=True,
    )
    config = captured["json"]["config"]
    assert config["session_state"] == {"counter": 0}
    assert config["add_session_state_to_context"] is True
    assert config["enable_agentic_state"] is True


def test_register_agent_session_state_string_parsed_or_rejected(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A JSON-string session_state is parsed; invalid JSON errors before POST."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        session_state='{"x": 1}',  # type: ignore[arg-type]
    )
    assert captured["json"]["config"]["session_state"] == {"x": 1}

    monkeypatch.setattr(httpx, "post", _never_called)
    result = builder.register_agent(
        agent_id="d",
        name="D",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        session_state="not json",  # type: ignore[arg-type]
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "session_state" in payload["error"]


def test_register_agent_memory_toggles_mutually_exclusive(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both memory toggles → error before POST; each alone lands in config."""
    monkeypatch.setattr(httpx, "post", _never_called)
    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        enable_agentic_memory=True,
        update_memory_on_run=True,
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "mutually exclusive" in payload["error"]

    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="d",
        name="D",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        enable_agentic_memory=True,
    )
    assert captured["json"]["config"]["enable_agentic_memory"] is True
    assert "update_memory_on_run" not in captured["json"]["config"]


def test_register_agent_advanced_metadata_and_overrides(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """metadata is set; config_overrides keys merge at the config root."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        metadata={"team": "db"},
        config_overrides={"cache_session": True, "markdown": False},
    )
    config = captured["json"]["config"]
    assert config["metadata"] == {"team": "db"}
    assert config["cache_session"] is True
    assert config["markdown"] is False


def test_register_agent_overrides_cannot_clobber_tools_deps_db(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """config_overrides may not override tools / dependencies / db."""
    captured = _capture_post(monkeypatch)
    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        config_overrides={
            "tools": [],
            "dependencies": {},
            "db": {"id": "evil"},
            "markdown": True,
        },
    )
    payload = json.loads(result)
    assert payload["ok"] is True
    assert sorted(payload["stripped_overrides"]) == ["db", "dependencies", "tools"]

    config = captured["json"]["config"]
    assert config["tools"] == builder_mod._IBMI_CLI_TOOLS
    assert config["dependencies"]["ibmi_toolsets"] == ["daily_health"]
    assert config["db"] == {"id": "agentos-db"}
    assert config["markdown"] is True  # the harmless override still applied


def test_register_agent_explicit_component_id(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit component_id is used verbatim — no uuid suffix."""
    captured = _capture_post(monkeypatch)
    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        component_id="my-special-agent",
    )
    payload = json.loads(result)
    assert payload["component_id"] == "my-special-agent"
    assert captured["json"]["component_id"] == "my-special-agent"


def test_register_agent_stage_draft(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """stage='draft' is forwarded; an unknown stage errors before POST."""
    captured = _capture_post(monkeypatch)
    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
        stage="draft",
    )
    payload = json.loads(result)
    assert payload["stage"] == "draft"
    assert captured["json"]["stage"] == "draft"

    monkeypatch.setattr(httpx, "post", _never_called)
    bad = json.loads(
        builder.register_agent(
            agent_id="d",
            name="D",
            description="demo",
            instructions="x",
            toolsets=["daily_health"],
            db_id="agentos-db",
            stage="bogus",
        )
    )
    assert bad["ok"] is False
    assert "stage must be" in bad["error"]


def test_register_agent_preserves_hardcoded_tool_list(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The IBM i CLI tool list in the config is exactly the known 10 names."""
    captured = _capture_post(monkeypatch)
    builder.register_agent(
        agent_id="charlie",
        name="Charlie",
        description="demo",
        instructions="x",
        toolsets=["daily_health"],
        db_id="agentos-db",
    )
    names = [t["name"] for t in captured["json"]["config"]["tools"]]
    assert names == [
        "validate_and_run_sql",
        "run_cl",
        "run_tool",
        "describe_tool",
        "list_tools",
        "list_schemas",
        "list_tables",
        "list_columns",
        "describe",
        "validate_sql",
    ]
    assert "run_sql" not in names


# ===========================================================================
# update_agent — full-field editing
# ===========================================================================


def _editable_config() -> dict[str, Any]:
    return {
        "name": "Charlie",
        "description": "old desc",
        "instructions": "old ins",
        "model": {"id": "claude-haiku-4-5", "name": "Claude", "provider": "Anthropic"},
        "db": {"id": "agentos-db"},
        "dependencies": {
            "ibmi_toolsets": ["daily_health"],
            "ibmi_extra_tools": [],
            "ibmi_extra_inventory": [],
        },
        "tools": [{"name": "run_sql"}, {"name": "run_tool"}],
    }


def test_update_agent_changes_model_and_instructions(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """update_agent merges only the passed fields; tools/deps preserved."""
    current = _editable_config()
    captured = _stub_get_post(monkeypatch, current)
    result = builder.update_agent(
        component_id="charlie-abc123",
        agent_id="charlie",
        model_id="anthropic:claude-sonnet-4-6",
        instructions="new ins",
    )
    payload = json.loads(result)
    assert payload["ok"] is True
    assert payload["version"] == 3
    assert set(payload["changed_keys"]) == {"model", "instructions"}

    new_config = captured["json"]["config"]
    assert new_config["instructions"] == "new ins"
    assert new_config["model"]["id"] == "claude-sonnet-4-6"
    assert new_config["tools"] == current["tools"]
    assert new_config["dependencies"] == current["dependencies"]
    assert captured["json"]["stage"] == "published"
    assert "charlie-abc123/configs" in captured["post_url"]


def test_update_agent_toolsets_refreshes_dependencies_only(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """update_agent(toolsets=...) refreshes scope and re-reads tools.yaml."""
    agent_dir = tmp_path / "charlie"
    agent_dir.mkdir()
    (agent_dir / "tools.yaml").write_text(
        """
tools:
  fresh_tool:
    source: default
    description: "fresh"
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
"""
    )
    current = _editable_config()
    captured = _stub_get_post(monkeypatch, current)
    result = builder.update_agent(
        component_id="charlie-abc123",
        agent_id="charlie",
        toolsets=["performance"],
    )
    payload = json.loads(result)
    assert payload["changed_keys"] == ["dependencies"]

    new_config = captured["json"]["config"]
    assert new_config["dependencies"]["ibmi_toolsets"] == ["performance"]
    assert new_config["dependencies"]["ibmi_extra_tools"] == ["fresh_tool"]
    # Everything else preserved.
    assert new_config["instructions"] == "old ins"
    assert new_config["model"] == current["model"]
    assert new_config["tools"] == current["tools"]


def test_update_agent_rejects_bad_inputs(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arg-level validation short-circuits before any HTTP call."""
    monkeypatch.setattr(httpx, "get", _never_called)
    monkeypatch.setattr(httpx, "post", _never_called)

    bad_model = json.loads(
        builder.update_agent(
            component_id="c-1", agent_id="c", model_id="bogus-provider:x"
        )
    )
    assert bad_model["ok"] is False and "could not be resolved" in bad_model["error"]

    bad_stage = json.loads(
        builder.update_agent(component_id="c-1", agent_id="c", stage="nope")
    )
    assert bad_stage["ok"] is False and "stage must be" in bad_stage["error"]

    both_memory = json.loads(
        builder.update_agent(
            component_id="c-1",
            agent_id="c",
            enable_agentic_memory=True,
            update_memory_on_run=True,
        )
    )
    assert both_memory["ok"] is False and "mutually exclusive" in both_memory["error"]

    bad_toolset = json.loads(
        builder.update_agent(
            component_id="c-1", agent_id="c", toolsets=["not_a_real_toolset"]
        )
    )
    assert bad_toolset["ok"] is False and "Unknown toolsets" in bad_toolset["error"]

    bad_db = json.loads(
        builder.update_agent(component_id="c-1", agent_id="c", db_id="not-a-real-db")
    )
    assert bad_db["ok"] is False and "Unknown db_id" in bad_db["error"]


def test_update_agent_detects_merged_memory_conflict(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A merged config with both memory toggles set is rejected after fetch."""
    current = _editable_config()
    current["update_memory_on_run"] = True

    def _fake_get(url: str, *, timeout: int) -> _FakeResponse:
        return _FakeResponse(200, body={"config": current})

    monkeypatch.setattr(httpx, "get", _fake_get)
    monkeypatch.setattr(httpx, "post", _never_called)

    result = builder.update_agent(
        component_id="c-1",
        agent_id="c",
        enable_agentic_memory=True,
    )
    payload = json.loads(result)
    assert payload["ok"] is False
    assert "mutually exclusive" in payload["error"]


# ===========================================================================
# get_agent_config_schema / list_available_models
# ===========================================================================


def test_get_agent_config_schema_lists_five_sections(
    builder: AgentBuilderTools,
) -> None:
    """The config-form reference covers all five sections + the passthrough."""
    payload = json.loads(builder.get_agent_config_schema())
    assert payload["ok"] is True
    assert set(payload["sections"]) == {
        "1_basics",
        "2_context_management",
        "3_session_state",
        "4_agent_memory",
        "5_advanced",
    }
    assert "stage" in payload
    assert payload["passthrough_note"]
    assert isinstance(payload["extra_agent_kwargs_sample"], list)
    assert payload["extra_agent_kwargs_sample"]  # non-empty

    # The sample is filtered against the real Agent signature.
    from agno.agent import Agent
    import inspect as _inspect

    real_params = set(_inspect.signature(Agent.__init__).parameters)
    assert set(payload["extra_agent_kwargs_sample"]) <= real_params

    joined = " ".join(payload["common_mistakes"]).lower()
    assert "mutually exclusive" in joined
    assert "json object" in joined


def test_list_available_models_includes_defaults(
    builder: AgentBuilderTools,
) -> None:
    """list_available_models surfaces the project default + an availability flag."""
    from agents.config import DEFAULT_MODEL_ID

    payload = json.loads(builder.list_available_models())
    assert payload["ok"] is True
    assert payload["default"] == DEFAULT_MODEL_ID
    ids = [m["id"] for m in payload["models"]]
    assert DEFAULT_MODEL_ID in ids
    for entry in payload["models"]:
        assert isinstance(entry["available"], bool)
        assert entry["source"] in {"registry", "default", "team_default", "curated"}
    # The known-good Anthropic models resolve without an API key.
    by_id = {m["id"]: m for m in payload["models"]}
    assert by_id["anthropic:claude-haiku-4-5"]["available"] is True


def test_register_agent_tool_schema_smoke() -> None:
    """The expanded register_agent / update_agent signatures build a clean
    tool schema (guards the long-signature concern — no `*`-keyword-only)."""
    t = AgentBuilderTools()
    for tool_name, expected in (
        (
            "register_agent",
            {"model_id", "stage", "num_history_runs", "config_overrides"},
        ),
        ("update_agent", {"component_id", "model_id", "stage", "metadata"}),
    ):
        fn = t.functions[tool_name]
        fn.process_entrypoint()
        props = set((fn.parameters or {}).get("properties", {}))
        assert expected <= props, (tool_name, sorted(props))
