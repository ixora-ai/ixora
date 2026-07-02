"""
Auth Context
============

Shared context variables and constants for the multi-user auth system.

Context variables allow the middleware to pass per-request auth state
to downstream components (e.g., MCPTools header_provider) without
threading it through function arguments.
"""

from __future__ import annotations

import contextvars
from uuid import UUID

from config import settings

# MCP auth mode — "ibmi" enables per-user IBM i authentication.
# Re-exported from settings.auth for backward compat with imports like
# ``from auth.context import MCP_AUTH_MODE``.
MCP_AUTH_MODE = settings.auth.mcp_auth_mode

# Per-request context: the resolved MCP Bearer token
mcp_auth_token: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_auth_token", default=None
)

# Per-request context: the resolved connection ID
mcp_connection_id: contextvars.ContextVar[UUID | None] = contextvars.ContextVar(
    "mcp_connection_id", default=None
)

# Per-request context: the authenticated API key ID (for multi-system lookups)
current_api_key_id: contextvars.ContextVar[UUID | None] = contextvars.ContextVar(
    "current_api_key_id", default=None
)

# Per-request context: the memory/learning scope key for the selected connection.
# Drives per-system isolation of learnings (namespace) and agentic memory (user_id
# fold). ``None`` in static / none-mode preserves the legacy shared "ibmi" namespace.
mcp_memory_namespace: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "mcp_memory_namespace", default=None
)

# Per-request context: decrypted IBM i credentials for the selected connection.
# Consumed by the CLI execution backend (built/Studio agents) to target the chosen
# system per request in ibmi mode. ``None`` outside ibmi mode keeps the static path.
mcp_ibmi_credentials: contextvars.ContextVar[dict[str, str] | None] = (
    contextvars.ContextVar("mcp_ibmi_credentials", default=None)
)
