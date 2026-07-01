"""Curated-toolset lookup for the IBM i agent workbench.

Lightweight analogue of Ixora's ``agents/utils/tools.py``. The vendored
:mod:`agents.tools.ibmi_cli` toolkit imports ``get_toolsets`` /
``get_toolsets_inventory`` / ``list_toolsets`` from here to resolve the
*named curated toolsets* a static agent may scope itself to.

The workbench ships an empty ``tools/toolsets.json`` by default — agents
built by the create-agent skill get their tools from per-agent
``tools/<slug>.yaml`` files (run via ``run_tool``), not from curated
toolsets. If you do want curated toolsets, populate ``tools/toolsets.json``
with ``{"<name>": {"tools": [...], "source": "..."}}`` entries.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NotRequired, TypedDict


class ToolInventoryEntry(TypedDict):
    """A tool entry enriched with description metadata."""

    name: str
    description: str


class _ToolsetEntry(TypedDict):
    """Shape of a single toolset entry in ``tools/toolsets.json``."""

    tools: list[str]
    source: NotRequired[str]
    title: NotRequired[str]
    description: NotRequired[str]
    tool_metadata: NotRequired[dict[str, dict[str, Any]]]


_TOOLSETS_FILE = Path(__file__).resolve().parents[2] / "tools" / "toolsets.json"

try:
    _TOOLSETS: dict[str, _ToolsetEntry] = json.loads(_TOOLSETS_FILE.read_text())
except (FileNotFoundError, json.JSONDecodeError):
    # No curated toolsets configured yet — agents use per-agent YAML tools.
    _TOOLSETS = {}


def get_toolset(name: str) -> list[str]:
    """Get tool names for a toolset. Raises KeyError if not found."""
    return list(_TOOLSETS[name]["tools"])


def get_toolset_inventory(name: str) -> list[ToolInventoryEntry]:
    """Get tool entries (name + description) for a toolset.

    Reads descriptions from ``tool_metadata`` in ``toolsets.json``; falls
    back to an empty string when a tool has no recorded description.
    Raises ``KeyError`` if the toolset is not found.
    """
    toolset = _TOOLSETS[name]
    metadata = toolset.get("tool_metadata", {})
    return [
        ToolInventoryEntry(
            name=tool,
            description=metadata.get(tool, {}).get("description", ""),
        )
        for tool in toolset["tools"]
    ]


def get_toolsets(*names: str) -> list[str]:
    """Combine multiple toolsets into a single deduplicated tool list."""
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        for tool in get_toolset(name):
            if tool not in seen:
                seen.add(tool)
                result.append(tool)
    return result


def get_toolsets_inventory(*names: str) -> list[ToolInventoryEntry]:
    """Combine multiple toolsets into a single deduplicated inventory."""
    seen: set[str] = set()
    result: list[ToolInventoryEntry] = []
    for name in names:
        for entry in get_toolset_inventory(name):
            if entry["name"] not in seen:
                seen.add(entry["name"])
                result.append(entry)
    return result


def list_toolsets() -> list[str]:
    """Return all available curated toolset names."""
    return list(_TOOLSETS.keys())
