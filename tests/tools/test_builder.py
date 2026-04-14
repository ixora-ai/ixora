"""Tests for :class:`agents.tools.builder.AgentBuilderTools`.

Covers the per-component scope flow where ``register_agent`` writes
tool scope into ``config.dependencies`` — Agno copies that fresh into
``run_context.dependencies`` on every run, and
``IBMiCLITools._resolve_scope`` reads it at call time. The registry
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
    """Generated agents must include ``run_sql`` and ``run_cl`` in
    their tool list so the registry's ``_function_lookup`` resolves
    them to the shared ``IBMiCLITools()`` singleton's live Function
    objects — which already carry ``requires_confirmation=True``
    for both (wired at Toolkit construction time)."""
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
    assert "run_sql" in tool_names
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
