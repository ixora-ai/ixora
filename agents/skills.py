"""MCP resource provider that exposes agent capabilities as discoverable skills.

Implements a FastMCP 3.0 Provider that dynamically generates MCP resources
from Agno Agent metadata. MCP clients can list and read these resources to
discover what each agent does, its domain expertise, and available tools —
without executing anything.

Resources:
    agent://catalog           — JSON index of all agents, teams, and workflows
    agent://{id}/skill        — Markdown skill document per agent
    agent://{id}/tools        — JSON tool manifest per agent
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from fastmcp.resources.resource import Resource
from fastmcp.server.providers.base import Provider

if TYPE_CHECKING:
    from agno.agent import Agent
    from agno.team import Team
    from agno.workflow import Workflow


class AgentSkillsProvider(Provider):
    """Expose Ixora agents as MCP resources for skill discovery."""

    def __init__(
        self,
        agents: list[Agent],
        teams: list[Team] | None = None,
        workflows: list[Workflow] | None = None,
    ):
        super().__init__()
        self._agents = agents
        self._teams = teams or []
        self._workflows = workflows or []
        self._resource_map: dict[str, Resource] = {}
        self._build_resources()

    # --- Provider interface ---

    async def _list_resources(self) -> Sequence[Resource]:
        return list(self._resource_map.values())

    async def _get_resource(self, uri: str, version: Any = None) -> Resource | None:
        return self._resource_map.get(str(uri))

    # --- Resource builders ---

    def _build_resources(self) -> None:
        catalog_json = self._build_catalog()
        self._resource_map["agent://catalog"] = Resource.from_function(
            fn=lambda: catalog_json,
            uri="agent://catalog",
            name="Agent Catalog",
            description="Index of all available agents with IDs, names, and descriptions",
            mime_type="application/json",
        )
        for agent in self._agents:
            aid = agent.id or agent.name
            skill_doc = self._build_skill_doc(agent)
            tool_manifest = self._build_tool_manifest(agent)
            self._resource_map[f"agent://{aid}/skill"] = Resource.from_function(
                fn=lambda doc=skill_doc: doc,
                uri=f"agent://{aid}/skill",
                name=f"{agent.name} Skill",
                description=f"Skill document for {agent.name}",
                mime_type="text/markdown",
            )
            self._resource_map[f"agent://{aid}/tools"] = Resource.from_function(
                fn=lambda manifest=tool_manifest: manifest,
                uri=f"agent://{aid}/tools",
                name=f"{agent.name} Tools",
                description=f"Available MCP tools for {agent.name}",
                mime_type="application/json",
            )

    def _build_catalog(self) -> str:
        entries = []
        for a in self._agents:
            entries.append(
                {
                    "id": a.id,
                    "name": a.name,
                    "description": (a.description or "")[:200],
                }
            )
        return json.dumps(
            {
                "agents": entries,
                "teams": [{"id": t.id, "name": t.name} for t in self._teams],
                "workflows": [{"id": w.id, "name": w.name} for w in self._workflows],
            },
            indent=2,
        )

    def _build_skill_doc(self, agent: Agent) -> str:
        raw = agent.instructions
        if isinstance(raw, list):
            raw = "\n\n".join(raw)
        elif callable(raw):
            raw = ""
        instructions = _sanitize_instructions(raw or "")
        tool_names = _extract_tool_names(agent)
        tools_section = "\n".join(f"- `{t}`" for t in tool_names) if tool_names else "No tools configured."
        return f"""# {agent.name}

{agent.description or ""}

## Domain & Capabilities

{instructions}

## Available Tools

{tools_section}

## Usage

Invoke via MCP: `run_agent(agent_id="{agent.id}", message="your query")`
"""

    def _build_tool_manifest(self, agent: Agent) -> str:
        return json.dumps(_extract_tool_names(agent), indent=2)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Section headers (lowercase) to strip from public skill documents.
# These are internal operational instructions, not capability descriptions.
_INTERNAL_HEADERS = [
    "safety boundaries",
    "audit & transparency",
    "learning protocol",
]


def _sanitize_instructions(instructions: str) -> str:
    """Remove internal instruction blocks from rendered agent instructions."""
    lines = instructions.split("\n")
    filtered: list[str] = []
    skip = False
    for line in lines:
        lower = line.strip().lower()
        # Skip internal ## sections
        if any(lower == f"## {h}" for h in _INTERNAL_HEADERS):
            skip = True
            continue
        # Skip USER_CONTEXT block (no ## prefix)
        if lower.startswith("additional information:"):
            skip = True
            continue
        # Stop skipping at next section header
        if skip and line.strip().startswith("## "):
            skip = False
        if not skip:
            filtered.append(line)
    return "\n".join(filtered).strip()


def _extract_tool_names(agent: Agent) -> list[str]:
    """Extract MCP tool names from agent's MCPTools instances."""
    from agno.tools.mcp import MCPTools

    names: list[str] = []
    tools = agent.tools
    if not isinstance(tools, list):
        return names
    for toolkit in tools:
        if isinstance(toolkit, MCPTools) and toolkit.include_tools:
            names.extend(toolkit.include_tools)
    return names
