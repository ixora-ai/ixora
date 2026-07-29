"""Async MCP tools for Ixora's AgentOS.

Extends Agno's built-in MCP server with kickoff + poll tools so clients
(e.g. Langflow) whose per-call timeout is shorter than a typical IBM i
agent run can still drive work to completion — including resolving
human-in-the-loop pauses via the built-in ``continue_run`` tool.
"""

from app.mcp_async.tools import build_async_tools

__all__ = ["build_async_tools"]
