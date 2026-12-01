"""``/secrets`` and ``/vault/*``: write-only values, 503 without a key, and
the caller (and what acts for them) in the audit.

Requests authenticate as in token mode (the ``callers`` fixture), so the
caller middleware's scope map applies: ``vault:*``, held by admins and by
service accounts granted it."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

import vault.router as router_mod
from auth.principals import Principal
from tests.http.conftest import Callers
from vault.errors import VaultError, VaultUnavailable
from vault.service import SecretRef, VaultStatus

NOW = datetime(2026, 9, 23, tzinfo=UTC)


class _FakeVault:
    def __init__(self) -> None:
        self.secrets: dict[UUID, tuple[SecretRef, str]] = {}
        self.actors: list[tuple[str | None, str | None]] = []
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
        via: str | None = None,
    ) -> SecretRef:
        existing = next(
            (r for r in self.list(owner_id=owner_id) if r.name == name), None
        )
        ref = SecretRef(
            existing.id if existing else uuid4(), owner_id, kind, name, {}, NOW, NOW
        )
        self.secrets[ref.id] = (ref, value.get_secret_value())
        self.actors.append((actor, via))
        return ref

    def delete(
        self, secret_id: UUID, *, actor: str | None = None, via: str | None = None
    ) -> None:
        del self.secrets[secret_id]
        self.actors.append((actor, via))

    def status(self) -> VaultStatus:
        return VaultStatus("aaaa", ["aaaa", "bbbb"], {"bbbb": 1}, 1)

    def rotate(self, *, actor: str | None = None, via: str | None = None) -> int:
        if self.rotate_error:
            raise self.rotate_error
        self.actors.append((actor, via))
        return 1


@pytest.fixture
def fake() -> _FakeVault:
    return _FakeVault()


ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
VAULT_SCOPES = ["vault:read", "vault:write", "vault:delete"]


def _client(
    callers: Callers, principal: Principal, scopes: list[str] | None = None
) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.vault_router)
    return callers.client(app, principal, scopes)


@pytest.fixture
def client(
    fake: _FakeVault, monkeypatch: pytest.MonkeyPatch, callers: Callers
) -> TestClient:
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    return _client(callers, ADMIN)


def test_put_list_delete_never_return_values(
    client: TestClient, fake: _FakeVault
) -> None:
    assert (
        client.put("/secrets/PARALLEL_API_KEY", json={"value": "sk-1"}).status_code
        == 204
    )
    assert (
        client.put("/secrets/PARALLEL_API_KEY", json={"value": "sk-2"}).status_code
        == 204
    )

    listed = client.get("/secrets")
    assert listed.status_code == 200
    assert listed.json() == [
        {
            "name": "PARALLEL_API_KEY",
            "created_at": NOW.isoformat().replace("+00:00", "Z"),
            "updated_at": NOW.isoformat().replace("+00:00", "Z"),
        }
    ]
    assert "sk-" not in listed.text
    assert [value for _, value in fake.secrets.values()] == ["sk-2"]

    assert client.delete("/secrets/PARALLEL_API_KEY").status_code == 204
    missing = client.delete("/secrets/PARALLEL_API_KEY")
    assert missing.status_code == 404
    assert missing.json() == {
        "detail": "No instance secret PARALLEL_API_KEY",
        "error_id": "secret_not_found",
    }
    assert fake.actors == [("admin", None)] * 3


@pytest.mark.parametrize(
    "name",
    ["lowercase", "IXORA_AUTH", "DB_PASS", "PGHOSTADDR", "PGSSLMODE", "SSLKEYLOGFILE"],
)
def test_put_refuses_invalid_and_reserved_names(client: TestClient, name: str) -> None:
    response = client.put(f"/secrets/{name}", json={"value": "x"})
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_secret_name"


@pytest.mark.parametrize(
    ("name", "provider"),
    [("ANTHROPIC_API_KEY", "anthropic"), ("DEEPSEEK_API_KEY", "deepseek")],
)
def test_put_refuses_a_model_provider_setting_with_the_hint(
    client: TestClient, name: str, provider: str
) -> None:
    response = client.put(f"/secrets/{name}", json={"value": "sk-provider"})

    assert response.status_code == 422
    assert response.json() == {
        "detail": f"{name} is a model provider setting and cannot be an "
        "instance secret. Add the provider with: ixora models providers add "
        f"{provider}",
        "error_id": "invalid_secret_name",
    }


def test_put_refuses_an_empty_value(client: TestClient) -> None:
    assert (
        client.put("/secrets/PARALLEL_API_KEY", json={"value": ""}).status_code == 422
    )


def test_put_refuses_a_value_the_environment_cannot_hold(
    client: TestClient, fake: _FakeVault
) -> None:
    # The boot exports the value with os.environ, which refuses a NUL byte.
    response = client.put("/secrets/PARALLEL_API_KEY", json={"value": "sk-\u0000x"})

    assert response.status_code == 422
    assert response.json() == {
        "detail": "The value must not contain a NUL character (\\u0000).",
        "error_id": "invalid_secret_value",
    }
    assert fake.secrets == {}


def test_status_and_rotate(client: TestClient, fake: _FakeVault) -> None:
    assert client.get("/vault/status").json() == {
        "active_key_id": "aaaa",
        "key_ids": ["aaaa", "bbbb"],
        "rows_by_key_id": {"bbbb": 1},
        "secrets": 1,
    }
    assert client.post("/vault/rotate").json() == {"rotated": 1}
    assert fake.actors == [("admin", None)]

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


def test_the_audit_names_the_person_and_what_acts_for_them(
    fake: _FakeVault, monkeypatch: pytest.MonkeyPatch, callers: Callers
) -> None:
    """An admin's service account holding ``vault:*`` acts for the admin."""
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    deploy_bot = Principal(
        ADMIN.id,
        "admin",
        "admin",
        False,
        via="sa:deploy-bot",
        credential_id=str(uuid4()),
    )
    client = _client(callers, deploy_bot, VAULT_SCOPES)

    assert (
        client.put("/secrets/PARALLEL_API_KEY", json={"value": "x"}).status_code == 204
    )
    assert client.post("/vault/rotate").json() == {"rotated": 1}
    assert client.delete("/secrets/PARALLEL_API_KEY").status_code == 204
    assert fake.actors == [("admin", "sa:deploy-bot")] * 3


