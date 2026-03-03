"""
API Key Auth Middleware
======================

Starlette middleware that validates API keys on every request.

Skips health/status endpoints. Falls back to OS_SECURITY_KEY if configured.
Sets ``request.state.auth_key`` with key metadata on success.
"""

from __future__ import annotations

import logging
from os import getenv
from typing import TYPE_CHECKING

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

if TYPE_CHECKING:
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
    """

    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self._enabled = getenv("AUTH_ENABLED", "").lower() == "true"
        self._auth_service: AuthService | None = None
        self._rate_limiter: RateLimiter | None = None
        self._os_security_key = getenv("OS_SECURITY_KEY", "")
        self._initialized = False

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
            self._initialized = True
        except Exception:
            logger.exception(
                "Failed to initialize auth service — auth will reject all requests"
            )
            self._initialized = True  # Don't retry on every request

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
