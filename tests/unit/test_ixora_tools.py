"""Tier-1 unit tests for ``agents.utils.toolsets.ixora_tools``.

``ixora_tools`` returns an ``MCPTools`` (or ``LazyMCPTools`` when
``MCP_AUTH_MODE=ibmi``) connection to ibmi-mcp-server. No real MCP
server, no DB — construction only.
"""

from __future__ import annotations

from agno.tools.mcp import MCPTools

import agents.utils.toolsets as toolsets
from agents.config import SQL_TOOLS


def test_default_mode_returns_mcp_connection() -> None:
    result = toolsets.ixora_tools(include_tools=SQL_TOOLS)
    assert isinstance(result, MCPTools)
