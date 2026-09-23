"""HTTP-tier fixtures.

``build_app`` spins up a minimal FastAPI app per test with the real
``IxoraAuthMiddleware`` mounted, for exercising routes through the same
request state production sets.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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

    Pass ``extra_routes`` to add custom endpoints.
    """

    def _factory(
        extra_routes: Callable[[FastAPI], None] | None = None,
        *,
        mount_paths: tuple[str, ...] = (),
    ) -> FastAPI:
        from auth.middleware import IxoraAuthMiddleware

        app = FastAPI()
        _default_routes(app)
        if extra_routes is not None:
            extra_routes(app)
        app.add_middleware(IxoraAuthMiddleware, mount_paths=mount_paths)
        return app

    return _factory
