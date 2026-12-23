"""Agents and teams published as named tools on the instance's MCP server.

An agent or team is published with ``POST /mcp-tools``
(:mod:`app.mcp_tools.router`): a row of ``ixora.mcp_tools`` with a tool name
(:mod:`app.mcp_tools.service`). ``/mcp`` reads the rows on each request
(:mod:`app.mcp_tools.server`), so a change applies at once, in every API
process. A named tool is ``run_agent`` or ``run_team`` with the id filled in.
"""

from app.mcp_tools.service import forget_component

__all__ = ["forget_component"]
