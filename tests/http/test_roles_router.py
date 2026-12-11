"""``/auth/roles`` behind agno's AuthMiddleware and the caller middleware.

agno's role store is on SQLite (the ``roles`` fixture); the holder counts,
which need Postgres, are a stand-in. Every write's refusals that come before
the database are checked here with the database unreachable;
``tests/integration/test_roles_api.py`` runs the writes, their guards and the
resync on Postgres.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from agno.os.authz import Authorization
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth.roles_router as roles_router
from auth.principals import Principal, get_principal_service
from auth.roles import TEMPLATES
from auth.scopes import ADMIN_ONLY_SCOPES, ADMIN_SCOPE
from tests.http.conftest import Callers

ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))


@pytest.fixture
def app(
    callers: Callers, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> FastAPI:
    roles.set_role_scopes("role:ops", ["agents:read", "connections:read"], name="ops")
    roles.set_role_scopes("role:wide", ["approvals:delete"], name="wide")
    roles.set_role_scopes("role:reader", ["agents:read"], name="reader")
    monkeypatch.setattr(
        roles_router,
        "_holders",
        lambda: ({"admin": ["admin"], "member": ["bob", "carol"]}, {"ops": ["ci"]}),
    )

    def unreachable() -> Any:
        raise AssertionError("the database was reached")

    monkeypatch.setattr(roles_router, "get_engine", unreachable)
    app = FastAPI()
    app.include_router(roles_router.roles_router)
    app.dependency_overrides[get_principal_service] = lambda: callers.store
    return app


@pytest.fixture
def client(callers: Callers, app: FastAPI) -> TestClient:
    return TestClient(callers.app(app))


def _as(
    callers: Callers, principal: Principal, scopes: list[str] | None = None
) -> dict[str, str]:
    return callers.headers(principal, scopes)


def _account(callers: Callers, scopes: list[str], role: str | None) -> dict[str, str]:
    """bob's service account ``ci`` storing ``scopes`` and holding ``role``."""
    account = Principal(
        BOB.id, "bob", "member", False, via="sa:ci", credential_id="sa-ci"
    )
    headers = callers.headers(account, scopes)
    callers.store.accounts["ci"] = replace(
        callers.store.accounts["ci"], account_role=role
    )
    return headers


def test_a_member_lists_the_roles_they_may_grant(
    callers: Callers, client: TestClient
) -> None:
    listed = client.get("/auth/roles", headers=_as(callers, BOB)).json()

    assert [r["name"] for r in listed] == ["member", "ops", "reader"]
    assert {(r["users"], r["service_accounts"], r["grantable"]) for r in listed} == {
        (None, None, True)
    }
    member = listed[0]
    assert member == {
        "name": "member",
        "description": None,  # the fixture's store sets none
        "builtin": True,
        "locked": False,
        "default": True,
        "privileged": True,
        "scopes": TEMPLATES["member"].scopes,
        "users": None,
        "service_accounts": None,
        "grantable": True,
    }


def test_an_admin_lists_every_role_with_its_holders(
    callers: Callers, client: TestClient
) -> None:
    listed = client.get("/auth/roles", headers=_as(callers, ADMIN)).json()

    assert [(r["name"], r["users"], r["service_accounts"]) for r in listed] == [
        ("admin", 1, 0),
        ("member", 2, 0),
        ("scheduler", 0, 0),
        ("ops", 0, 1),
        ("reader", 0, 0),
        ("wide", 0, 0),
    ]
    admin = listed[0]
    assert (admin["locked"], admin["builtin"], admin["privileged"]) == (
        True,
        True,
        True,
    )
    assert admin["scopes"] == TEMPLATES["admin"].scopes
    # Only the scheduler's own account holds the scheduler role.
    assert [r["name"] for r in listed if not r["grantable"]] == ["scheduler"]
    assert [r["name"] for r in listed if r["default"]] == ["member"]


def test_an_account_sees_its_owners_role_its_own_and_what_it_could_grant(
    callers: Callers, client: TestClient
) -> None:
    """Grantable is measured on the account's stored scopes."""
    headers = _account(callers, ["agents:read"], "ops")

    listed = client.get("/auth/roles", headers=headers).json()

    assert [(r["name"], r["grantable"]) for r in listed] == [
        ("member", False),  # its owner's
        ("ops", False),  # its own
        ("reader", True),
    ]


