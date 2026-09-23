"""``/connections`` routes: status codes, refusal bodies, and what reaches the service.

The service and bindings are fakes; a tiny middleware stands in for auth and
sets the caller the way ``IxoraAuthMiddleware`` does.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

import connections.router as router_mod
import runtime.bindings
from auth.principals import Principal
from connections.service import (
    CertificateInfo,
    CertificateMismatch,
    Connection,
    ConnectionInUse,
    ConnectionNameTaken,
    ConnectionNotFound,
    ConnectionNotOwned,
    InvalidConnection,
    SignOnFailed,
)
from vault import VaultError, VaultUnavailable

NOW = datetime(2026, 9, 23, tzinfo=UTC)
PIN = "sha256:" + "ab" * 32
ADAM = Principal(id=uuid4(), name="adam", role="member")
ROOT = Principal(id=uuid4(), name="root", role="admin")


def _connection(name: str = "ohinspect@acmedev", owner: str = "adam") -> Connection:
    return Connection(
        id=uuid4(),
        owner=owner,
        name=name,
        host="acmedev.example.com",
        port=8076,
        user="OHINSPECT",
        system_name="ACMEDEV",
        release="7.5",
        special_authorities=["*JOBCTL"],
        group_profile=None,
        options={"access": "read call"},
        tls_fingerprint=PIN,
        credential_version=1,
        created_at=NOW,
        updated_at=NOW,
        last_checked_at=NOW,
        last_used_at=None,
        is_default=True,
    )


@dataclass
class FakeService:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(
        default_factory=list
    )
    error: Exception | None = None
    connections: list[Connection] = field(default_factory=lambda: [_connection()])
    has_default: bool = True

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((method, args, kwargs))
        if self.error is not None:
            raise self.error

    async def probe_certificate(self, host: str, port: int = 8076) -> CertificateInfo:
        self._record("probe_certificate", host, port)
        return CertificateInfo(PIN, "CN=acmedev", "CN=acmedev", NOW, True)

    def add(self, owner: Principal, **kwargs: Any) -> Connection:
        self._record("add", owner, **kwargs)
        return self.connections[0]

    def list(self, owner: Principal, *, all_owners: bool = False) -> list[Connection]:
        self._record("list", owner, all_owners=all_owners)
        return self.connections

    def get(self, owner: Principal, ref: str) -> Connection:
        self._record("get", owner, ref)
        return self.connections[0]

    def check(self, owner: Principal, ref: str) -> Connection:
        self._record("check", owner, ref)
        return self.connections[0]

    def update(self, owner: Principal, ref: str, **kwargs: Any) -> Connection:
        self._record("update", owner, ref, **kwargs)
        return self.connections[0]

    def remove(self, owner: Principal, ref: str) -> None:
        self._record("remove", owner, ref)

    def default(self, owner: Principal) -> Connection | None:
        self._record("default", owner)
        return self.connections[0] if self.has_default else None

    def set_default(self, owner: Principal, ref: str) -> Connection:
        self._record("set_default", owner, ref)
        return self.connections[0]

    def clear_default(self, owner: Principal) -> None:
        self._record("clear_default", owner)


class _As:
    """Sets ``request.state.principal`` like the auth middleware."""

    def __init__(self, app: ASGIApp, principal: Principal | None) -> None:
        self.app = app
        self.principal = principal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.principal is not None:
            scope.setdefault("state", {})["principal"] = self.principal
        await self.app(scope, receive, send)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    monkeypatch.setattr(router_mod, "get_connections_service", lambda: service)
    bound = {service.connections[0].id: ["order-holds"]}

    class _Bindings:
        def agents_bound_to(self, connection_id: UUID) -> list[str]:
            return bound.get(connection_id, [])

    monkeypatch.setattr(runtime.bindings, "get_bindings_service", _Bindings)
    return service


@pytest.fixture
def client_as(fake: FakeService) -> Callable[[Principal | None], TestClient]:
    def _client(principal: Principal | None) -> TestClient:
        app = FastAPI()
        app.include_router(router_mod.connections_router)
        app.add_middleware(_As, principal=principal)
        return TestClient(app)

    return _client


@pytest.fixture
def client(client_as: Callable[[Principal | None], TestClient]) -> TestClient:
    return client_as(ADAM)


def test_probe_returns_the_certificate(client: TestClient, fake: FakeService) -> None:
    response = client.post("/connections/probe", json={"host": "acmedev"})

    assert response.status_code == 200
    assert response.json() == {
        "fingerprint": PIN,
        "subject": "CN=acmedev",
        "issuer": "CN=acmedev",
        "not_after": "2026-09-23T00:00:00Z",
        "self_signed": True,
    }
    assert fake.calls == [("probe_certificate", ("acmedev", 8076), {})]


def test_add_passes_the_password_as_a_secret_and_never_returns_it(
    client: TestClient, fake: FakeService
) -> None:
    response = client.post(
        "/connections",
        json={
            "host": "acmedev",
            "user": "ohinspect",
            "password": "hunter2",
            "fingerprint": PIN,
            "options": {"access": "read only"},
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "ohinspect@acmedev"
    assert body["is_default"] is True  # the first connection became the default
    assert "bound_agents" not in body
    assert "hunter2" not in response.text
    [(method, (owner,), kwargs)] = fake.calls
    assert (method, owner) == ("add", ADAM)
    assert isinstance(kwargs["password"], SecretStr)
    assert kwargs["password"].get_secret_value() == "hunter2"
    assert kwargs | {"password": None} == {
        "host": "acmedev",
        "port": 8076,
        "user": "ohinspect",
        "password": None,
        "fingerprint": PIN,
        "name": None,
        "options": {"access": "read only"},
    }


def test_add_rejects_unknown_fields(client: TestClient, fake: FakeService) -> None:
    response = client.post(
        "/connections",
        json={
            "host": "h",
            "user": "u",
            "password": "p",
            "fingerprint": PIN,
            "trust": True,
        },
    )

    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert "trust" in response.json()["detail"]
    assert fake.calls == []


@pytest.mark.parametrize(
    ("error", "status", "extra"),
    [
        (InvalidConnection("Not a port number: 0"), 422, {}),
        (SignOnFailed("Sign-on failed: rejected"), 400, {}),
        (
            CertificateMismatch(PIN, "sha256:" + "cd" * 32),
            400,
            {"expected": PIN, "actual": "sha256:" + "cd" * 32},
        ),
        (ConnectionNameTaken("taken"), 409, {}),
        (VaultUnavailable("no key file"), 503, {}),
    ],
)
def test_add_refusals_carry_status_error_id_and_details(
    client: TestClient,
    fake: FakeService,
    error: Exception,
    status: int,
    extra: dict[str, Any],
) -> None:
    fake.error = error

    response = client.post(
        "/connections",
        json={"host": "h", "user": "u", "password": "p", "fingerprint": PIN},
    )

    assert response.status_code == status
    body = response.json()
    assert body["detail"] == str(error)
    assert body["error_id"] == router_mod._REFUSALS[type(error)][1]
    assert {k: v for k, v in body.items() if k not in ("detail", "error_id")} == extra


def test_a_password_that_no_longer_decrypts_is_a_refusal(
    client: TestClient, fake: FakeService
) -> None:
    fake.error = VaultError("Secret x failed to decrypt: its row was changed")

    response = client.post("/connections/ohinspect@acmedev/check")

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Secret x failed to decrypt: its row was changed",
        "error_id": "credential_unreadable",
    }


def test_list_adds_bound_agents(client: TestClient, fake: FakeService) -> None:
    response = client.get("/connections")

    assert response.status_code == 200
    [row] = response.json()
    assert row["bound_agents"] == ["order-holds"]
    assert row["special_authorities"] == ["*JOBCTL"]
    assert row["is_default"] is True
    assert fake.calls == [("list", (ADAM,), {"all_owners": False})]


def test_list_all_is_for_admins(
    client_as: Callable[[Principal | None], TestClient], fake: FakeService
) -> None:
    response = client_as(ADAM).get("/connections?all=true")
    assert response.status_code == 403
    assert response.json()["error_id"] == "admin_required"
    assert fake.calls == []

    assert client_as(ROOT).get("/connections?all=true").status_code == 200
    assert fake.calls == [("list", (ROOT,), {"all_owners": True})]


@pytest.mark.parametrize("path", ["adam/ohinspect@acmedev", "adam%2Fohinspect@acmedev"])
def test_owner_qualified_refs_reach_the_service(
    client: TestClient, fake: FakeService, path: str
) -> None:
    got = client.get(f"/connections/{path}")
    checked = client.post(f"/connections/{path}/check")

    assert (got.status_code, checked.status_code) == (200, 200)
    assert got.json()["bound_agents"] == ["order-holds"]
    assert "bound_agents" not in checked.json()
    assert fake.calls == [
        ("get", (ADAM, "adam/ohinspect@acmedev"), {}),
        ("check", (ADAM, "adam/ohinspect@acmedev"), {}),
    ]


def test_update_passes_every_change(client: TestClient, fake: FakeService) -> None:
    response = client.patch(
        "/connections/inspect",
        json={
            "password": "n3w",
            "options": {"access": "all"},
            "unset_options": ["naming"],
            "fingerprint": PIN,
        },
    )

    assert response.status_code == 200
    [(method, args, kwargs)] = fake.calls
    assert (method, args) == ("update", (ADAM, "inspect"))
    assert kwargs["password"].get_secret_value() == "n3w"
    assert kwargs | {"password": None} == {
        "password": None,
        "options": {"access": "all"},
        "unset_options": ["naming"],
        "fingerprint": PIN,
    }


def test_update_with_nothing_is_passed_through(
    client: TestClient, fake: FakeService
) -> None:
    assert client.patch("/connections/inspect", json={}).status_code == 200
    assert fake.calls == [
        (
            "update",
            (ADAM, "inspect"),
            {
                "password": None,
                "options": None,
                "unset_options": [],
                "fingerprint": None,
            },
        )
    ]


def test_remove(client: TestClient, fake: FakeService) -> None:
    response = client.delete("/connections/inspect")

    assert response.status_code == 204
    assert fake.calls == [("remove", (ADAM, "inspect"), {})]


def test_remove_in_use_names_the_agents(client: TestClient, fake: FakeService) -> None:
    fake.error = ConnectionInUse(["order-holds", "audit"])

    response = client.delete("/connections/inspect")

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Connection is bound to agent(s): order-holds, audit",
        "error_id": "connection_in_use",
        "agents": ["order-holds", "audit"],
    }


def test_unknown_connection_is_404(client: TestClient, fake: FakeService) -> None:
    fake.error = ConnectionNotFound("Connection 'nope' not found")

    response = client.get("/connections/nope")

    assert response.status_code == 404
    assert response.json()["error_id"] == "connection_not_found"


def test_every_route_needs_a_principal(
    client_as: Callable[[Principal | None], TestClient], fake: FakeService
) -> None:
    anonymous = client_as(None)

    response = anonymous.get("/connections")
    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"
    assert anonymous.post("/connections/probe", json={"host": "h"}).status_code == 401
    assert anonymous.delete("/connections/x").status_code == 401
    assert fake.calls == []


# --------------------------------------------------------------------------
# /connections:default
# --------------------------------------------------------------------------


def test_default_is_read_set_and_cleared(client: TestClient, fake: FakeService) -> None:
    got = client.get("/connections:default")
    assert got.status_code == 200
    assert (got.json()["name"], got.json()["is_default"]) == ("ohinspect@acmedev", True)

    put = client.put("/connections:default", json={"connection": "ohinspect@acmedev"})
    assert put.status_code == 200
    assert put.json()["name"] == "ohinspect@acmedev"

    cleared = client.delete("/connections:default")
    assert cleared.status_code == 204
    assert fake.calls == [
        ("default", (ADAM,), {}),
        ("set_default", (ADAM, "ohinspect@acmedev"), {}),
        ("clear_default", (ADAM,), {}),
    ]


def test_no_default_is_404(client: TestClient, fake: FakeService) -> None:
    fake.has_default = False
    response = client.get("/connections:default")
    assert response.status_code == 404
    assert response.json() == {
        "detail": "You have no default connection. Set one: "
        "ixora connections default <name>",
        "error_id": "no_default_connection",
    }


@pytest.mark.parametrize(
    ("error", "status", "error_id"),
    [
        (ConnectionNotOwned("belongs to eve"), 403, "connection_not_owned"),
        (ConnectionNotFound("Connection 'x' not found"), 404, "connection_not_found"),
    ],
)
def test_set_default_refusals(
    client: TestClient, fake: FakeService, error: Exception, status: int, error_id: str
) -> None:
    fake.error = error
    response = client.put("/connections:default", json={"connection": "eve/x"})
    assert response.status_code == status
    assert response.json() == {"detail": str(error), "error_id": error_id}


@pytest.mark.parametrize("body", [{}, {"connection": ""}, {"connection": "x", "y": 1}])
def test_set_default_validates_the_body(
    client: TestClient, fake: FakeService, body: dict[str, Any]
) -> None:
    response = client.put("/connections:default", json=body)
    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"
    assert fake.calls == []


def test_default_routes_need_a_principal(
    client_as: Callable[[Principal | None], TestClient], fake: FakeService
) -> None:
    anonymous = client_as(None)
    assert anonymous.get("/connections:default").status_code == 401
    assert (
        anonymous.put("/connections:default", json={"connection": "x"}).status_code
        == 401
    )
    assert anonymous.delete("/connections:default").status_code == 401
    assert fake.calls == []
