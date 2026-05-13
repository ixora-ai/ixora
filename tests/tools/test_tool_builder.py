"""Tests for :class:`agents.tools.tool_builder.ToolBuilderTools`.

The SQL-YAML-tool authoring subset of AgentBuilderTools — create / read /
update (= overwrite) / delete of ``~/.ixora/user_tools/<agent_id>/tools.yaml``.
``create_tool_yaml`` is inherited from :mod:`agents.tools.builder` (which reads
``USER_TOOLS_DIR`` from its own namespace), so the fixture patches the name in
both modules.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import agents.tools.builder as builder_mod
import agents.tools.tool_builder as tool_builder_mod
from agents.tools.tool_builder import ToolBuilderTools

_VALID_TOOL_YAML = """\
tools:
  my_tool:
    source: default
    description: "Test tool — selects a constant"
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
"""

_TWO_TOOL_YAML = """\
tools:
  tool_a:
    source: default
    description: "First tool"
    statement: "SELECT 1 FROM SYSIBM.SYSDUMMY1"
  tool_b:
    source: default
    description: "Second tool"
    statement: "SELECT 2 FROM SYSIBM.SYSDUMMY1"
"""


@pytest.fixture
def tool_builder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> ToolBuilderTools:
    """ToolBuilderTools pointed at an isolated USER_TOOLS_DIR.

    Patched in both modules: ``create_tool_yaml`` lives on the parent in
    ``agents.tools.builder``; ``read_tool_yaml`` / ``delete_tool_yaml`` live
    here in ``agents.tools.tool_builder``.
    """
    monkeypatch.setattr(builder_mod, "USER_TOOLS_DIR", tmp_path)
    monkeypatch.setattr(tool_builder_mod, "USER_TOOLS_DIR", tmp_path)
    return ToolBuilderTools()


def test_registers_authoring_subset(tool_builder: ToolBuilderTools) -> None:
    """Only the four SQL-tool authoring methods are exposed — no agent-
    registration machinery."""
    assert set(tool_builder.functions) == {
        "get_tool_yaml_schema",
        "read_tool_yaml",
        "create_tool_yaml",
        "delete_tool_yaml",
    }
    for absent in ("register_agent", "update_agent", "list_available_databases"):
        assert absent not in tool_builder.functions


def test_create_read_roundtrip(tool_builder: ToolBuilderTools) -> None:
    created = json.loads(tool_builder.create_tool_yaml("demo", _VALID_TOOL_YAML))
    assert created["ok"] is True
    assert created["tools"] == ["my_tool"]

    read = json.loads(tool_builder.read_tool_yaml("demo"))
    assert read["ok"] is True
    assert read["tools"] == ["my_tool"]
    assert "my_tool" in read["yaml"]


def test_read_missing_is_ok(tool_builder: ToolBuilderTools) -> None:
    read = json.loads(tool_builder.read_tool_yaml("nope"))
    assert read["ok"] is True
    assert read["tools"] == []


def test_delete_one_tool_keeps_the_rest(tool_builder: ToolBuilderTools) -> None:
    tool_builder.create_tool_yaml("demo", _TWO_TOOL_YAML)

    deleted = json.loads(tool_builder.delete_tool_yaml("demo", "tool_a"))
    assert deleted["ok"] is True
    assert deleted["deleted"] == "tool_a"
    assert deleted["remaining"] == ["tool_b"]

    read = json.loads(tool_builder.read_tool_yaml("demo"))
    assert read["tools"] == ["tool_b"]


def test_delete_last_tool_removes_file(tool_builder: ToolBuilderTools) -> None:
    tool_builder.create_tool_yaml("demo", _VALID_TOOL_YAML)

    deleted = json.loads(tool_builder.delete_tool_yaml("demo", "my_tool"))
    assert deleted["ok"] is True
    assert deleted["remaining"] == []

    read = json.loads(tool_builder.read_tool_yaml("demo"))
    assert read["tools"] == []  # file gone


def test_delete_whole_file(tool_builder: ToolBuilderTools) -> None:
    tool_builder.create_tool_yaml("demo", _TWO_TOOL_YAML)

    deleted = json.loads(tool_builder.delete_tool_yaml("demo"))
    assert deleted["ok"] is True
    assert deleted["deleted"] == "file"

    read = json.loads(tool_builder.read_tool_yaml("demo"))
    assert read["tools"] == []


def test_delete_unknown_tool_errors(tool_builder: ToolBuilderTools) -> None:
    tool_builder.create_tool_yaml("demo", _VALID_TOOL_YAML)
    deleted = json.loads(tool_builder.delete_tool_yaml("demo", "ghost"))
    assert deleted["ok"] is False
    assert "ghost" in deleted["error"]


def test_delete_missing_file_errors(tool_builder: ToolBuilderTools) -> None:
    deleted = json.loads(tool_builder.delete_tool_yaml("never-created"))
    assert deleted["ok"] is False
