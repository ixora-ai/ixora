"""Shared utilities for multi-system agent operations.

Provides helpers for creating per-system agents that target different
IBM i connections in parallel. Used by multi-system teams.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from agents.config import MCP_URL
from agents.utils.lazy_mcp import LazyMCPTools
from agents.utils.tools import get_toolsets
from auth.connections import ConnectionsService
from auth.mcp_tokens import get_token_manager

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


def create_system_header_provider(token: str) -> Callable[..., dict[str, str]]:
    """Create a closure-based header provider bound to a specific MCP token."""

    def _provider(**kwargs: Any) -> dict[str, str]:  # noqa: ARG001
        return {"Authorization": f"Bearer {token}"}

    return _provider


def create_system_mcp_tools(
    token: str,
    toolsets: list[str],
    *,
    include_tools: list[str] | None = None,
    requires_confirmation_tools: list[str] | None = None,
) -> LazyMCPTools:
    """Create LazyMCPTools bound to a specific system via its pre-acquired token."""
    tool_names = get_toolsets(*toolsets)
    if include_tools:
        tool_names.extend(include_tools)

    kwargs: dict[str, Any] = {}
    if requires_confirmation_tools:
        kwargs["requires_confirmation_tools"] = requires_confirmation_tools

    return LazyMCPTools(
        url=MCP_URL,
        transport="streamable-http",
        timeout_seconds=30,
        include_tools=tool_names,
        header_provider=create_system_header_provider(token),
        refresh_connection=True,
        **kwargs,
    )
