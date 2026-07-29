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
from pathlib import Path
from typing import Any

from agno.registry import Registry
from agno.tools.function import Function
from agno.tools.toolkit import Toolkit

from config import settings
from registry.databases import (
    create_db_entries,
    create_knowledge_entries,
    create_vector_db_entries,
)
from registry.models import create_model_entries
from registry.toolsets import create_toolset_toolkit

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
_TOOLSETS_FILE = _PROJECT_ROOT / "tools" / "toolsets.json"


@dataclass
class IxoraRegistry(Registry):
    """Registry subclass that rehydrates MCP tools with real connections.

    For tools whose names match known MCP toolset entries, rehydration
    returns an :class:`~agno.tools.mcp.MCPTools` instance (via
    :func:`~agents.utils.toolsets.ixora_tools`) instead of a bare
    :class:`~agno.tools.function.Function` with no entrypoint.
    """

    _mcp_tool_names: set[str] = field(default_factory=set, repr=False)
    _function_lookup: dict[str, Function] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._mcp_tool_names = set()
        self._function_lookup = {}
        for tool in self.tools:
            if isinstance(tool, Toolkit):
                for func in tool.functions.values():
                    # Only metadata-only functions (no entrypoint) are MCP tools.
                    # Toolkits with real entrypoints (e.g. IBMiToolkit) use
                    # standard rehydration via the function_lookup below.
                    if func.entrypoint is None:
                        self._mcp_tool_names.add(func.name)
                    else:
                        # Cache the live Function object (carries
                        # requires_confirmation, pre_hook, description,
                        # parameter schema, and the bound entrypoint)
                        # so rehydrate_function can return it verbatim
                        # instead of losing flags on Function.from_dict.
                        self._function_lookup[func.name] = func

    def rehydrate_function(self, func_dict: dict[str, Any]) -> Function | Any:
        """Reconstruct a tool from its serialized dict.

        - **MCP tools**: return a live :class:`MCPTools` connection.
        - **Toolkit-backed tools** (e.g. ``IBMiToolkit`` methods):
          return the Toolkit's live :class:`Function` object
          verbatim. This preserves ``requires_confirmation``,
          ``pre_hook``, the full parameter schema, and the
          description — all flags the Toolkit wires up at
          construction time. Rebuilding via ``Function.from_dict``
          would silently drop these.
        - **Unknown non-MCP tools**: delegate to the base
          ``Registry.rehydrate_function`` (resolves the entrypoint
          from registered sources and propagates
          ``skip_entrypoint_processing``), after defaulting the
          ``parameters`` schema — 2.8.5's ``Function.from_dict``
          raises when it is absent.

        Per-component scope for builder-registered agents is
        **not** applied here — it's resolved at tool-call time from
        ``run_context.dependencies`` inside the tool method bodies.
        See :meth:`agents.tools.ibmi.IBMiToolkit._resolve_scope`.
        """
        name = func_dict.get("name", "")

        if name in self._mcp_tool_names:
            from agents.utils.toolsets import ixora_tools

            return ixora_tools(include_tools=[name])

        live_fn = self._function_lookup.get(name)
        if live_fn is not None:
            return live_fn

        func_dict.setdefault("parameters", {"type": "object", "properties": {}})
        return super().rehydrate_function(func_dict)


def create_registry() -> IxoraRegistry:
    """Build an :class:`IxoraRegistry` with tools, models, and databases."""
    toolsets: dict = json.loads(_TOOLSETS_FILE.read_text())
    toolkits: list[Toolkit] = [
        create_toolset_toolkit(name, data) for name, data in toolsets.items()
    ]

    # Register the CLI-backed toolkit when the agent builder is enabled (local
    # only). Builder-created agents are single-system-scoped and dynamic, so they
    # run their custom YAML tools through the bundled ``ibmi`` CLI rather than a
    # persistent MCP connection. The shared instance carries no scope —
    # per-component scope is applied at runtime via
    # :meth:`IxoraRegistry.rehydrate_function`.
    if settings.features.enable_builder:
        from agents.tools.ibmi import IBMiToolkit

        toolkits.append(IBMiToolkit(backend="cli"))

    if settings.tools.slack_token:
        from agents.utils.toolsets import slack_tools

        slack = slack_tools()
        if slack is not None:
            toolkits.append(slack)

    models = create_model_entries()
    dbs = create_db_entries()
    vector_dbs = create_vector_db_entries()
    knowledge = create_knowledge_entries()

    logger.info(
        "Registry created: %d toolkits (%d tools), %d models, %d dbs, "
        "%d vector_dbs, %d knowledge",
        len(toolkits),
        sum(len(tk.functions) for tk in toolkits),
        len(models),
        len(dbs),
        len(vector_dbs),
        len(knowledge),
    )
    return IxoraRegistry(
        name="ixora",
        description="IBM i multi-agent platform",
        tools=toolkits,
        models=models,
        dbs=dbs,
        vector_dbs=vector_dbs,
        knowledge=knowledge,
    )
