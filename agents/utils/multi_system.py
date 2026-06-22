"""Shared utilities for multi-system agent operations.

Provides helpers for creating per-system agents that target different
IBM i connections in parallel. Used by multi-system teams.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from agno.tools.mcp import MCPTools, StreamableHTTPClientParams

from agents.config import MCP_URL
from agents.utils.tools import get_toolsets
from auth.connections import ConnectionsService
from auth.mcp_tokens import get_token_manager
from config import settings

logger = logging.getLogger(__name__)


def get_active_connections(api_key_id: UUID) -> list[dict[str, Any]]:
    """Return all active connections for an API key."""
    conn_svc = ConnectionsService()
    connections = conn_svc.list_connections(api_key_id)
    return [c for c in connections if c.get("is_active", True)]


async def acquire_system_tokens(
    connections: list[dict[str, Any]], api_key_id: UUID
) -> dict[UUID, str]:
    """Acquire MCP tokens for all connections concurrently."""
    conn_svc = ConnectionsService()
    token_manager = get_token_manager()

    async def _acquire(conn: dict[str, Any]) -> tuple[UUID, str] | None:
        conn_id = UUID(str(conn["id"]))
        creds = conn_svc.get_connection_credentials(conn_id, api_key_id)
        if creds is None:
            logger.warning("No credentials for connection %s, skipping", conn_id)
            return None
        try:
            token = await token_manager.get_token(
                connection_id=conn_id,
                host=creds["host"],
                port=creds["port"],
                user=creds["user"],
                password=creds["password"],
            )
            return (conn_id, token)
        except Exception:
            logger.exception("Failed to acquire token for connection %s", conn_id)
            return None

    results = await asyncio.gather(*[_acquire(c) for c in connections])
    return {r[0]: r[1] for r in results if r is not None}


def create_system_mcp_tools(
    token: str,
    toolsets: list[str],
    *,
    include_tools: list[str] | None = None,
    requires_confirmation_tools: list[str] | None = None,
) -> MCPTools:
    """Create MCPTools bound to a specific system via its pre-acquired token.

    Uses plain MCPTools (not LazyMCPTools) because the token is already known
    at member-creation time.  Headers are baked into ``server_params`` so the
    transport doesn't need a header_provider / contextvar dance.

    ``refresh_connection=True`` ensures a fresh connection per agent run,
    which keeps each connection's anyio cancel-scope inside a single task
    and avoids the cross-task RuntimeError that the streamable-http transport
    hits when the team coordinator delegates across asyncio tasks.
    """
    tool_names = get_toolsets(*toolsets)
    if include_tools:
        tool_names.extend(include_tools)

    mcp_kwargs: dict[str, Any] = {}
    if requires_confirmation_tools:
        mcp_kwargs["requires_confirmation_tools"] = requires_confirmation_tools

    return MCPTools(
        server_params=StreamableHTTPClientParams(
            url=MCP_URL,
            headers={"Authorization": f"Bearer {token}"},
        ),
        transport="streamable-http",
        timeout_seconds=settings.mcp.tool_timeout_seconds,
        include_tools=tool_names,
        refresh_connection=True,
        **mcp_kwargs,
    )
