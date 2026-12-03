"""``/model-providers`` routes: status codes, bodies, refusals, and that a key
never comes back. The service is faked; each request authenticates as an
admin in token mode (the ``callers`` fixture)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

import providers.router as router_mod
from auth.principals import Principal
from providers.errors import (
    InvalidProvider,
    ProviderAuthFailed,
    ProviderFromEnvironment,
    ProviderInUse,
    ProviderKeyRequired,
    ProviderNameReserved,
    ProviderNameTaken,
    ProviderNotFound,
    ProviderUnreachable,
)
from providers.service import ModelProvider, ProviderResult
from tests.http.conftest import Callers
from toolkits.ssrf import UrlRefused
from vault import VaultError, VaultUnavailable

NOW = datetime(2026, 9, 24, 18, 2, 11, tzinfo=UTC)
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
KEY = "sk-vllm-lab-secret-key"

VLLM = ModelProvider(
    id=uuid4(),
    name="vllm-lab",
    kind="openai-compatible",
    source="api",
    active=True,
    base_url="https://vllm.lab.example.com/v1",
    has_key=True,
    credential_version=2,
    added_by="admin",
    created_at=NOW,
    updated_at=NOW,
    last_checked_at=None,
)
ANTHROPIC_ENV = ModelProvider(
    id=None,
    name="anthropic",
    kind="anthropic",
    source="environment",
    active=True,
    base_url=None,
    has_key=True,
    credential_version=None,
    added_by=None,
    created_at=None,
    updated_at=None,
    last_checked_at=None,
)
RESULT = ProviderResult(
    **vars(VLLM), served_models=["meta-llama/Llama-3.1-8B"], warning=None
)


@dataclass
class FakeService:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(
        default_factory=list
    )
    error: Exception | None = None

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((method, args, kwargs))
        if self.error is not None:
            raise self.error

    def list(self) -> list[ModelProvider]:
        self._record("list")
        return [ANTHROPIC_ENV, VLLM]

    def add(self, principal: Principal, name: str, **kwargs: Any) -> ProviderResult:
        self._record("add", principal.name, name, **kwargs)
        return RESULT

    def update(self, principal: Principal, name: str, **kwargs: Any) -> ProviderResult:
        self._record("update", principal.name, name, **kwargs)
        return replace(RESULT, credential_version=3)

    def check(self, principal: Principal, name: str) -> ProviderResult:
        self._record("check", principal.name, name)
        return replace(RESULT, last_checked_at=NOW)

    def remove(self, principal: Principal, name: str) -> None:
        self._record("remove", principal.name, name)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    monkeypatch.setattr(router_mod, "get_providers_service", lambda: service)
    return service


@pytest.fixture
def client(callers: Callers) -> TestClient:
    app = FastAPI()
    app.include_router(router_mod.providers_router)
    return callers.client(app, ADMIN)


def _requests() -> list[Callable[[TestClient], Any]]:
    return [
        lambda c: c.get("/model-providers"),
        lambda c: c.post(
            "/model-providers",
            json={"name": "vllm-lab", "base_url": RESULT.base_url, "api_key": KEY},
        ),
        lambda c: c.patch("/model-providers/vllm-lab", json={"api_key": KEY}),
        lambda c: c.post("/model-providers/vllm-lab/check"),
        lambda c: c.delete("/model-providers/vllm-lab"),
    ]


# --------------------------------------------------------------------------
# success paths
# --------------------------------------------------------------------------


def test_list(client: TestClient, fake: FakeService) -> None:
    response = client.get("/model-providers")

    assert response.status_code == 200
    env, stored = response.json()
    assert env == {
        "id": None,
        "name": "anthropic",
        "kind": "anthropic",
        "source": "environment",
        "active": True,
        "base_url": None,
        "has_key": True,
        "credential_version": None,
        "added_by": None,
        "created_at": None,
        "updated_at": None,
        "last_checked_at": None,
    }
    assert stored == {
        "id": str(VLLM.id),
        "name": "vllm-lab",
        "kind": "openai-compatible",
        "source": "api",
        "active": True,
        "base_url": "https://vllm.lab.example.com/v1",
        "has_key": True,
        "credential_version": 2,
        "added_by": "admin",
        "created_at": "2026-09-24T18:02:11Z",
        "updated_at": "2026-09-24T18:02:11Z",
        "last_checked_at": None,
    }


def test_supported_lists_the_custom_providers(client: TestClient) -> None:
    response = client.get("/model-providers/supported")

    assert response.status_code == 200
    body = response.json()
    assert [p["name"] for p in body] == sorted(p["name"] for p in body)
    assert {p["kind"] for p in body} == {"custom"}
    assert next(p for p in body if p["name"] == "deepseek") == {
        "name": "deepseek",
        "kind": "custom",
        "key_variable": "DEEPSEEK_API_KEY",
        "checks_key": True,
        "base_url": "https://api.deepseek.com",
    }
    assert next(p for p in body if p["name"] == "vercel")["key_variable"] == (
        "V0_API_KEY"
    )


def test_add(client: TestClient, fake: FakeService) -> None:
    response = client.post(
        "/model-providers",
        json={"name": "vllm-lab", "base_url": RESULT.base_url, "api_key": KEY},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["served_models"] == ["meta-llama/Llama-3.1-8B"]
    assert body["warning"] is None
    ((method, args, kwargs),) = fake.calls
    assert (method, args) == ("add", ("admin", "vllm-lab"))
    assert kwargs["base_url"] == RESULT.base_url
    assert isinstance(kwargs["api_key"], SecretStr)
    assert kwargs["api_key"].get_secret_value() == KEY


def test_add_without_a_key(client: TestClient, fake: FakeService) -> None:
    response = client.post(
        "/model-providers", json={"name": "vllm-lab", "base_url": RESULT.base_url}
    )

    assert response.status_code == 201
    assert fake.calls[0][2]["api_key"] is None


def test_update(client: TestClient, fake: FakeService) -> None:
    response = client.patch("/model-providers/vllm-lab", json={"api_key": KEY})

    assert response.status_code == 200
    assert response.json()["credential_version"] == 3
    assert fake.calls[0][:2] == ("update", ("admin", "vllm-lab"))
    assert fake.calls[0][2]["base_url"] is None


def test_check(client: TestClient, fake: FakeService) -> None:
    response = client.post("/model-providers/vllm-lab/check")

    assert response.status_code == 200
    assert response.json()["last_checked_at"] == "2026-09-24T18:02:11Z"
    assert fake.calls == [("check", ("admin", "vllm-lab"), {})]


def test_remove(client: TestClient, fake: FakeService) -> None:
    response = client.delete("/model-providers/vllm-lab")

    assert (response.status_code, response.content) == (204, b"")
    assert fake.calls == [("remove", ("admin", "vllm-lab"), {})]


@pytest.mark.parametrize("request_", _requests())
def test_no_response_carries_the_key(
    client: TestClient, fake: FakeService, request_: Callable[[TestClient], Any]
) -> None:
    assert KEY not in request_(client).text


# --------------------------------------------------------------------------
# refusals
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"name": "vllm-lab", "url": "https://x"},  # unknown field
        {"name": "vllm-lab", "api_key": ""},  # empty key
        {"base_url": "https://x"},  # no name
    ],
)
def test_the_wrong_shape_is_invalid_request(
    client: TestClient, fake: FakeService, body: dict[str, Any]
) -> None:
    response = client.post("/model-providers", json=body)

    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert fake.calls == []


def test_an_unknown_update_field_is_invalid_request(
    client: TestClient, fake: FakeService
) -> None:
    response = client.patch("/model-providers/vllm-lab", json={"name": "other"})

    assert (response.status_code, response.json()["error_id"]) == (
        422,
        "invalid_request",
    )


@pytest.mark.parametrize(
    ("error", "status", "error_id", "extra"),
    [
        (InvalidProvider("Not a provider name"), 422, "invalid_provider", {}),
        (ProviderNotFound("No model provider"), 404, "provider_not_found", {}),
        (ProviderNameReserved("'ollama' is"), 409, "provider_name_reserved", {}),
        (ProviderFromEnvironment("set in"), 409, "provider_from_environment", {}),
        (ProviderNameTaken("already exists"), 409, "provider_name_taken", {}),
        (
            ProviderInUse(
                "vllm-lab", [("vllm-lab:x", "api"), ("vllm-lab:y", "environment")]
            ),
            409,
            "provider_in_use",
            {
                "models": [
                    {"model": "vllm-lab:x", "source": "api"},
                    {"model": "vllm-lab:y", "source": "environment"},
                ]
            },
        ),
        (
            UrlRefused("resolves to a link-local address"),
            400,
            "provider_url_refused",
            {},
        ),
        (ProviderKeyRequired("needs its API key"), 400, "provider_key_required", {}),
        (
            ProviderAuthFailed(
                "answered HTTP 401",
                upstream_status=401,
                upstream_error="invalid_api_key",
            ),
            400,
            "provider_auth_failed",
            {"upstream_status": 401, "upstream_error": "invalid_api_key"},
        ),
        (
            ProviderUnreachable("Could not reach", upstream_status=None),
            400,
            "provider_unreachable",
            {"upstream_status": None},
        ),
        (VaultError("failed to decrypt"), 409, "credential_unreadable", {}),
        (VaultUnavailable("no key file"), 503, "vault_unavailable", {}),
    ],
)
@pytest.mark.parametrize("request_", _requests())
def test_refusals(
    client: TestClient,
    fake: FakeService,
    request_: Callable[[TestClient], Any],
    error: Exception,
    status: int,
    error_id: str,
    extra: dict[str, Any],
) -> None:
    fake.error = error

    response = request_(client)

    assert response.status_code == status
    assert response.json() == {"detail": str(error), "error_id": error_id, **extra}
    assert KEY not in response.text
