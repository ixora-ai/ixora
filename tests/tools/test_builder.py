"""Tests for :class:`agents.tools.builder.AgentBuilderTools`.

Covers the per-component scope embedding path added for the registry
rehydration feature: ``register_agent`` must stash ``_ibmi_toolsets``
and ``_ibmi_extra_tools`` on the three scoped IBMiCLITools entries
(``run_tool``, ``describe_tool``, ``list_tools``) and leave the other
entries (``run_sql``, ``list_schemas``, ...) untouched. The registry
pops those keys at rehydration time to construct a scoped
``IBMiCLITools`` per component.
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
    def __init__(self, status_code: int = 200) -> None:
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=None)  # type: ignore[arg-type]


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
        return _FakeResponse(200)

    monkeypatch.setattr(httpx, "post", _fake_post)
    return captured


def test_register_agent_embeds_ibmi_scope(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The three scoped entries carry _ibmi_toolsets; others do not."""
    captured = _capture_post(monkeypatch)

    result = builder.register_agent(
        agent_id="charlie",
        name="Charlie Agent",
        description="demo",
        instructions="Do charlie things.",
        toolsets=["daily_health"],
    )
    payload = json.loads(result)
    assert payload["ok"] is True

    tools = captured["json"]["config"]["tools"]
    tools_by_name = {t["name"]: t for t in tools}

    for scoped in ("run_tool", "describe_tool", "list_tools"):
        assert tools_by_name[scoped]["_ibmi_toolsets"] == ["daily_health"]
        assert tools_by_name[scoped]["_ibmi_extra_tools"] == []

    # Untouched entries: no stash keys leak onto them.
    for unscoped in (
        "run_sql",
        "list_schemas",
        "list_tables",
        "list_columns",
        "describe",
        "validate_sql",
    ):
        assert "_ibmi_toolsets" not in tools_by_name[unscoped]
        assert "_ibmi_extra_tools" not in tools_by_name[unscoped]


def test_register_agent_reads_custom_yaml_for_extras(
    builder: AgentBuilderTools,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Tool names declared in the agent's YAML populate _ibmi_extra_tools."""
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
    description: demo
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
  another_tool:
    source: default
    description: demo2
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
    )

    tools = captured["json"]["config"]["tools"]
    run_tool = next(t for t in tools if t["name"] == "run_tool")
    assert set(run_tool["_ibmi_extra_tools"]) == {"charlie_custom", "another_tool"}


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
    )

    tools = captured["json"]["config"]["tools"]
    run_tool = next(t for t in tools if t["name"] == "run_tool")
    assert run_tool["_ibmi_extra_tools"] == []
    assert run_tool["_ibmi_toolsets"] == ["daily_health"]
