"""``UnreachedRecorder``: the refusals agno answers itself for service accounts
it verified and the scheduler, which no gate of agno's records and the caller
middleware never sees.

The app has agno's real ``AuthMiddleware`` and ixora's caller middleware (the
``callers`` fixture), the recorder outside both, and a recording sink where
AgentOS puts the sink of ``Authorization(audit=...)``.
"""

from __future__ import annotations

import hashlib
from uuid import uuid4

import pytest
from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID
from agno.os.service_accounts import ServiceAccountVerification, VerificationStatus
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from auth.decisions import UnreachedRecorder
from auth.principals import Principal
from tests.fakes.audit_sink import RecordingSink
from tests.http.conftest import INTERNAL_TOKEN, Callers

MEMBER = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
ACCOUNT = Principal(
    uuid4(), "bob", "member", False, via="sa:ci", credential_id=str(uuid4())
)


def _routes(app: FastAPI) -> None:
    def ok() -> dict[str, str]:
        return {"ok": "yes"}

    for method, path in [
        ("GET", "/agents"),
        ("GET", "/sessions"),
        ("DELETE", "/approvals/{approval_id}"),
        ("GET", "/connections"),
    ]:
        app.add_api_route(path, ok, methods=[method])

    def bad_login() -> JSONResponse:
        return JSONResponse({"error_id": "invalid_credentials"}, status_code=401)

    app.add_api_route("/auth/login", bad_login, methods=["POST"])


@pytest.fixture
def served(callers: Callers) -> tuple[TestClient, RecordingSink]:
    app = FastAPI()
    _routes(app)
    sink = RecordingSink()
    app.state.authz_audit = sink
    app = callers.app(app)
    app.add_middleware(UnreachedRecorder)
    return TestClient(app), sink


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def _token(headers: dict[str, str]) -> str:
    return headers["Authorization"].removeprefix("Bearer ")


def test_an_account_refused_by_agnos_scope_gate_is_one_denied_row(
    served: tuple[TestClient, RecordingSink], callers: Callers
) -> None:
    client, sink = served
    headers = callers.headers(ACCOUNT, ["agents:read"])

    assert client.get("/sessions", headers=headers).status_code == 403

    assert sink.decisions() == [
        ("access.denied", "sa:ci", "GET /sessions", ["sessions:read"], None)
    ]
    # The reference is the token's hash: the first 12 hex of the account's
    # stored token_hash when agno hashes the same way.
    assert sink.events[0].metadata["token"] == _hash(_token(headers))
    assert sink.events[0].metadata["scopes"] == ["agents:read"]


def test_an_unknown_or_revoked_token_has_no_row(
    served: tuple[TestClient, RecordingSink],
) -> None:
    """agno never verified it: anyone could send one, and grow the trail."""
    client, sink = served
    token = "agno_pat_revoked" + "x" * 20

    response = client.get("/agents", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 401
    assert sink.events == []


def test_a_public_path_refusal_with_a_token_has_no_row(
    served: tuple[TestClient, RecordingSink],
) -> None:
    """agno passes a public path through without looking at the bearer."""
    client, sink = served

    response = client.post(
        "/auth/login", headers={"Authorization": "Bearer agno_pat_made" + "x" * 20}
    )

    assert response.status_code == 401
    assert sink.events == []


def test_a_scheduled_run_agno_refuses_is_a_denied_row(
    served: tuple[TestClient, RecordingSink],
) -> None:
    """The internal token holds the run scopes only."""
    client, sink = served

    response = client.get(
        "/sessions", headers={"Authorization": f"Bearer {INTERNAL_TOKEN}"}
    )

    assert response.status_code == 403
    assert sink.decisions() == [
        (
            "access.denied",
            INTERNAL_SCHEDULER_USER_ID,
            "GET /sessions",
            ["sessions:read"],
            None,
        )
    ]


def test_a_request_the_caller_middleware_recorded_is_not_recorded_again(
    served: tuple[TestClient, RecordingSink], callers: Callers
) -> None:
    client, sink = served
    headers = callers.headers(ACCOUNT, ["agents:read"])

    assert client.get("/connections", headers=headers).status_code == 403

    assert sink.decisions() == [
        (
            "access.denied",
            "sa:ci",
            "GET /connections",
            ["connections:read"],
            "insufficient_scope",
        )
    ]


def test_an_allowed_request_adds_no_row_here(
    served: tuple[TestClient, RecordingSink], callers: Callers
) -> None:
    client, sink = served

    client.get("/agents", headers=callers.headers(ACCOUNT, ["agents:read"]))

    assert [d[0] for d in sink.decisions()] == ["access.allowed"]


def test_a_person_refused_by_agno_has_agnos_row_alone(
    served: tuple[TestClient, RecordingSink], callers: Callers
) -> None:
    client, sink = served

    refused = client.delete("/approvals/a1", headers=callers.headers(MEMBER))
    assert refused.status_code == 403

    assert [(d[0], d[1], d[2]) for d in sink.decisions()] == [
        ("access.denied", "bob", "DELETE /approvals/a1")
    ]


def test_a_request_with_no_credential_has_no_row(
    served: tuple[TestClient, RecordingSink],
) -> None:
    client, sink = served

    assert client.get("/agents").status_code == 401
    assert (
        client.get("/agents", headers={"Authorization": "Bearer junk"}).status_code
        == 401
    )

    assert sink.events == []


def test_a_throttled_token_has_no_row(
    served: tuple[TestClient, RecordingSink], callers: Callers
) -> None:
    """agno answers 429 after repeated failures: those would let one client
    grow the trail."""

    async def throttled(token: str, client_key: str | None = None):
        return ServiceAccountVerification(status=VerificationStatus.THROTTLED)

    callers.verifier.verify = throttled  # type: ignore[method-assign]
    client, sink = served

    response = client.get(
        "/agents", headers={"Authorization": "Bearer agno_pat_" + "x" * 20}
    )

    assert response.status_code == 429
    assert sink.events == []


def test_without_a_sink_the_recorder_passes_everything_through(
    callers: Callers,
) -> None:
    app = FastAPI()
    _routes(app)
    app = callers.app(app)
    app.add_middleware(UnreachedRecorder)

    with TestClient(app) as client:  # the lifespan scope passes through too
        assert client.get("/agents").status_code == 401
        headers = callers.headers(MEMBER)
        assert client.get("/agents", headers=headers).status_code == 200
