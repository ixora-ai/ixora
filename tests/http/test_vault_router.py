"""``/secrets`` and ``/vault/*``: admin only, write-only values, 503 without a key."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

import vault.router as router_mod
from auth.middleware import IxoraAuthMiddleware
from auth.principals import Principal
from vault.errors import VaultError, VaultUnavailable
from vault.service import SecretRef, VaultStatus

NOW = datetime(2026, 9, 23, tzinfo=UTC)


class _FakeVault:
    def __init__(self) -> None:
        self.secrets: dict[UUID, tuple[SecretRef, str]] = {}
        self.actors: list[str | None] = []
        self.rotate_error: VaultError | None = None

    def list(self, *, owner_id: UUID | None, kind: str | None = None) -> list:
        return [
            ref
            for ref, _ in self.secrets.values()
            if ref.owner_id == owner_id and kind in (None, ref.kind)
        ]

    def put(
        self,
        *,
        owner_id: UUID | None,
        kind: str,
        name: str,
        value: SecretStr,
        actor: str | None = None,
    ) -> SecretRef:
        existing = next(
            (r for r in self.list(owner_id=owner_id) if r.name == name), None
        )
        ref = SecretRef(
            existing.id if existing else uuid4(), owner_id, kind, name, {}, NOW, NOW
        )
        self.secrets[ref.id] = (ref, value.get_secret_value())
        self.actors.append(actor)
        return ref

    def delete(self, secret_id: UUID, *, actor: str | None = None) -> None:
        del self.secrets[secret_id]
        self.actors.append(actor)

    def status(self) -> VaultStatus:
        return VaultStatus("aaaa", ["aaaa", "bbbb"], {"bbbb": 1}, 1)

    def rotate(self, *, actor: str | None = None) -> int:
        if self.rotate_error:
            raise self.rotate_error
        self.actors.append(actor)
        return 1


class _AsMember:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {})["principal"] = Principal(
            id=uuid4(), name="bob", role="member"
        )
        await self.app(scope, receive, send)


@pytest.fixture
def fake() -> _FakeVault:
    return _FakeVault()


@pytest.fixture
def client(fake: _FakeVault, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = FastAPI()
    app.include_router(router_mod.vault_router)
    app.add_middleware(IxoraAuthMiddleware)  # the local admin
    return TestClient(app)


def test_put_list_delete_never_return_values(
    client: TestClient, fake: _FakeVault
) -> None:
    assert (
        client.put("/secrets/OPENAI_API_KEY", json={"value": "sk-1"}).status_code == 204
    )
    assert (
        client.put("/secrets/OPENAI_API_KEY", json={"value": "sk-2"}).status_code == 204
    )

    listed = client.get("/secrets")
    assert listed.status_code == 200
    assert listed.json() == [
        {
            "name": "OPENAI_API_KEY",
            "created_at": NOW.isoformat().replace("+00:00", "Z"),
            "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        }
    ]
    assert "sk-" not in listed.text
    assert [value for _, value in fake.secrets.values()] == ["sk-2"]

    assert client.delete("/secrets/OPENAI_API_KEY").status_code == 204
    missing = client.delete("/secrets/OPENAI_API_KEY")
    assert missing.status_code == 404
    assert missing.json() == {
        "detail": "No instance secret OPENAI_API_KEY",
        "error_id": "secret_not_found",
    }
    assert fake.actors == ["local", "local", "local"]


@pytest.mark.parametrize("name", ["lowercase", "IXORA_AUTH", "DB_PASS"])
def test_put_refuses_invalid_and_reserved_names(client: TestClient, name: str) -> None:
    response = client.put(f"/secrets/{name}", json={"value": "x"})
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_secret_name"


def test_put_refuses_an_empty_value(client: TestClient) -> None:
    assert client.put("/secrets/OPENAI_API_KEY", json={"value": ""}).status_code == 422


def test_status_and_rotate(client: TestClient, fake: _FakeVault) -> None:
    assert client.get("/vault/status").json() == {
        "active_key_id": "aaaa",
        "key_ids": ["aaaa", "bbbb"],
        "rows_by_key_id": {"bbbb": 1},
        "secrets": 1,
    }
    assert client.post("/vault/rotate").json() == {"rotated": 1}

    fake.rotate_error = VaultError("Rotation stopped: secret x failed to decrypt")
    response = client.post("/vault/rotate")
    assert response.status_code == 409
    assert response.json()["error_id"] == "rotation_failed"
    assert "Rotation stopped" in response.json()["detail"]


def test_missing_key_file_is_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _unavailable() -> None:
        raise VaultUnavailable("Vault key file /data/ixora-vault.key not found")

    monkeypatch.setattr(router_mod, "get_vault", _unavailable)
    response = client.get("/secrets")
    assert response.status_code == 503
    assert response.json() == {
        "detail": "Vault key file /data/ixora-vault.key not found",
        "error_id": "vault_unavailable",
    }


def test_members_are_refused(fake: _FakeVault, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = FastAPI()
    app.include_router(router_mod.vault_router)
    app.add_middleware(_AsMember)
    client = TestClient(app)

    for method, path in (
        ("GET", "/secrets"),
        ("PUT", "/secrets/OPENAI_API_KEY"),
        ("GET", "/vault/status"),
        ("POST", "/vault/rotate"),
    ):
        response = client.request(method, path, json={"value": "x"})
        assert response.status_code == 403
        assert response.json()["error_id"] == "admin_required"
    assert fake.secrets == {}


def test_no_principal_is_401(fake: _FakeVault, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = FastAPI()
    app.include_router(router_mod.vault_router)
    response = TestClient(app).get("/secrets")
    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"
