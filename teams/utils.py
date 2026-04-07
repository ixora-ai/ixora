"""Shared team utilities — member construction helpers.

Extracted from ``teams.ibmi_team`` so multiple team modules can reuse
the ``_team_member`` pattern without cross-team import dependencies.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agno.agent import Agent
from agno.tools import Toolkit
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.base import get_model

MEMBER_MODEL = get_model(model_id="anthropic:claude-sonnet-4-6")


def _team_member(agent: Agent) -> Agent:
    """Create a team-variant: Sonnet 4.6, no ID conflicts, no tool confirmations.

    Disables requires_confirmation_tools as workaround for os.agno.com routing
    team continuations to /agents/ (404). See #4.
    Members already validate SQL via validate_query before execute_sql.

    NOTE: deep_copy shares MCPTools objects with the original agent. We must
    replace the tools list with new MCPTools instances to avoid mutating the
    original agent's confirmation config.
    """
    copy = agent.deep_copy(update={"id": None, "model": MEMBER_MODEL})
    if copy.tools and isinstance(copy.tools, list):
        new_tools: list[
            Toolkit | Callable[..., Any] | Function | dict[str, Any]
        ] = []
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
