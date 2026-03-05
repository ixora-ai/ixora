"""
API Key Auth Middleware
======================

Starlette middleware that validates API keys on every request.

Skips health/status endpoints. Falls back to OS_SECURITY_KEY if configured.
Sets ``request.state.auth_key`` with key metadata on success.

When multi-user auth is enabled (``MCP_AUTH_MODE=ibmi``), also resolves the
caller's IBM i system connection and sets MCP auth context variables so the
MCP proxy can inject per-user Bearer tokens.
"""

from __future__ import annotations

import logging
from os import getenv
from typing import TYPE_CHECKING
from uuid import UUID

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

if TYPE_CHECKING:
    from auth.connections import ConnectionsService
    from auth.mcp_tokens import MCPTokenManager
    from starlette.types import ASGIApp

from auth.rate_limit import RateLimiter
from auth.service import AuthService

logger = logging.getLogger(__name__)

# Paths that never require authentication
EXEMPT_PATHS = frozenset(
    {
        "/health",
        "/healthz",
        "/status",
        "/openapi.json",
        "/docs",
        "/redoc",
        "/favicon.ico",
    }
)

# Path prefixes that never require authentication
EXEMPT_PREFIXES = (
    "/docs",
    "/redoc",
)


class APIKeyAuthMiddleware(BaseHTTPMiddleware):
    """Validate ``Authorization: Bearer <key>`` on every request.

    Auth is skipped when ``AUTH_ENABLED`` is not ``true``.

    Verification order:
    1. Check API keys table (hashed lookup)
    2. Fall back to ``OS_SECURITY_KEY`` env var (legacy single-token)
    3. Reject with 401

    When ``MCP_AUTH_MODE=ibmi``, after successful API key auth the middleware
    resolves the user's IBM i system connection and acquires an MCP Bearer
    token, setting context variables for the MCP proxy.
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self._enabled = getenv("AUTH_ENABLED", "").lower() == "true"
        self._mcp_auth_mode = getenv("MCP_AUTH_MODE", "none").lower()
        self._auth_service: AuthService | None = None
        self._rate_limiter: RateLimiter | None = None
        self._os_security_key = getenv("OS_SECURITY_KEY", "")
        self._initialized = False
        # Lazy-loaded connection services (only when MCP_AUTH_MODE=ibmi)
        self._conn_service: ConnectionsService | None = None
        self._token_manager: MCPTokenManager | None = None

    def _lazy_init(self) -> None:
        """Initialize DB-dependent objects on first request (not import time)."""
        if self._initialized:
            return
        try:
            self._auth_service = AuthService()
            self._rate_limiter = RateLimiter()
            # Bootstrap master key if configured
            master_key = getenv("AUTH_MASTER_KEY", "")
            if master_key and self._auth_service:
                self._auth_service.bootstrap_from_env(master_key)

            # Initialize connection services for multi-user MCP auth
            if self._mcp_auth_mode == "ibmi":
                from auth.connections import ConnectionsService as ConnSvc
                from auth.mcp_tokens import MCPTokenManager as TM

                self._conn_service = ConnSvc()
                self._token_manager = TM()
                logger.info("Multi-user MCP auth enabled (MCP_AUTH_MODE=ibmi)")

            self._initialized = True
        except Exception:
            logger.exception(
                "Failed to initialize auth service — auth will reject all requests"
            )
            self._initialized = True  # Don't retry on every request

    async def _resolve_mcp_connection(self, request: Request) -> None:
        """Resolve the user's IBM i system connection and acquire an MCP token.

        Sets context variables for the MCP proxy to inject auth headers.
        Only runs when ``MCP_AUTH_MODE=ibmi`` and connection services are available.
        """
        if not self._conn_service or not self._token_manager:
            return

        auth_key = getattr(request.state, "auth_key", None)
        if not auth_key or "id" not in auth_key:
            return

        api_key_id = UUID(str(auth_key["id"]))

        # Check for explicit connection selection via header
        conn_header = request.headers.get("x-system-connection", "")
        conn_svc = self._conn_service

        conn = None
        if conn_header:
            # Try as UUID first, then as connection name
            try:
                conn_id = UUID(conn_header)
                conn = conn_svc.get_connection(conn_id, api_key_id)
            except ValueError:
                # Not a UUID — look up by name
                connections = conn_svc.list_connections(api_key_id)
                conn = next((c for c in connections if c["name"] == conn_header), None)
        else:
            # Use default connection
            conn = conn_svc.get_default_connection(api_key_id)

        if conn is None:
            # No connection configured — agent will use fallback (no MCP auth)
            return

        connection_id = UUID(str(conn["id"]))
        creds = conn_svc.get_connection_credentials(connection_id, api_key_id)
        if creds is None:
            logger.warning(
                "Could not decrypt credentials for connection %s", connection_id
            )
            return

        try:
            from auth.mcp_proxy import mcp_auth_token, mcp_upstream_override

            token = await self._token_manager.get_token(
                connection_id=connection_id,
                host=creds["host"],
                port=creds["port"],
                user=creds["user"],
                password=creds["password"],
                mcp_server_url=creds.get("mcp_server_url"),
            )
            # Set context variables for the MCP proxy
            mcp_auth_token.set(token)
            if creds.get("mcp_server_url"):
                mcp_upstream_override.set(creds["mcp_server_url"])

            # Set on request state for downstream access
            request.state.mcp_token = token
            request.state.mcp_connection_id = str(connection_id)

            conn_svc.touch_last_connected(connection_id)

        except Exception:
            logger.exception(
                "Failed to acquire MCP token for connection %s", connection_id
            )
            # Don't fail the request — agents can still work without MCP auth
            # (e.g., knowledge agent, pal agent don't need IBM i)

    async def dispatch(self, request: Request, call_next):  # type: ignore[override]
        # Skip auth if disabled
        if not self._enabled:
            return await call_next(request)

        # Skip exempt paths
        path = request.url.path.rstrip("/")
        if path in EXEMPT_PATHS or path.startswith(EXEMPT_PREFIXES):
            return await call_next(request)

        # Skip OPTIONS (CORS preflight)
        if request.method == "OPTIONS":
            return await call_next(request)

        # Lazy init on first authed request
        self._lazy_init()

        # Extract bearer token
        auth_header = request.headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return self._unauthorized("Authorization header required (Bearer token)")

        token = auth_header[7:]  # Strip "Bearer "
        if not token:
            return self._unauthorized("Empty bearer token")

        # Rate limit check (by IP before key verification to prevent hash-flood)
        client_ip = request.client.host if request.client else "unknown"
        if self._rate_limiter:
            allowed, headers = self._rate_limiter.check(client_ip)
            if not allowed:
                logger.warning("Rate limit exceeded: ip=%s path=%s", client_ip, path)
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded"},
                    headers=headers,
                )

        # 1. Try API keys table
        if self._auth_service:
            key_meta = self._auth_service.verify_key(token)
            if key_meta:
                # Rate limit by key (stricter per-key limit)
                if self._rate_limiter:
                    key_allowed, key_headers = self._rate_limiter.check(
                        f"key:{key_meta['id']}"
                    )
                    if not key_allowed:
                        logger.warning(
                            "Rate limit exceeded: key_prefix=%s path=%s",
                            key_meta.get("key_prefix", "?"),
                            path,
                        )
                        return JSONResponse(
                            status_code=429,
                            content={"detail": "Rate limit exceeded"},
                            headers=key_headers,
                        )

                # Auth success — set state for downstream
                request.state.authenticated = True
                request.state.auth_key = key_meta
                request.state.user_id = str(key_meta["id"])
                request.state.scopes = key_meta.get("scopes", [])

                # Resolve MCP connection for multi-user auth
                if self._mcp_auth_mode == "ibmi":
                    await self._resolve_mcp_connection(request)

                logger.info(
                    "auth_success key_prefix=%s key_name=%s method=%s path=%s",
                    key_meta.get("key_prefix", "?"),
                    key_meta.get("name", "?"),
                    request.method,
                    path,
                )
                return await call_next(request)

        # 2. Fall back to OS_SECURITY_KEY
        if self._os_security_key and AuthService.verify_legacy_key(
            token, self._os_security_key
        ):
            request.state.authenticated = True
            request.state.user_id = "__legacy__"
            request.state.scopes = ["admin", "agents:run", "teams:run", "workflows:run"]

            logger.info("auth_success_legacy method=%s path=%s", request.method, path)
            return await call_next(request)

        # 3. Reject
        logger.warning(
            "auth_failure reason=invalid_key method=%s path=%s ip=%s",
            request.method,
            path,
            client_ip,
        )
        return self._unauthorized("Invalid API key")

    @staticmethod
    def _unauthorized(detail: str) -> JSONResponse:
        return JSONResponse(
            status_code=401,
            content={"detail": detail},
            headers={"WWW-Authenticate": "Bearer"},
        )
