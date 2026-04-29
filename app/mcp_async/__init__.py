"""Async MCP tools for Ixora's AgentOS.

Extends Agno's built-in MCP server with kickoff + poll + cancel tools so
clients (e.g. Langflow) whose per-call timeout is shorter than a typical
IBM i agent run can still drive work to completion.
"""

from app.mcp_async.tools import register_async_tools

__all__ = ["register_async_tools"]
