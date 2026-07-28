"""Wildcard CORS must survive AgentOS.get_app()'s middleware rewrite.

``AgentOS.get_app()`` calls ``agno.os.utils.update_cors_middleware``, which
replaces the CORS middleware we install in ``app.main``/``app.multi_main``
and strips ``"*"`` from the merged origin list. These tests exercise the
real Agno rewrite against a minimal app, then verify ``restore_wildcard_cors``
repairs the out-of-the-box ``CORS_ORIGINS=*`` case without touching
explicit-origin configs.

The repaired wildcard must echo the requesting origin with credentials
enabled rather than send a literal ``*``: browsers reject a wildcard
``Access-Control-Allow-Origin`` for credentialed requests, and os.agno.com
sends credentialed requests.
"""

from __future__ import annotations

from agno.os.utils import update_cors_middleware
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.cors import add_cors, restore_wildcard_cors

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


def preflight(client: TestClient, origin: str):
    return client.options(
        "/health",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )


def test_agno_rewrite_strips_wildcard() -> None:
    """The bug: with CORS_ORIGINS=*, Agno's rewrite blocks non-Agno origins."""
    client = TestClient(build_app(["*"]))

    response = preflight(client, UI_ORIGIN)

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_restore_wildcard_cors_reallows_any_origin() -> None:
    """Wildcard echoes the requesting origin — any UI host/port works."""
    app = build_app(["*"])
    restore_wildcard_cors(app, ["*"])
    client = TestClient(app)

    for origin in (UI_ORIGIN, LAN_UI_ORIGIN):
        response = preflight(client, origin)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "Origin" in response.headers["vary"]

        get_response = client.get("/health", headers={"Origin": origin})
        assert get_response.status_code == 200
        assert get_response.headers["access-control-allow-origin"] == origin


def test_restore_wildcard_cors_supports_credentialed_requests() -> None:
    """os.agno.com sends credentialed requests: the origin must be echoed
    with allow-credentials on every response — a literal ``*`` (or an echo
    only when a Cookie header happens to be present) is rejected by the
    browser and the real request never fires.
    """
    app = build_app(["*"])
    restore_wildcard_cors(app, ["*"])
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


def test_restore_wildcard_cors_leaves_explicit_origins_untouched() -> None:
    app = build_app([UI_ORIGIN])
    restore_wildcard_cors(app, [UI_ORIGIN])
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
