"""
IBM i Agent Tool Definitions — loaded from generated tools/toolsets.json

Single source of truth: YAML files in tools/ define tools and toolsets.
Run `python parse_mcp_tools.py` to regenerate tools/toolsets.json after
editing any YAML file.

Usage:
    from agents.utils.tools import get_toolsets

    # Single toolset
    MCPTools(include_tools=get_toolsets("performance"))

    # Combine multiple toolsets (deduplicated, order-preserving)
    MCPTools(include_tools=get_toolsets("security_vulnerability_assessment", "security_audit"))
"""

import json
from pathlib import Path
from typing import Any, TypedDict

from parse_mcp_tools import ToolsetEntry


class ToolInventoryEntry(TypedDict):
    """A tool entry enriched with description metadata."""

    name: str
    description: str


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_TOOLSETS_FILE = _PROJECT_ROOT / "tools" / "toolsets.json"

try:
    _TOOLSETS: dict[str, ToolsetEntry] = json.loads(_TOOLSETS_FILE.read_text())
except FileNotFoundError as exc:
    raise RuntimeError(
        f"Toolsets manifest not found at {_TOOLSETS_FILE}. "
        "Run `uv run python parse_mcp_tools.py` to generate it from the "
        "YAML files in tools/."
    ) from exc


def get_toolsets(*names: str) -> list[str]:
    """Combine multiple toolsets into a single deduplicated tool list.

    Raises ``KeyError`` if a toolset is not found.
    """
    seen = set()
    result = []
    for name in names:
        for tool in _TOOLSETS[name]["tools"]:
            if tool not in seen:
                seen.add(tool)
                result.append(tool)
    return result


def get_toolsets_inventory(*names: str) -> list[ToolInventoryEntry]:
    """Combine multiple toolsets into a single deduplicated inventory.

    Each entry is ``{name, description}``; descriptions come from
    ``tool_metadata`` in ``toolsets.json`` (empty string when absent).
    Deduplication is by tool name (first occurrence wins), preserving
    input order across toolsets. Mirrors ``get_toolsets`` semantics.
    Raises ``KeyError`` if a toolset is not found.
    """
    seen: set[str] = set()
    result: list[ToolInventoryEntry] = []
    for name in names:
        toolset = _TOOLSETS[name]
        metadata = toolset.get("tool_metadata", {})
        for tool in toolset["tools"]:
            if tool not in seen:
                seen.add(tool)
                result.append(
                    ToolInventoryEntry(
                        name=tool,
                        description=metadata.get(tool, {}).get("description", ""),
                    )
                )
    return result


def list_toolsets() -> list[str]:
    """Return all available toolset names."""
    return list(_TOOLSETS.keys())


def get_toolset_raw(name: str) -> dict[str, Any]:
    """Return the raw toolsets.json entry for a toolset.

    Contains ``tools``, ``source``, ``title``, ``description`` and
    ``tool_metadata`` exactly as stored. Raises ``KeyError`` if not found.
    """
    return {key: value for key, value in _TOOLSETS[name].items()}


def get_toolsets_metadata(*names: str) -> list[dict[str, Any]]:
    """Combine multiple toolsets into a deduplicated metadata list.

    Each entry is ``{name, title, description, tool_count}``.
    First-occurrence wins; input order preserved. Mirrors
    ``get_toolsets`` semantics. Raises ``KeyError`` if a toolset is
    not found.
    """
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        entry = _TOOLSETS[name]
        result.append(
            {
                "name": name,
                "title": entry.get("title", ""),
                "description": entry.get("description", ""),
                "tool_count": len(entry.get("tools", [])),
            }
        )
    return result
