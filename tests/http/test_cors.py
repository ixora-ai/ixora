"""Wildcard CORS must survive AgentOS.get_app()'s middleware rewrite.

``AgentOS.get_app()`` calls ``agno.os.utils.update_cors_middleware``, which
replaces the CORS middleware we install in ``app.main``/``app.gateway`` and
strips ``"*"`` from the merged origin list. These tests exercise the real
Agno rewrite against a minimal app, then verify ``restore_wildcard_cors``
repairs the out-of-the-box ``CORS_ORIGINS=*`` case without touching
explicit-origin configs.
"""

from __future__ import annotations

from agno.os.utils import update_cors_middleware
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from app.cors import restore_wildcard_cors

UI_ORIGIN = "http://localhost:13000"
AGNO_DEFAULT_ORIGINS = ["http://localhost:3000", "https://os.agno.com"]


def build_app(cors_origins: list[str]) -> FastAPI:
    """Mimic app.main's sequence: install our CORS, then Agno rewrites it."""
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=cors_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_agno_rewrite_strips_wildcard() -> None:
    """The bug: with CORS_ORIGINS=*, Agno's rewrite blocks non-Agno origins."""
    client = TestClient(build_app(["*"]))

    response = preflight(client, UI_ORIGIN)

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_restore_wildcard_cors_reallows_any_origin() -> None:
    app = build_app(["*"])
    restore_wildcard_cors(app, ["*"])
    client = TestClient(app)

    response = preflight(client, UI_ORIGIN)

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"

    get_response = client.get("/health", headers={"Origin": UI_ORIGIN})
    assert get_response.status_code == 200
    assert get_response.headers["access-control-allow-origin"] == "*"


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
