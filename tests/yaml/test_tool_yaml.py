"""Generic validation tests applied to ALL tools/*.yaml files.

These tests ensure structural consistency across every YAML tool definition
in the project. Run with: uv run pytest tests/test_tool_yaml.py -v
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]
from jsonschema import Draft7Validator  # type: ignore[import-untyped]

from tests.yaml.conftest import (
    SCHEMA_PATH,
    TOOLS_DIR,
    get_all_tools_from_yaml,
    get_all_toolsets_from_yaml,
    load_yaml,
)

# Collect all YAML files at module level for parametrize
_YAML_FILES = sorted(TOOLS_DIR.glob("*.yaml"))
_YAML_IDS = [f.stem for f in _YAML_FILES]

# SQL write keywords that should not appear in read-only tool statements
_WRITE_KEYWORDS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "MERGE",
    "REPLACE",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _collect_all_tool_names() -> set[str]:
    """Gather every tool name defined across all YAML files."""
    names: set[str] = set()
    for path in _YAML_FILES:
        try:
            data = load_yaml(path)
        except Exception:
            continue
        names.update(get_all_tools_from_yaml(data).keys())
    return names


_ALL_TOOL_NAMES = _collect_all_tool_names()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("yaml_file", _YAML_FILES, ids=_YAML_IDS)
class TestYamlStructure:
    """Structural tests applied to every YAML file."""

    def test_parses_without_errors(self, yaml_file: Path) -> None:
        """YAML file must parse without errors."""
        data = yaml.safe_load(yaml_file.read_text())
        assert isinstance(data, dict), (
            f"Root must be a mapping, got {type(data).__name__}"
        )

    def test_has_tools_section(self, yaml_file: Path) -> None:
        """Every YAML file must define at least one tool."""
        data = load_yaml(yaml_file)
        tools = get_all_tools_from_yaml(data)
        assert isinstance(tools, dict) and len(tools) > 0, (
            "Must have a non-empty 'tools' section"
        )

    def test_has_toolsets_section(self, yaml_file: Path) -> None:
        """Every YAML file must define at least one toolset."""
        data = load_yaml(yaml_file)
        toolsets = get_all_toolsets_from_yaml(data)
        assert isinstance(toolsets, dict) and len(toolsets) > 0, (
            "Must have a non-empty 'toolsets' section"
        )

    def test_toolset_references_valid(self, yaml_file: Path) -> None:
        """Every tool referenced in a toolset must exist as a defined tool (across all files)."""
        data = load_yaml(yaml_file)
        toolsets = get_all_toolsets_from_yaml(data)
        for ts_name, ts_def in toolsets.items():
            tool_refs = ts_def.get("tools", [])
            for tool_name in tool_refs:
                assert tool_name in _ALL_TOOL_NAMES, (
                    f"Toolset '{ts_name}' references unknown tool '{tool_name}'"
                )

    def test_json_schema_validation(self, yaml_file: Path) -> None:
        """YAML file must validate against the JSON schema."""
        data = load_yaml(yaml_file)
        schema = _load_schema()
        if schema is None:
            pytest.skip("Schema file not found")
        validator = Draft7Validator(schema)
        errors = list(validator.iter_errors(data))
        assert not errors, "\n".join(
            f"  {'.'.join(str(p) for p in e.absolute_path) or '(root)'}: {e.message}"
            for e in errors
        )

    def test_tool_descriptions_meaningful(self, yaml_file: Path) -> None:
        """Every tool must have a description of at least 10 characters."""
        data = load_yaml(yaml_file)
        for tool_name, tool_def in get_all_tools_from_yaml(data).items():
            desc = tool_def.get("description", "")
            assert len(desc) >= 10, (
                f"Tool '{tool_name}' description too short: '{desc}'"
            )

    def test_readonly_tools_no_write_keywords(self, yaml_file: Path) -> None:
        """A tool without confirm: true is a read: no SQL write keyword in its
        statement."""
        data = load_yaml(yaml_file)
        for tool_name, tool_def in get_all_tools_from_yaml(data).items():
            if tool_def.get("confirm") is True:
                continue
            statement = tool_def.get("statement", "").upper()
            for kw in _WRITE_KEYWORDS:
                # Check for keyword as a standalone word (not part of column names)
                assert kw not in statement.split(), (
                    f"Read-only tool '{tool_name}' contains write keyword '{kw}' in statement"
                )

    def test_readonly_hints_consistent(self, yaml_file: Path) -> None:
        """annotations.readOnlyHint, when set, says the tool is not confirm: true."""
        data = load_yaml(yaml_file)
        for tool_name, tool_def in get_all_tools_from_yaml(data).items():
            confirm = tool_def.get("confirm") is True
            annotation_ro = tool_def.get("annotations", {}).get("readOnlyHint")
            if annotation_ro is not None:
                assert annotation_ro is not confirm, (
                    f"Tool '{tool_name}': confirm={confirm} but "
                    f"annotations.readOnlyHint={annotation_ro}"
                )


# ---------------------------------------------------------------------------
# Schema loader
# ---------------------------------------------------------------------------

_CACHED_SCHEMA: dict[str, Any] | None = None


def _load_schema() -> dict[str, Any] | None:
    global _CACHED_SCHEMA
    if _CACHED_SCHEMA is None and SCHEMA_PATH.is_file():
        _CACHED_SCHEMA = __import__("json").loads(SCHEMA_PATH.read_text())
    return _CACHED_SCHEMA


# ---------------------------------------------------------------------------
# Parameter constraints the in-process backend enforces
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("yaml_file", _YAML_FILES, ids=_YAML_IDS)
def test_parameter_patterns_compile(yaml_file: Path) -> None:
    """Every ``pattern:`` is a valid Python regex (checked with ``re.search``)."""
    import re

    data = load_yaml(yaml_file)
    for tool_name, tool in get_all_tools_from_yaml(data).items():
        for param in tool.get("parameters") or []:
            pattern = param.get("pattern")
            if pattern is None:
                continue
            try:
                re.compile(pattern)
            except re.error as exc:
                pytest.fail(
                    f"{tool_name}.{param.get('name')}: bad pattern {pattern!r}: {exc}"
                )


# ---------------------------------------------------------------------------
# Connection details live on the instance, never in tool YAML
# ---------------------------------------------------------------------------


def _schema_errors(document: dict[str, Any]) -> list[str]:
    schema = _load_schema()
    assert schema is not None
    return [e.message for e in Draft7Validator(schema).iter_errors(document)]


def test_schema_takes_confirm_and_refuses_profile_security_and_sources() -> None:
    tool = {"description": "One row", "statement": "VALUES 1"}
    assert _schema_errors({"tools": {"t": {**tool, "confirm": True}}}) == []
    assert _schema_errors({"tools": {"t": tool}}) == []
    assert _schema_errors({"tools": {"t": {**tool, "profile": "inspect"}}})
    assert _schema_errors({"tools": {"t": {**tool, "security": {"readOnly": True}}}})
    assert _schema_errors({"tools": {"t": {**tool, "source": "ibmi-system"}}})
    sources = {"s": {"host": "h", "user": "u", "password": "p"}}
    assert _schema_errors({"sources": sources, "tools": {"t": tool}})


@pytest.mark.parametrize("yaml_file", _YAML_FILES, ids=_YAML_IDS)
def test_no_connection_details(yaml_file: Path) -> None:
    """Bundled tools name no source, host, or credential placeholder."""
    text = yaml_file.read_text()
    assert "${DB2i_" not in text
    data = load_yaml(yaml_file)
    assert "sources" not in data
    assert not [n for n, t in get_all_tools_from_yaml(data).items() if "source" in t]
