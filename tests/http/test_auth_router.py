"""``/auth`` routes behind the real middleware, over an in-memory principal store.

Admin-only minting and listing, members revoking only their own tokens, the
token shown once, and request validation.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth.middleware as middleware
import auth.router as router_mod
from auth.principals import (
    IssuedToken,
    Principal,
    Role,
    TokenInfo,
    generate_token,
    get_principal_service,
)
from auth.router import auth_router

NOW = datetime(2026, 9, 23, tzinfo=UTC)


class FakePrincipals:
    def __init__(self) -> None:
        self.roles: dict[str, Role] = {}
        self.tokens: dict[str, TokenInfo] = {}  # plaintext -> info
        self.issued_by: list[str | None] = []

    def issue_token(
        self,
        name: str,
        *,
        role: str | None = None,
        label: str = "cli",
        expires_in_days: int | None = 90,
        created_by: Principal | None = None,
    ) -> IssuedToken:
        current = self.roles.setdefault(name, cast(Role, role or "member"))
        if role is not None and role != current:
            raise ValueError(f"User {name!r} exists with role {current}, not {role}")
        token = generate_token()
        expires_at = (
            None if expires_in_days is None else NOW + timedelta(days=expires_in_days)
        )
        info = TokenInfo(
            uuid4(), name, current, label, token[:12], NOW, expires_at, None, None
        )
        self.tokens[token] = info
        self.issued_by.append(None if created_by is None else created_by.name)
        return IssuedToken(token, info.id, name, info.role, info.prefix, expires_at)

    def authenticate(self, token: str) -> Principal | None:
        info = self.tokens.get(token)
        if info is None or info.revoked_at is not None:
            return None
        return Principal(uuid4(), info.user, info.role, token_id=info.id)

    def get(self, name: str) -> Principal | None:
        return None

    def list_tokens(self, *, principal_name: str | None = None) -> list[TokenInfo]:
        return [t for t in self.tokens.values() if principal_name in (None, t.user)]

    def revoke_token(self, token_id: UUID) -> bool:
        for token, info in self.tokens.items():
            if info.id == token_id:
                self.tokens[token] = replace(info, revoked_at=info.revoked_at or NOW)
                return True
        return False


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakePrincipals:
    principals = FakePrincipals()
    monkeypatch.setattr(middleware, "get_principal_service", lambda: principals)
    return principals


class FakeConnections:
    """``default`` by owner name: the name of each owner's default connection."""

    def __init__(self) -> None:
        self.defaults: dict[str, str] = {}

    def default(self, owner: Principal) -> Any:
        name = self.defaults.get(owner.name)
        return None if name is None else SimpleNamespace(name=name)


@pytest.fixture
def connections(monkeypatch: pytest.MonkeyPatch) -> FakeConnections:
    fake = FakeConnections()
    monkeypatch.setattr(router_mod, "get_connections_service", lambda: fake)
    return fake


@pytest.fixture
def client(fake: FakePrincipals, connections: FakeConnections) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(auth_router)
    app.add_middleware(middleware.IxoraAuthMiddleware)
    app.dependency_overrides[get_principal_service] = lambda: fake
    yield TestClient(app)


@pytest.fixture
def admin(fake: FakePrincipals) -> dict[str, str]:
    return _bearer(fake.issue_token("root", role="admin").token)


@pytest.fixture
def member(fake: FakePrincipals) -> dict[str, str]:
    return _bearer(fake.issue_token("bob").token)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def test_me_shows_the_presented_token(
    client: TestClient, fake: FakePrincipals, member: dict[str, str]
) -> None:
    info = next(iter(fake.tokens.values()))

    response = client.get("/auth/me", headers=member)

    assert response.status_code == 200
    assert response.json() == {
        "name": "bob",
        "role": "member",
        "token": {
            "id": str(info.id),
            "label": "cli",
            "prefix": info.prefix,
            "expires_at": _iso(NOW + timedelta(days=90)),
        },
        "default_connection": None,
    }


def test_me_names_the_callers_default_connection(
    client: TestClient, connections: FakeConnections, member: dict[str, str]
) -> None:
    connections.defaults["bob"] = "bob@acmedev"
    response = client.get("/auth/me", headers=member)
    assert response.json()["default_connection"] == "bob@acmedev"


