"""Shared fixtures for MCP tool YAML validation tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
SCHEMA_PATH = TOOLS_DIR / "sql-tools-config.schema.json"


def load_yaml(path: Path) -> dict[str, Any]:
    """Parse a YAML file and return the root dict."""
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict), f"{path.name}: root must be a mapping"
    return data


def get_all_tools_from_yaml(data: dict[str, Any]) -> dict[str, Any]:
    """Extract the 'tools' section from parsed YAML."""
    return data.get("tools", {})


def get_all_toolsets_from_yaml(data: dict[str, Any]) -> dict[str, Any]:
    """Extract the 'toolsets' section from parsed YAML."""
    return data.get("toolsets", {})
