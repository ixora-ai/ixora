"""``/auth/service-accounts`` behind agno's AuthMiddleware and the caller
middleware: the refusals that come before the database, with the database
unreachable. ``tests/integration/test_roles_api.py`` mints, lists and sets
roles on Postgres; ``test_service_account_roles.py`` runs the SQL.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from agno.os.authz import Authorization
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth.sa_router as sa_router
from auth.principals import Principal
from auth.scopes import ADMIN_SCOPE
from tests.http.conftest import Callers

ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))


@pytest.fixture
def client(callers: Callers, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    def unreachable() -> Any:
        raise AssertionError("the database was reached")

    monkeypatch.setattr(sa_router, "get_engine", unreachable)
    app = FastAPI()
    app.include_router(sa_router.service_accounts_router)
    return TestClient(callers.app(app))


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json()["error_id"]


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/auth/service-accounts", {"name": "ci", "role": "member"}),
        ("PATCH", "/auth/service-accounts/ci", {"role": "member"}),
    ],
)
def test_only_people_mint_or_set_a_role(
    callers: Callers, client: TestClient, method: str, path: str, body: Any
) -> None:
    for principal, scopes in (
        (
            Principal(BOB.id, "bob", "member", False, via="sa:x", credential_id="1"),
            ["service_accounts:write"],
        ),
        (
            Principal(ADMIN.id, "admin", "admin", True, via="sa:y", credential_id="2"),
            [ADMIN_SCOPE],
        ),
    ):
        response = client.request(
            method, path, json=body, headers=callers.headers(principal, scopes)
        )
        assert _refusal(response) == (403, "people_only")


@pytest.mark.parametrize("lifetime", [{"never_expires": True}, {"expires_in_days": 91}])
def test_a_members_account_expires_within_90_days(
    callers: Callers, client: TestClient, lifetime: dict[str, Any]
) -> None:
    response = client.post(
        "/auth/service-accounts",
        json={"name": "ci", "role": "member", **lifetime},
        headers=callers.headers(BOB),
    )

    assert _refusal(response) == (403, "service_account_lifetime")
    assert "expires within 90 days" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Ci", "role": "member"},
        {"name": "-ci", "role": "member"},
        {"name": "c" * 64, "role": "member"},
        {"name": "ci"},
        {"name": "ci", "role": "member", "scopes": [{"scope": "agents:run"}]},
        {"name": "ci", "role": "member", "never_expires": True, "expires_in_days": 30},
        {"name": "ci", "role": "member", "expires_in_days": None},
        {"name": "ci", "role": "member", "expires_in_days": 0},
        {"name": "ci", "role": "member", "expires_in_days": 3651},
    ],
)
def test_malformed_mints_are_422(
    callers: Callers, client: TestClient, body: dict[str, Any]
) -> None:
    response = client.post(
        "/auth/service-accounts", json=body, headers=callers.headers(ADMIN)
    )

    assert _refusal(response) == (422, "invalid_request")


def test_a_role_set_takes_only_a_role(callers: Callers, client: TestClient) -> None:
    response = client.patch(
        "/auth/service-accounts/ci",
        json={"role": "member", "scopes": ["agents:run"]},
        headers=callers.headers(BOB),
    )

    assert _refusal(response) == (422, "invalid_request")


def test_the_routes_need_the_service_account_scopes(
    callers: Callers, client: TestClient, roles: Authorization
) -> None:
    roles.set_role_scopes("role:viewer", ["agents:read"], name="viewer")
    viewer = Principal(uuid4(), "devuser", "viewer", False, credential_id=str(uuid4()))
    account = Principal(BOB.id, "bob", "member", False, via="sa:ci", credential_id="1")

    for method, path in (
        ("GET", "/auth/service-accounts"),
        ("POST", "/auth/service-accounts"),
        ("PATCH", "/auth/service-accounts/ci"),
    ):
        refused = client.request(method, path, json={}, headers=callers.headers(viewer))
        assert _refusal(refused) == (403, "insufficient_scope")
    listing = client.get(
        "/auth/service-accounts", headers=callers.headers(account, ["agents:run"])
    )
    assert listing.json()["detail"] == (
        "Insufficient permissions. Required scope(s): service_accounts:read"
    )


def test_the_view_reports_the_ixora_role() -> None:
    row = {
        "id": "sa-1",
        "name": "ci",
        "token_prefix": "agno_sa_ab",
        "scopes": ["agents:read"],
        "created_at": 1,
    }

    view = sa_router._view(row, "role:viewer", lambda _role: ["agents:read"])

    assert view.role == "role:viewer"
    assert view.clamped is False