@pytest.mark.parametrize(
    ("principal", "scopes"),
    [
        (BOB, None),
        # An admin's service account granted something other than vault:*.
        (
            Principal(
                ADMIN.id,
                "admin",
                "admin",
                False,
                via="sa:reader",
                credential_id=str(uuid4()),
            ),
            ["connections:read"],
        ),
    ],
)
def test_only_vault_scopes_reach_the_vault(
    fake: _FakeVault,
    monkeypatch: pytest.MonkeyPatch,
    callers: Callers,
    principal: Principal,
    scopes: list[str] | None,
) -> None:
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    client = _client(callers, principal, scopes)

    for method, path in [
        ("GET", "/secrets"),
        ("GET", "/vault/status"),
        ("PUT", "/secrets/PARALLEL_API_KEY"),
        ("POST", "/vault/rotate"),
        ("DELETE", "/secrets/PARALLEL_API_KEY"),
    ]:
        response = client.request(method, path, json={"value": "x"})
        assert response.status_code == 403, (method, path)
        assert response.json()["error_id"] == "insufficient_scope"
    assert fake.actors == []


def test_no_principal_is_401(fake: _FakeVault, monkeypatch: pytest.MonkeyPatch) -> None:
    """The handler alone, with no auth middleware in front of it."""
    monkeypatch.setattr(router_mod, "get_vault", lambda: fake)
    app = FastAPI()
    app.include_router(router_mod.vault_router)
    response = TestClient(app).get("/secrets")
    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"
