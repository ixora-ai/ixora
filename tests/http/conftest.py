"""HTTP-tier fixtures.

The middleware exposes 11+ behaviorally-distinct dispatch branches; rather
than unit-test the helper methods in isolation, we spin up a minimal
FastAPI app per test, mount the real ``APIKeyAuthMiddleware``, and exercise
the composition with FastAPI's ``TestClient``.

We mock the DB-touching dependencies (``AuthService``, ``RateLimiter``,
``ConnectionsService``, ``MCPTokenManager``) so this tier runs without a
running Postgres or MCP server.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, Request


def _default_routes(app: FastAPI) -> None:
    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/protected")
    def _protected(request: Request) -> dict[str, Any]:
        return {
            "user_id": getattr(request.state, "user_id", None),
            "scopes": getattr(request.state, "scopes", []),
            "authenticated": getattr(request.state, "authenticated", False),
        }


@pytest.fixture
def build_app() -> Callable[..., FastAPI]:
    """Return a factory that mounts the auth middleware on a fresh FastAPI app.

    Pass ``extra_routes`` to add custom endpoints. Patches to AuthService /
    RateLimiter must be active *before* this is called (middleware
    initializes lazily on first request).
    """

    def _factory(
        extra_routes: Callable[[FastAPI], None] | None = None,
    ) -> FastAPI:
        from auth.middleware import APIKeyAuthMiddleware

        app = FastAPI()
        _default_routes(app)
        if extra_routes is not None:
            extra_routes(app)
        app.add_middleware(APIKeyAuthMiddleware)
        return app

    return _factory


@pytest.fixture
def mock_auth_service() -> MagicMock:
    """A MagicMock with verify_key returning None by default.

    ``key_invalid_reason`` (the by-id check the scheduler branch runs on a
    schedule's owner) defaults to None — "valid" — so a MagicMock's truthy
    default return does not read as a rejection reason.
    """
    svc = MagicMock()
    svc.verify_key.return_value = None
    svc.key_invalid_reason.return_value = None
    return svc


@pytest.fixture
def mock_rate_limiter() -> MagicMock:
    """A MagicMock whose check() returns (True, {}) by default."""
    rl = MagicMock()
    rl.check.return_value = (True, {})
    return rl


@pytest.fixture(autouse=True)
def _reset_auth_contextvars() -> Iterator[None]:
    """Reset MCP / api-key contextvars between tests.

    The middleware sets these via ``contextvar.set()`` per request; without
    resetting, test order can leak the previous test's values.
    """
    from auth.context import current_api_key_id, mcp_auth_token, mcp_connection_id

    tokens = (
        mcp_auth_token.set(""),
        mcp_connection_id.set(None),
        current_api_key_id.set(None),
    )
    try:
        yield
    finally:
        # contextvar.reset takes the token returned by set()
        mcp_auth_token.reset(tokens[0])
        mcp_connection_id.reset(tokens[1])
        current_api_key_id.reset(tokens[2])
