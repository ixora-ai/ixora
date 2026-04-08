"""Agent copy utility for teams and workflows.

Creates isolated deep copies of agents with stripped confirmation tools
and optional attribute overrides. Used by teams (model swap) and
workflows (json_mode, output_schema).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agno.agent import Agent
from agno.tools import Toolkit
from agno.tools.function import Function
from agno.tools.mcp import MCPTools


def derive_agent(agent: Agent, update: dict[str, Any] | None = None) -> Agent:
    """Deep-copy an agent with overrides and stripped confirmation tools.

    Args:
        agent: Source agent to copy.
        update: Dict of Agent attributes to override on the copy
                (e.g. ``{"model": sonnet, "use_json_mode": True}``).

    Returns:
        Isolated copy safe for team/workflow use.
    """
    base_update: dict[str, Any] = {"id": None}
    if update:
        base_update.update(update)

    copy = agent.deep_copy(update=base_update)

    # Rebuild MCPTools instances to strip requires_confirmation_tools.
    # deep_copy shares MCPTools by reference — mutating the copy would
    # mutate the original.
    if copy.tools and isinstance(copy.tools, list):
        new_tools: list[Toolkit | Callable[..., Any] | Function | dict[str, Any]] = []
        for tool in copy.tools:
            if isinstance(tool, MCPTools):
                new_mcp = MCPTools(
                    url=tool.url,
                    transport=tool.transport,  # type: ignore[arg-type]
                    timeout_seconds=tool.timeout_seconds,
                    include_tools=list(tool.include_tools)
                    if tool.include_tools
                    else None,
                    requires_confirmation_tools=[],
                )
                new_tools.append(new_mcp)
            else:
                new_tools.append(tool)
        copy.tools = new_tools

    return copy