def test_me_in_none_mode_is_the_local_admin(
    monkeypatch: pytest.MonkeyPatch, client: TestClient
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")

    response = client.get("/auth/me")

    assert response.json() == {
        "name": "local",
        "role": "admin",
        "token": None,
        "default_connection": None,
    }


def test_me_needs_a_token(client: TestClient) -> None:
    response = client.get("/auth/me")

    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"


def test_admin_mints_a_token_shown_once(
    client: TestClient, fake: FakePrincipals, admin: dict[str, str]
) -> None:
    response = client.post(
        "/auth/tokens",
        json={"user": "ci-bot", "label": "github actions", "expires_in_days": 30},
        headers=admin,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["user"] == "ci-bot"
    assert body["role"] == "member"
    assert body["prefix"] == body["token"][:12]
    assert body["expires_at"] == _iso(NOW + timedelta(days=30))
    assert fake.issued_by[-1] == "root"

    # The new token works, and no later response carries it again.
    assert client.get("/auth/me", headers=_bearer(body["token"])).json()["name"] == (
        "ci-bot"
    )
    listed = client.get("/auth/tokens", headers=admin)
    assert body["token"] not in listed.text
    assert "hash" not in listed.text


def test_expiry_defaults_to_90_days_and_null_never_expires(
    client: TestClient, admin: dict[str, str]
) -> None:
    default = client.post("/auth/tokens", json={"user": "a"}, headers=admin).json()
    never = client.post(
        "/auth/tokens", json={"user": "b", "expires_in_days": None}, headers=admin
    ).json()

    assert default["expires_at"] == _iso(NOW + timedelta(days=90))
    assert never["expires_at"] is None


def test_role_conflict_is_409(client: TestClient, admin: dict[str, str]) -> None:
    response = client.post(
        "/auth/tokens", json={"user": "root", "role": "member"}, headers=admin
    )

    assert response.status_code == 409
    assert response.json()["error_id"] == "principal_conflict"
    assert "exists with role admin" in response.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"user": "Bob"},
        {"user": "local"},
        {"user": "__scheduler__"},
        {"user": "bob", "role": "owner"},
        {"user": "bob", "expires_in_days": 0},
        {"user": "bob", "label": ""},
        {"user": "bob", "scopes": ["admin"]},
    ],
)
def test_invalid_requests_are_422(
    client: TestClient, admin: dict[str, str], body: dict[str, Any]
) -> None:
    response = client.post("/auth/tokens", json=body, headers=admin)

    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert isinstance(response.json()["detail"], str)


def test_list_filters_by_user(
    client: TestClient, admin: dict[str, str], member: dict[str, str]
) -> None:
    everyone = client.get("/auth/tokens", headers=admin).json()
    bob = client.get("/auth/tokens", params={"user": "bob"}, headers=admin).json()

    assert {t["user"] for t in everyone} == {"root", "bob"}
    assert [t["user"] for t in bob] == ["bob"]
    assert set(bob[0]) == {
        "id",
        "user",
        "role",
        "label",
        "prefix",
        "created_at",
        "expires_at",
        "last_used_at",
        "revoked_at",
    }


def test_members_cannot_mint_or_list(
    client: TestClient, member: dict[str, str]
) -> None:
    assert (
        client.post("/auth/tokens", json={"user": "eve"}, headers=member).status_code
        == 403
    )
    response = client.get("/auth/tokens", headers=member)
    assert response.status_code == 403
    assert response.json() == {
        "detail": "Admin role required",
        "error_id": "admin_required",
    }


def test_member_revokes_only_its_own_tokens(
    client: TestClient, fake: FakePrincipals, member: dict[str, str]
) -> None:
    other = fake.issue_token("carol")
    own = fake.list_tokens(principal_name="bob")[0]

    assert client.delete(f"/auth/tokens/{other.id}", headers=member).status_code == 404
    assert fake.list_tokens(principal_name="carol")[0].revoked_at is None

    assert client.delete(f"/auth/tokens/{own.id}", headers=member).status_code == 204
    # The revoked token no longer authenticates.
    assert client.get("/auth/me", headers=member).status_code == 401


def test_admin_revokes_any_token(
    client: TestClient, fake: FakePrincipals, admin: dict[str, str]
) -> None:
    other = fake.issue_token("carol")

    assert client.delete(f"/auth/tokens/{other.id}", headers=admin).status_code == 204
    assert client.delete(f"/auth/tokens/{other.id}", headers=admin).status_code == 204
    response = client.delete(f"/auth/tokens/{uuid4()}", headers=admin)
    assert response.status_code == 404
    assert response.json()["error_id"] == "token_not_found"
