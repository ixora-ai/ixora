"""Shared test fixtures for MCP tool YAML validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
SCHEMA_PATH = TOOLS_DIR / "sql-tools-config.schema.json"


@pytest.fixture
def tools_dir() -> Path:
    return TOOLS_DIR


@pytest.fixture
def json_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text())


@pytest.fixture
def all_yaml_files() -> list[Path]:
    return sorted(TOOLS_DIR.glob("*.yaml"))


# ---------------------------------------------------------------------------
# Helpers (importable by test modules)
# ---------------------------------------------------------------------------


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
