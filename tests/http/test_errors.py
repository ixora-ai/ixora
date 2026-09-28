"""HTTP-tier tests: ``app.errors.install_error_handlers``.

``app.main`` hands AgentOS a pre-built ``base_app``, which makes
``AgentOS.get_app()`` skip its own exception handlers (``if not
self._app_set``). These tests mount the replacement handlers on the same
minimal app the middleware tier uses and pin the wire shape agno 3.0 clients
branch on: ``detail`` always; ``error_id``/``error_type`` whenever the
exception carries an identity; JSON (never text/plain) for an exception that
escapes a route.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from agno.exceptions import (
    AgnoError,
    MigrationRequiredError,
    ModelAuthenticationError,
    SchemaMismatchError,
)
from agno.os.app import _error_body as agno_error_body
from agno.os.utils import AgnoHTTPException
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.errors import _error_body, install_error_handlers

SECRET = "postgresql://ai:hunter2@agentos-db:5432/ai"


def _routes(app: FastAPI) -> None:
    install_error_handlers(app)

    @app.get("/migration-required")
    def _migration_required() -> None:
        # What agno's routers raise once a table fails schema validation
        # (metrics.py: ``except AgnoError as e: raise AgnoHTTPException(e)``).
        raise AgnoHTTPException(MigrationRequiredError("ai.agno_metrics"))

    @app.get("/bare-agno-5xx")
    def _bare_agno_5xx() -> None:
        raise SchemaMismatchError("ai.agno_metrics")

    @app.get("/bare-agno-4xx")
    def _bare_agno_4xx() -> None:
        raise ModelAuthenticationError("Invalid API key", model_name="claude")

    @app.get("/runtime-error")
    def _runtime_error() -> None:
        raise RuntimeError(f"could not connect to {SECRET}")

    @app.get("/not-found")
    def _not_found() -> None:
        raise HTTPException(
            status_code=404, detail="Agent not found", headers={"X-Reason": "gone"}
        )

    @app.get("/validated")
    def _validated(limit: int) -> dict[str, int]:
        return {"limit": limit}


@pytest.fixture
def client(
    build_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setenv("IXORA_AUTH", "none")
    # The general handler answers *and* Starlette re-raises the exception so
    # the server can log it; the client must not turn that re-raise into a
    # test failure.
    return TestClient(
        build_app(extra_routes=_routes),
        base_url="http://localhost",
        raise_server_exceptions=False,
    )


def test_agno_http_exception_keeps_error_identity(client: TestClient) -> None:
    response = client.get("/migration-required")

    assert response.status_code == 500
    body = response.json()
    assert body["error_id"] == "migration_required_error"
    assert body["error_type"] == "migration_required_error"
    assert body["detail"].startswith("Table ai.agno_metrics has an invalid schema")


def test_bare_agno_error_5xx_masks_detail_but_keeps_identity(
    client: TestClient,
) -> None:
    response = client.get("/bare-agno-5xx")

    assert response.status_code == 500
    assert response.json() == {
        "detail": "Internal server error (SchemaMismatchError)",
        "error_id": "schema_mismatch_error",
        "error_type": "schema_mismatch_error",
    }


def test_bare_agno_error_4xx_uses_own_status_and_message(client: TestClient) -> None:
    response = client.get("/bare-agno-4xx")

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Invalid API key",
        "error_id": "model_authentication_error",
        "error_type": "model_authentication_error",
    }


def test_escaped_exception_is_json_and_hides_message(client: TestClient) -> None:
    response = client.get("/runtime-error")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Internal server error (RuntimeError)"}
    assert SECRET not in response.text


def test_plain_http_exception_detail_and_headers_unchanged(
    client: TestClient,
) -> None:
    response = client.get("/not-found")

    assert response.status_code == 404
    assert response.json() == {"detail": "Agent not found"}
    assert response.headers["x-reason"] == "gone"


def test_validation_error_stays_fastapi_shaped(client: TestClient) -> None:
    response = client.get("/validated", params={"limit": "many"})

    assert response.status_code == 422
    (error,) = response.json()["detail"]
    assert error["loc"] == ["query", "limit"]


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError("boom"),
        HTTPException(status_code=404, detail="Agent not found"),
        AgnoError("generic", status_code=503),
        MigrationRequiredError("ai.agno_metrics"),
        AgnoHTTPException(SchemaMismatchError("ai.agno_metrics")),
    ],
    ids=lambda exc: type(exc).__name__,
)
def test_error_body_matches_agno(exc: BaseException) -> None:
    """``_error_body`` is a copy of agno's, not an import — keep it in step."""
    assert _error_body("detail", exc) == agno_error_body("detail", exc)