def test_one_role_is_404_when_unknown_or_hidden(
    callers: Callers, client: TestClient
) -> None:
    bob = _as(callers, BOB)

    assert client.get("/auth/roles/ops", headers=bob).json()["name"] == "ops"
    for name in ("ghost", "admin", "wide"):
        response = client.get(f"/auth/roles/{name}", headers=bob)
        assert (response.status_code, response.json()["error_id"]) == (
            404,
            "role_not_found",
        )
    assert response.json()["detail"] == (
        "No role 'wide'. List roles with `ixora roles list`."
    )
    admin = _as(callers, ADMIN)
    assert client.get("/auth/roles/wide", headers=admin).json()["users"] == 0


_WRITES = [
    ("POST", "/auth/roles", {"name": "mine", "scopes": ["agents:read"]}),
    ("PATCH", "/auth/roles/ops", {"scopes": ["agents:read"]}),
    ("DELETE", "/auth/roles/ops", None),
    ("POST", "/auth/roles/member:reset", None),
]


@pytest.mark.parametrize(("method", "path", "body"), _WRITES)
def test_a_member_writes_no_role(
    callers: Callers, client: TestClient, method: str, path: str, body: Any
) -> None:
    response = client.request(method, path, json=body, headers=_as(callers, BOB))

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )


@pytest.mark.parametrize(("method", "path", "body"), _WRITES)
def test_an_admin_service_account_writes_no_role(
    callers: Callers, client: TestClient, method: str, path: str, body: Any
) -> None:
    account = Principal(
        ADMIN.id, "admin", "admin", True, via="sa:ops-bot", credential_id="sa-1"
    )

    response = client.request(
        method, path, json=body, headers=_as(callers, account, [ADMIN_SCOPE])
    )

    assert (response.status_code, response.json()["error_id"]) == (403, "people_only")
    assert response.json()["detail"] == "Only people manage roles"


@pytest.mark.parametrize(
    ("method", "path", "body", "status", "error_id"),
    [
        *[
            (
                "POST",
                "/auth/roles",
                {"name": name, "scopes": ["agents:read"]},
                400,
                "invalid_role_name",
            )
            for name in ("admin", "member", "Ops", "9ops", "o" * 33, "")
        ],
        (
            "POST",
            "/auth/roles",
            {"name": "x", "scopes": ["nope:read"]},
            400,
            "invalid_scope",
        ),
        ("POST", "/auth/roles", {"name": "x", "scopes": []}, 400, "invalid_scope"),
        *[
            (
                "POST",
                "/auth/roles",
                {"name": "x", "scopes": [scope]},
                400,
                "scope_reserved",
            )
            for scope in ADMIN_ONLY_SCOPES
        ],
        (
            "PATCH",
            "/auth/roles/ops",
            {"scopes": ["vault:write"]},
            400,
            "scope_reserved",
        ),
        ("PATCH", "/auth/roles/admin", {"description": "x"}, 409, "role_locked"),
        ("PATCH", "/auth/roles/admin", {"scopes": ["agents:read"]}, 409, "role_locked"),
        ("DELETE", "/auth/roles/admin", None, 409, "role_locked"),
        ("POST", "/auth/roles/ops:reset", None, 409, "role_not_builtin"),
        ("PATCH", "/auth/roles/ops", {}, 422, "invalid_request"),
        ("PATCH", "/auth/roles/ops", {"default": False}, 422, "invalid_request"),
        ("PATCH", "/auth/roles/ops", {"name": "x"}, 422, "invalid_request"),
        ("POST", "/auth/roles", {"name": "x"}, 422, "invalid_request"),
        (
            "POST",
            "/auth/roles",
            {"name": "x", "scopes": ["agents:read"], "default": True},
            422,
            "invalid_request",
        ),
    ],
)
def test_role_writes_refuse_before_the_database(
    callers: Callers,
    client: TestClient,
    method: str,
    path: str,
    body: Any,
    status: int,
    error_id: str,
) -> None:
    response = client.request(method, path, json=body, headers=_as(callers, ADMIN))

    assert (response.status_code, response.json()["error_id"]) == (status, error_id)


def test_refusal_details_say_what_to_do(callers: Callers, client: TestClient) -> None:
    admin = _as(callers, ADMIN)

    name = client.post(
        "/auth/roles",
        json={"name": "member", "scopes": ["agents:read"]},
        headers=admin,
    )
    reserved = client.post(
        "/auth/roles",
        json={"name": "x", "scopes": ["users:write", "agents:read"]},
        headers=admin,
    )
    locked = client.delete("/auth/roles/admin", headers=admin)

    assert (
        "restore a deleted member with `ixora roles reset member`"
        in (name.json()["detail"])
    )
    assert reserved.json()["detail"].startswith("users:write belong to the admin role")
    assert locked.json()["detail"] == (
        "The admin role is built in and locked: it cannot be edited or deleted."
    )
