"""Wildcard CORS must survive AgentOS.get_app()'s middleware rewrite.

``AgentOS.get_app()`` calls ``agno.os.utils.update_cors_middleware``, which
replaces the CORS middleware we install in ``app.main``/``app.multi_main``,
drops ``"*"`` from the merged origin list and keeps an existing
``allow_origin_regex``. These tests exercise the real Agno rewrite against a
minimal app, then verify ``restore_cors`` keeps the out-of-the-box
``CORS_ORIGINS=*`` case working without touching explicit-origin configs.

The repaired wildcard must echo the requesting origin with credentials
enabled rather than send a literal ``*``: browsers reject a wildcard
``Access-Control-Allow-Origin`` for credentialed requests, and os.agno.com
sends credentialed requests.
"""

from __future__ import annotations

import pytest
from agno.os.utils import update_cors_middleware
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

from app.cors import add_cors, restore_cors

UI_ORIGIN = "http://localhost:13000"
LAN_UI_ORIGIN = "http://192.168.7.20:13000"
AGNO_UI_ORIGIN = "https://os.agno.com"
AGNO_DEFAULT_ORIGINS = ["http://localhost:3000", AGNO_UI_ORIGIN]


def build_app(cors_origins: list[str]) -> FastAPI:
    """Mimic app.main's sequence: install our CORS, then Agno rewrites it."""
    app = FastAPI()
    add_cors(app, cors_origins)

    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    update_cors_middleware(app, AGNO_DEFAULT_ORIGINS)
    return app


def preflight(client: TestClient, origin: str, path: str = "/health"):
    return client.options(
        path,
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


def test_agno_rewrite_keeps_the_wildcard_regex() -> None:
    """Since agno 3.1.2 the rewrite keeps an existing ``allow_origin_regex``,
    so the out-of-the-box ``CORS_ORIGINS=*`` survives it."""
    client = TestClient(build_app(["*"]))

    response = preflight(client, UI_ORIGIN)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == UI_ORIGIN


def test_restore_cors_reallows_any_origin() -> None:
    """Wildcard echoes the requesting origin — any UI host/port works."""
    app = build_app(["*"])
    restore_cors(app, ["*"])
    client = TestClient(app)

    for origin in (UI_ORIGIN, LAN_UI_ORIGIN):
        response = preflight(client, origin)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "Origin" in response.headers["vary"]

        # Vary: Origin on the real (cacheable) response, not just the
        # preflight — without it a shared cache could serve one echoed
        # origin to every client.
        get_response = client.get("/health", headers={"Origin": origin})
        assert get_response.status_code == 200
        assert get_response.headers["access-control-allow-origin"] == origin
        assert "Origin" in get_response.headers["vary"]


def test_restore_cors_supports_credentialed_requests() -> None:
    """os.agno.com sends credentialed requests: the origin must be echoed
    with allow-credentials on every response — a literal ``*`` (or an echo
    only when a Cookie header happens to be present) is rejected by the
    browser and the real request never fires.
    """
    app = build_app(["*"])
    restore_cors(app, ["*"])
    client = TestClient(app)

    response = preflight(client, AGNO_UI_ORIGIN)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == AGNO_UI_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"

    # Echo must not depend on a Cookie header being present.
    get_response = client.get("/health", headers={"Origin": AGNO_UI_ORIGIN})
    assert get_response.status_code == 200
    assert get_response.headers["access-control-allow-origin"] == AGNO_UI_ORIGIN
    assert get_response.headers["access-control-allow-credentials"] == "true"
    assert "Origin" in get_response.headers["vary"]


def test_restore_cors_leaves_explicit_origins_untouched() -> None:
    app = build_app([UI_ORIGIN])
    restore_cors(app, [UI_ORIGIN])
    client = TestClient(app)

    # The explicit origin survives Agno's merge, with credentials enabled.
    response = preflight(client, UI_ORIGIN)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == UI_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"

    # Agno's default origins stay allowed too.
    agno_response = preflight(client, AGNO_DEFAULT_ORIGINS[0])
    assert agno_response.status_code == 200

    # Unlisted origins stay blocked.
    blocked = preflight(client, "http://evil.example")
    assert blocked.status_code == 400


class _RejectUnauthenticated:
    """Stands in for the auth middleware refusing a request without a token."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        response = JSONResponse({"detail": "Authentication required"}, 401)
        await response(scope, receive, send)


def test_wildcard_cors_headers_survive_auth_401() -> None:
    """CORS must wrap auth so 401s carry CORS headers (app.main's ordering).

    ``restore_cors`` must preserve the auth middleware and
    re-install CORS outermost: a middleware-level 401 without the echoed
    origin renders in the browser as an opaque CORS failure instead of an
    auth error the UI can show.
    """
    app = FastAPI()
    # Same order as app.main: auth first, CORS second → CORS runs first.
    app.add_middleware(_RejectUnauthenticated)
    add_cors(app, ["*"])

    @app.get("/protected")
    def _protected() -> dict[str, str]:
        return {"status": "ok"}

    update_cors_middleware(app, AGNO_DEFAULT_ORIGINS)
    restore_cors(app, ["*"])

    client = TestClient(app)
    response = client.get("/protected", headers={"Origin": UI_ORIGIN})

    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == UI_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


def test_multi_main_parent_wildcard_covers_mounted_instances() -> None:
    """Mimic app.multi_main: parent gets add_cors and is never rewritten.

    Agno's rewrite runs only on each mounted child there, so the parent's
    wildcard middleware is what answers preflights for mounted paths
    (before the child's stricter allowlist can 400 them) and echoes the
    origin on responses from mounted routes.
    """
    parent = FastAPI()
    add_cors(parent, ["*"])

    child = FastAPI()

    @child.get("/health")
    def _child_health() -> dict[str, str]:
        return {"status": "ok"}

    update_cors_middleware(child, AGNO_DEFAULT_ORIGINS)
    parent.mount("/full", child)
    client = TestClient(parent)

    for origin in (LAN_UI_ORIGIN, AGNO_UI_ORIGIN):
        response = preflight(client, origin, path="/full/health")
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-credentials"] == "true"

        get_response = client.get("/full/health", headers={"Origin": origin})
        assert get_response.status_code == 200
        assert get_response.headers["access-control-allow-origin"] == origin
        assert get_response.headers["access-control-allow-credentials"] == "true"
        assert "Origin" in get_response.headers["vary"]


def test_none_mode_allows_only_pages_on_this_machine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IXORA_AUTH=none: whatever CORS_ORIGINS says, and after agno's rewrite
    added its own origins."""
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = build_app(["*"])
    restore_cors(app, ["*"])
    client = TestClient(app)

    for origin in (UI_ORIGIN, "http://127.0.0.1:3000", "https://[::1]"):
        response = preflight(client, origin)
        assert response.headers["access-control-allow-origin"] == origin
    for origin in (LAN_UI_ORIGIN, AGNO_UI_ORIGIN, "http://localhost.evil.example"):
        response = preflight(client, origin)
        assert "access-control-allow-origin" not in response.headers
