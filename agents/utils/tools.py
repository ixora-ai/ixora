"""
IBM i Agent Tool Definitions — loaded from generated tools/toolsets.json

Single source of truth: YAML files in tools/ define tools and toolsets.
Run `python parse_mcp_tools.py` to regenerate tools/toolsets.json after
editing any YAML file.

Usage:
    from agents.utils.tools import get_toolset, get_toolsets

    # Single toolset
    MCPTools(include_tools=get_toolset("performance"))

    # Combine multiple toolsets (deduplicated, order-preserving)
    MCPTools(include_tools=get_toolsets("security_vulnerability_assessment", "security_audit"))

The module-level functions are a thin facade over the process-wide
:data:`CATALOG` singleton. Use :class:`ToolsetCatalog` directly (e.g.
``ToolsetCatalog.from_dict(...)``) when you need an isolated catalog, such
as in tests.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NotRequired, TypedDict


class ToolInventoryEntry(TypedDict):
    """A tool entry enriched with description metadata."""

    name: str
    description: str


class _ToolsetEntry(TypedDict):
    """Shape of a single toolset entry in ``tools/toolsets.json``.

    Mirrors the structure produced by ``parse_mcp_tools.py``: every entry
    has ``tools`` and ``source``; metadata fields are optional.
    """

    tools: list[str]
    source: str
    title: NotRequired[str]
    description: NotRequired[str]
    tool_metadata: NotRequired[dict[str, dict[str, Any]]]


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_TOOLSETS_FILE = _PROJECT_ROOT / "tools" / "toolsets.json"


@dataclass(frozen=True)
class ToolsetCatalog:
    """Read-only, in-memory view over the compiled ``tools/toolsets.json``.

    The JSON is produced by ``parse_mcp_tools.py`` from the YAML in ``tools/``.
    Construct via :meth:`from_file` (default manifest path) or
    :meth:`from_dict` (tests / alternate manifests).

    All lookups raise ``KeyError`` for an unknown toolset name; the combine
    helpers deduplicate first-occurrence-wins while preserving input order.
    """

    toolsets: dict[str, _ToolsetEntry]

    @classmethod
    def from_file(cls, path: Path = _TOOLSETS_FILE) -> "ToolsetCatalog":
        """Load a catalog from a ``toolsets.json`` file.

        Raises ``RuntimeError`` if the manifest is missing.
        """
        try:
            data: dict[str, _ToolsetEntry] = json.loads(path.read_text())
        except FileNotFoundError as exc:
            raise RuntimeError(
                f"Toolsets manifest not found at {path}. "
                "Run `uv run python parse_mcp_tools.py` to generate it from the "
                "YAML files in tools/."
            ) from exc
        return cls(toolsets=data)

    @classmethod
    def from_dict(cls, data: dict[str, _ToolsetEntry]) -> "ToolsetCatalog":
        """Build a catalog from an already-loaded mapping (e.g. in tests)."""
        return cls(toolsets=data)

    # --- single toolset ---

    def names(self) -> list[str]:
        """Return all available toolset names."""
        return list(self.toolsets.keys())

    def tools(self, name: str) -> list[str]:
        """Get tool names for a toolset. Raises ``KeyError`` if not found."""
        return list(self.toolsets[name]["tools"])

    def inventory(self, name: str) -> list[ToolInventoryEntry]:
        """Get tool entries (name + description) for a toolset.

        Reads descriptions from ``tool_metadata`` in ``toolsets.json``. Falls
        back to an empty string when a tool has no recorded description.
        Raises ``KeyError`` if the toolset is not found.
        """
        entry = self.toolsets[name]
        metadata = entry.get("tool_metadata", {})
        return [
            ToolInventoryEntry(
                name=tool,
                description=metadata.get(tool, {}).get("description", ""),
            )
            for tool in entry["tools"]
        ]

    def metadata(self, name: str) -> dict[str, Any]:
        """Return ``{name, title, description, tool_count}`` for a toolset.

        Raises ``KeyError`` if the toolset is not found.
        """
        entry = self.toolsets[name]
        return {
            "name": name,
            "title": entry.get("title", ""),
            "description": entry.get("description", ""),
            "tool_count": len(entry.get("tools", [])),
        }

    def raw(self, name: str) -> dict[str, Any]:
        """Return the raw toolsets.json entry for a toolset.

        Contains ``tools``, ``source``, ``title``, ``description`` and
        ``tool_metadata`` exactly as stored. Raises ``KeyError`` if not found.
        """
        return dict(self.toolsets[name])

    # --- combine multiple toolsets (first-occurrence wins, order-preserving) ---

    def combine(self, *names: str) -> list[str]:
        """Combine multiple toolsets into a single deduplicated tool list."""
        seen: set[str] = set()
        result: list[str] = []
        for name in names:
            for tool in self.tools(name):
                if tool not in seen:
                    seen.add(tool)
                    result.append(tool)
        return result

    def combine_inventory(self, *names: str) -> list[ToolInventoryEntry]:
        """Combine multiple toolsets into a single deduplicated inventory.

        Deduplication is by tool name (first occurrence wins), preserving
        input order across toolsets. Mirrors :meth:`combine` semantics.
        """
        seen: set[str] = set()
        result: list[ToolInventoryEntry] = []
        for name in names:
            for entry in self.inventory(name):
                if entry["name"] not in seen:
                    seen.add(entry["name"])
                    result.append(entry)
        return result

    def combine_metadata(self, *names: str) -> list[dict[str, Any]]:
        """Combine multiple toolsets into a deduplicated metadata list.

        Deduplication is by toolset name (first occurrence wins), preserving
        input order. Mirrors :meth:`combine` semantics.
        """
        seen: set[str] = set()
        result: list[dict[str, Any]] = []
        for name in names:
            if name in seen:
                continue
            seen.add(name)
            result.append(self.metadata(name))
        return result


# Process-wide catalog, loaded once at import — mirrors the previous
# module-level ``_TOOLSETS`` read (including the import-time error if missing).
CATALOG = ToolsetCatalog.from_file()


# --- Backward-compatible facade: existing call sites import these unchanged. ---


def get_toolset(name: str) -> list[str]:
    """Get tool names for a toolset. Raises KeyError if not found."""
    return CATALOG.tools(name)


def get_toolset_inventory(name: str) -> list[ToolInventoryEntry]:
    """Get tool entries (name + description) for a toolset."""
    return CATALOG.inventory(name)


def get_toolsets(*names: str) -> list[str]:
    """Combine multiple toolsets into a single deduplicated tool list."""
    return CATALOG.combine(*names)


def get_toolsets_inventory(*names: str) -> list[ToolInventoryEntry]:
    """Combine multiple toolsets into a single deduplicated inventory."""
    return CATALOG.combine_inventory(*names)


def list_toolsets() -> list[str]:
    """Return all available toolset names."""
    return CATALOG.names()


def get_toolset_metadata(name: str) -> dict[str, Any]:
    """Return ``{name, title, description, tool_count}`` for a toolset."""
    return CATALOG.metadata(name)


def get_toolset_raw(name: str) -> dict[str, Any]:
    """Return the raw toolsets.json entry for a toolset."""
    return CATALOG.raw(name)


def get_toolsets_metadata(*names: str) -> list[dict[str, Any]]:
    """Combine multiple toolsets into a deduplicated metadata list."""
    return CATALOG.combine_metadata(*names)
