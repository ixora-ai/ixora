"""Agno Registry populated with MCP toolset metadata, models, and databases.

Reads ``tools/toolsets.json`` and project configuration to build an
:class:`IxoraRegistry` so that AgentOS Studio's ``/registry`` endpoint
exposes all available IBM i MCP tools, configured models, and database
connections for discovery.

When agents are loaded from DB, the registry's :meth:`rehydrate_function`
returns real :class:`~agno.tools.mcp.MCPTools` instances for MCP tools
so that the agent connects to the live MCP server instead of getting a
no-op stub.

Usage::

    from registry import create_registry

    registry = create_registry()
    agent_os = AgentOS(..., registry=registry)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from os import getenv
from pathlib import Path
from typing import Any

from agno.registry import Registry
from agno.tools.function import Function
from agno.tools.toolkit import Toolkit

from registry.databases import create_db_entries, create_vector_db_entries
from registry.models import create_model_entries
from registry.toolsets import create_toolset_toolkit

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_TOOLSETS_FILE = _PROJECT_ROOT / "tools" / "toolsets.json"

# Scoped IBMiCLITools tool names — gated by the builder's per-component
# `_ibmi_toolsets` / `_ibmi_extra_tools` stash. Only these three are
# rehydrated as per-component instances; the other IBMiCLITools methods
# (run_sql, list_schemas, ...) keep using the shared singleton because
# they do not dispatch through the toolset scope gate.
_IBMI_CLI_SCOPED_TOOLS: frozenset[str] = frozenset(
    {"list_tools", "run_tool", "describe_tool"}
)


@dataclass
class IxoraRegistry(Registry):
    """Registry subclass that rehydrates MCP tools with real connections.

    For tools whose names match known MCP toolset entries, rehydration
    returns an :class:`~agno.tools.mcp.MCPTools` instance (via
    :func:`~agents.utils.toolsets.mcp_tools`) instead of a bare
    :class:`~agno.tools.function.Function` with no entrypoint.
    """

    _mcp_tool_names: set[str] = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        self._mcp_tool_names = set()
        for tool in self.tools:
            if isinstance(tool, Toolkit):
                for func in tool.functions.values():
                    # Only metadata-only functions (no entrypoint) are MCP tools.
                    # Toolkits with real entrypoints (e.g. IBMiCLITools) use
                    # standard rehydration via _entrypoint_lookup.
                    if func.entrypoint is None:
                        self._mcp_tool_names.add(func.name)

    def rehydrate_function(self, func_dict: dict[str, Any]) -> Function | Any:
        """Reconstruct a tool from its serialized dict.

        MCP tools get a live :class:`MCPTools` connection; scoped
        IBMiCLITools (``list_tools``/``run_tool``/``describe_tool``)
        get a fresh per-component :class:`IBMiCLITools` seeded with
        the builder's ``_ibmi_toolsets`` / ``_ibmi_extra_tools`` stash
        so the toolset gate enforces per-agent scope. Other tools fall
        back to the standard entrypoint lookup.
        """
        name = func_dict.get("name", "")

        if name in self._mcp_tool_names:
            from agents.utils.toolsets import mcp_tools

            return mcp_tools(include_tools=[name])

        # Scoped IBMiCLITools — pop the custom stash keys before any
        # Function.from_dict path runs, since Function's pydantic model
        # won't preserve them round-trip.
        ibmi_toolsets = func_dict.pop("_ibmi_toolsets", None)
        ibmi_extra = func_dict.pop("_ibmi_extra_tools", None)
        ibmi_extra_inventory = func_dict.pop("_ibmi_extra_inventory", None)
        if name in _IBMI_CLI_SCOPED_TOOLS and (
            ibmi_toolsets or ibmi_extra or ibmi_extra_inventory
        ):
            from agents.tools.ibmi_cli import IBMiCLITools

            try:
                instance = IBMiCLITools(
                    toolsets=list(ibmi_toolsets) if ibmi_toolsets else None,
                    extra_tools=list(ibmi_extra) if ibmi_extra else None,
                    extra_tools_inventory=(
                        list(ibmi_extra_inventory)
                        if ibmi_extra_inventory
                        else None
                    ),
                )
            except ValueError as exc:
                logger.warning(
                    "IBMiCLITools rehydration failed for %r: %s — "
                    "falling back to shared singleton",
                    name,
                    exc,
                )
            else:
                scoped_fn = instance.functions.get(name)
                if scoped_fn is not None:
                    # instance.functions[name] carries the pre_hook
                    # (run_tool's list→describe→run gate) and binds
                    # entrypoint to this per-component instance —
                    # never the shared singleton.
                    return scoped_fn

        # Non-MCP tool — standard rehydration
        func_dict.setdefault("parameters", {"type": "object", "properties": {}})
        func = Function.from_dict(func_dict)
        func.entrypoint = self._entrypoint_lookup.get(func.name)
        return func


def create_registry() -> IxoraRegistry:
    """Build an :class:`IxoraRegistry` with tools, models, and databases."""
    toolsets: dict = json.loads(_TOOLSETS_FILE.read_text())
    toolkits: list[Toolkit] = [
        create_toolset_toolkit(name, data) for name, data in toolsets.items()
    ]

    # Register CLI toolkit when the agent builder is enabled (local only).
    # The shared instance carries no scope — per-component scope is
    # applied at runtime via :meth:`IxoraRegistry.rehydrate_function`.
    if getenv("IXORA_ENABLE_BUILDER"):
        from agents.tools.ibmi_cli import IBMiCLITools

        toolkits.append(IBMiCLITools())

    models = create_model_entries()
    dbs = create_db_entries()
    vector_dbs = create_vector_db_entries()

    logger.info(
        "Registry created: %d toolkits (%d tools), %d models, %d dbs, %d vector_dbs",
        len(toolkits),
        sum(len(tk.functions) for tk in toolkits),
        len(models),
        len(dbs),
        len(vector_dbs),
    )
    return IxoraRegistry(
        name="ixora",
        description="IBM i multi-agent platform",
        tools=toolkits,
        models=models,
        dbs=dbs,
        vector_dbs=vector_dbs,
    )
