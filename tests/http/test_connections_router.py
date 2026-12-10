"""``/connections`` routes: status codes, refusal bodies, the connection view,
and what reaches the service.

The service is a fake, except at the end, where the real service signs on
over real sockets to tell what a failed sign-on says. Each request
authenticates as in token mode: an access JWT (or a service-account token)
through agno's ``AuthMiddleware`` and ixora's caller middleware (the
``callers`` fixture).
"""

from __future__ import annotations

import asyncio
import functools
import socket
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, cast
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from websockets.asyncio.server import ServerConnection

import connections.router as router_mod
import connections.service as service_mod
import connections.signon as signon_mod
import mapepire.pool as pool_mod
from app.errors import ApiError
from auth.principals import Principal
from connections.service import (
    CertificateInfo,
    CertificateMismatch,
    Connection,
    ConnectionInUse,
    ConnectionManaged,
    ConnectionNameTaken,
    ConnectionNotFound,
    ConnectionNotOwned,
    ConnectionsService,
    InvalidConnection,
    SignOnFailed,
    SignOnThrottled,
    Updated,
    get_connections_service,
)
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnection,
    MapepirePool,
    fetch_certificate,
)
from tests.fakes.mapepire_daemon import FakeMapepire
from tests.http.conftest import Callers
from vault import VaultError, VaultUnavailable

NOW = datetime(2026, 9, 23, tzinfo=UTC)
PIN = "sha256:" + "ab" * 32
ADAM = Principal(uuid4(), "adam", "member", False, credential_id=str(uuid4()))
ROOT = Principal(uuid4(), "root", "admin", True, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
CAROL = Principal(uuid4(), "carol", "member", False, credential_id=str(uuid4()))

IBMI_DOC = {
    "type": "ibmi",
    "host": "acmedev",
    "user": "ohinspect",
    "password": "${PASSWORD}",
    "fingerprint": PIN,
}
PG_DOC = {
    "type": "postgres",
    "host": "db.example.com",
    "port": 5432,
    "database": "crm",
    "user": "crm_ro",
    "password": "${CRM_RO_PASSWORD}",
}


def _connection(
    name: str = "ohinspect@acmedev", owner: Principal = ADAM, **fields: Any
) -> Connection:
    return replace(
        Connection(
            id=uuid4(),
            owner=owner.name,
            owner_id=owner.id,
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
        ),
        **fields,
    )


def _postgres(owner: Principal = ROOT, **fields: Any) -> Connection:
    """An instance Postgres connection whose document writes a literal
    credential in its URL."""
    fields = {"scope": "instance", **fields}
    return _connection(
        "crm_ro",
        owner,
        type="postgres",
        host=None,
        port=None,
        user=None,
        system_name=None,
        release=None,
        special_authorities=[],
        options={},
        tls_fingerprint=None,
        is_default=False,
        config={
            "host": "db.example.com",
            "port": 5432,
            "database": "crm",
            "user": "crm_ro",
            "password": "${CRM_RO_PASSWORD}",
            "apiKey": "literal-key",
        },
        secret_ids={"CRM_RO_PASSWORD": uuid4()},
        **fields,
    )


@dataclass
class FakeService:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = field(
        default_factory=list
    )
    error: Exception | None = None
    connections: list[Connection] = field(default_factory=lambda: [_connection()])
    has_default: bool = True
    users: dict[UUID, list[str]] = field(default_factory=dict)

    def _record(self, method: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((method, args, kwargs))
        if self.error is not None:
            raise self.error

    async def probe_certificate(
        self, host: str, port: int = 8076, *, person: str
    ) -> CertificateInfo:
        self._record("probe_certificate", host, port, person=person)
        return CertificateInfo(PIN, "CN=acmedev", "CN=acmedev", NOW, True)

    def add(self, owner: Principal, **kwargs: Any) -> Connection:
        self._record("add", owner, **kwargs)
        return self.connections[0]

    def list(self, owner: Principal, **kwargs: Any) -> list[Connection]:
        self._record("list", owner, **kwargs)
        return self.connections

    def get(self, owner: Principal, ref: str, scope: str | None = None) -> Connection:
        self._record("get", owner, ref, scope=scope)
        return self.connections[0]

    def check(self, owner: Principal, ref: str, scope: str | None = None) -> Connection:
        self._record("check", owner, ref, scope=scope)
        return self.connections[0]

    def update(self, owner: Principal, ref: str, **kwargs: Any) -> Updated:
        self._record("update", owner, ref, **kwargs)
        return Updated(
            self.connections[0],
            agents=["order-holds", "secret-agent"],
            processes=1,
            agents_kept_narrow=["order-holds"],
        )

    def remove(self, owner: Principal, ref: str, scope: str | None = None) -> None:
        self._record("remove", owner, ref, scope=scope)

    def used_by(self, connection_id: UUID) -> list[str]:
        return self.users.get(connection_id, [])

    def default(self, owner: Principal) -> Connection | None:
        self._record("default", owner)
        return self.connections[0] if self.has_default else None

    def set_default(self, owner: Principal, ref: str) -> Connection:
        self._record("set_default", owner, ref)
        return self.connections[0]

    def clear_default(self, owner: Principal) -> None:
        self._record("clear_default", owner)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    service = FakeService()
    service.users[service.connections[0].id] = ["order-holds"]
    monkeypatch.setattr(router_mod, "get_connections_service", lambda: service)
    return service


@pytest.fixture
def client_as(
    fake: FakeService, callers: Callers
) -> Callable[[Principal | None], TestClient]:
    """A client calling as the principal; ``None`` sends no credential."""

    def _client(principal: Principal | None) -> TestClient:
        app = FastAPI()
        app.include_router(router_mod.connections_router)
        if principal is None:
            return TestClient(callers.app(app))
        return callers.client(app, principal)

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
    # The host is looked up for the caller (their lookups are bounded).
    assert fake.calls == [("probe_certificate", ("acmedev", 8076), {"person": "adam"})]


def test_add_passes_the_secrets_as_secrets_and_never_returns_them(
    client: TestClient, fake: FakeService
) -> None:
    response = client.post(
        "/connections",
        json={
            "name": "ohinspect@acmedev",
            "document": IBMI_DOC,
            "secrets": {"PASSWORD": "hunter2"},
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "ohinspect@acmedev"
    assert body["is_default"] is True  # the first connection became the default
    assert "hunter2" not in response.text
    [(method, (owner,), kwargs)] = fake.calls
    assert (method, owner) == ("add", ADAM)
    [secret] = kwargs["secrets"].values()
    assert isinstance(secret, SecretStr) and secret.get_secret_value() == "hunter2"
    assert kwargs | {"secrets": None} == {
        "name": "ohinspect@acmedev",
        "scope": "personal",
        "document": IBMI_DOC,
        "secrets": None,
    }


def test_the_view_of_an_ibmi_connection(client: TestClient, fake: FakeService) -> None:
    body = client.get("/connections/ohinspect@acmedev").json()

    assert {k: v for k, v in body.items() if k not in ("id",)} == {
        "name": "ohinspect@acmedev",
        "type": "ibmi",
        "scope": "personal",
        "owner": "adam",
        "agent": None,
        "access": "read_only",
        "document": {
            "type": "ibmi",
            "host": "acmedev.example.com",
            "port": 8076,
            "user": "OHINSPECT",
            "password": "${PASSWORD}",
            "fingerprint": PIN,
            "options": {"access": "read call"},
        },
        "secrets": ["PASSWORD"],
        "ibmi": {
            "system_name": "ACMEDEV",
            "release": "7.5",
            "special_authorities": ["*JOBCTL"],
            "group_profile": None,
        },
        "used_by": ["order-holds"],
        "is_default": True,
        "credential_version": 1,
        "created_at": "2026-09-23T00:00:00Z",
        "updated_at": "2026-09-23T00:00:00Z",
        "last_checked_at": "2026-09-23T00:00:00Z",
        "last_used_at": None,
    }
    assert fake.calls == [("get", (ADAM, "ohinspect@acmedev"), {"scope": None})]


def test_a_literal_credential_is_shown_only_to_who_may_see_it(
    client_as: Callable[[Principal | None], TestClient], fake: FakeService
) -> None:
    fake.connections = [_postgres()]

    member = client_as(ADAM).get("/connections/crm_ro").json()
    admin = client_as(ROOT).get("/connections/crm_ro").json()

    assert member["document"]["apiKey"] == "***"
    assert admin["document"]["apiKey"] == "literal-key"
    for body in (member, admin):
        # References stay text; the secret's name is listed, never its value.
        assert body["document"]["password"] == "${CRM_RO_PASSWORD}"
        assert body["secrets"] == ["CRM_RO_PASSWORD"]
        assert body["ibmi"] is None
        assert body["document"]["access"] == "read_only"

    # A personal connection's literal: its owner sees it, an admin does not.
    fake.connections = [_postgres(owner=ADAM, scope="personal")]
    assert client_as(ADAM).get("/connections/x").json()["document"]["apiKey"] == (
        "literal-key"
    )
    assert client_as(ROOT).get("/connections/x").json()["document"]["apiKey"] == "***"


def test_an_agent_owned_connection_names_its_agent(
    client: TestClient, fake: FakeService
) -> None:
    fake.connections = [
        _postgres(owner=ADAM, scope="personal", agent_id="sales", agent_source="shop")
    ]
    body = client.get(f"/connections/{fake.connections[0].id}").json()
    assert body["agent"] == {"id": "sales", "source": "shop"}


def test_add_rejects_unknown_fields(client: TestClient, fake: FakeService) -> None:
    response = client.post(
        "/connections",
        json={"name": "x", "document": IBMI_DOC, "trust": True},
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
        (SignOnThrottled("A sign-on as OHINSPECT is in progress"), 429, {}),
        (
            CertificateMismatch(PIN, "sha256:" + "cd" * 32),
            400,
            {"expected": PIN, "actual": "sha256:" + "cd" * 32},
        ),
        (ConnectionNameTaken("taken"), 409, {}),
        (VaultUnavailable("no key file"), 503, {}),
        (ConnectionManaged("sales.shop", "sales"), 409, {"agent": "sales"}),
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
        json={"name": "x", "document": IBMI_DOC, "secrets": {"PASSWORD": "p"}},
    )

    assert response.status_code == status
    body = response.json()
    assert body["detail"] == str(error)
    assert body["error_id"] == router_mod._REFUSALS[type(error)][1]
    assert {k: v for k, v in body.items() if k not in ("detail", "error_id")} == extra


@pytest.mark.parametrize(
    ("status", "error_id"),
    [
        (403, "admin_required"),
        (403, "sqlite_admin_only"),
        (400, "source_host_refused"),
        (400, "secret_missing"),
        (400, "secret_invalid"),
        (422, "toolbox_rejected"),
        (501, "toolbox_not_installed"),
        (400, "explore_op_unsupported"),
    ],
)
def test_the_services_api_errors_pass_through(
    client: TestClient, fake: FakeService, status: int, error_id: str
) -> None:
    fake.error = ApiError(status, error_id, "refused", names=["X"])
    response = client.post("/connections", json={"name": "x", "document": PG_DOC})
    assert response.status_code == status
    assert response.json() == {
        "detail": "refused",
        "error_id": error_id,
        "names": ["X"],
    }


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


def test_list_passes_its_filters_and_shows_each_view(
    client: TestClient, fake: FakeService
) -> None:
    response = client.get("/connections?type=postgres&scope=instance")

    assert response.status_code == 200
    [row] = response.json()
    assert row["used_by"] == ["order-holds"]
    assert row["ibmi"]["special_authorities"] == ["*JOBCTL"]
    assert fake.calls == [
        (
            "list",
            (ADAM,),
            {"all_owners": False, "type": "postgres", "scope": "instance"},
        )
    ]
    assert client.get("/connections?scope=team").status_code == 422


def test_list_all_is_for_admins(
    client_as: Callable[[Principal | None], TestClient], fake: FakeService
) -> None:
    response = client_as(ADAM).get("/connections?all=true")
    assert response.status_code == 403
    assert response.json()["error_id"] == "admin_required"
    assert fake.calls == []

    assert client_as(ROOT).get("/connections?all=true").status_code == 200
    assert fake.calls == [
        ("list", (ROOT,), {"all_owners": True, "type": None, "scope": None})
    ]


def test_used_by_lists_only_agents_the_caller_may_read(
    client_as: Callable[[Principal | None], TestClient],
    fake: FakeService,
    callers: Callers,
) -> None:
    fake.users[fake.connections[0].id] = ["order-holds", "secret-agent"]
    app = FastAPI()
    app.include_router(router_mod.connections_router)
    account = Principal(
        uuid4(), "adam", "member", False, via="sa:ci", credential_id=str(uuid4())
    )
    narrow = callers.client(
        app, account, scopes=["agents:order-holds:read", "connections:read"]
    )
    assert narrow.get("/connections/x").json()["used_by"] == ["order-holds"]
    assert client_as(ADAM).get("/connections/x").json()["used_by"] == [
        "order-holds",
        "secret-agent",
    ]


@pytest.mark.parametrize("path", ["adam/ohinspect@acmedev", "adam%2Fohinspect@acmedev"])
def test_owner_qualified_refs_reach_the_service(
    client: TestClient, fake: FakeService, path: str
) -> None:
    got = client.get(f"/connections/{path}")
    checked = client.post(f"/connections/{path}/check")

    assert (got.status_code, checked.status_code) == (200, 200)
    assert got.json()["used_by"] == ["order-holds"]
    assert checked.json() == {
        "ok": True,
        "type": "ibmi",
        "checked_at": "2026-09-23T00:00:00Z",
        "ibmi": {
            "system_name": "ACMEDEV",
            "release": "7.5",
            "special_authorities": ["*JOBCTL"],
            "group_profile": None,
        },
    }
    assert fake.calls == [
        ("get", (ADAM, "adam/ohinspect@acmedev"), {"scope": None}),
        ("check", (ADAM, "adam/ohinspect@acmedev"), {"scope": None}),
    ]


def test_scope_picks_between_a_personal_and_an_instance_name(
    client: TestClient, fake: FakeService
) -> None:
    client.get("/connections/crm?scope=instance")
    client.post("/connections/crm/check?scope=personal")
    client.delete("/connections/crm?scope=instance")
    assert [(m, kw["scope"]) for m, _, kw in fake.calls] == [
        ("get", "instance"),
        ("check", "personal"),
        ("remove", "instance"),
    ]


def test_update_replaces_the_document_and_reports_what_it_replaced(
    client: TestClient, fake: FakeService
) -> None:
    response = client.patch(
        "/connections/inspect",
        json={"document": PG_DOC, "secrets": {"CRM_RO_PASSWORD": "n3w"}},
    )

    assert response.status_code == 200
    assert "n3w" not in response.text
    assert response.json()["replaced"] == {
        "agents": ["order-holds", "secret-agent"],
        "processes": 1,
        "agents_kept_narrow": ["order-holds"],
    }
    [(method, args, kwargs)] = fake.calls
    assert (method, args) == ("update", (ADAM, "inspect"))
    assert kwargs["secrets"]["CRM_RO_PASSWORD"].get_secret_value() == "n3w"
    assert kwargs | {"secrets": None} == {
        "document": PG_DOC,
        "secrets": None,
        "scope": None,
    }


def test_update_with_nothing_is_passed_through(
    client: TestClient, fake: FakeService
) -> None:
    assert client.patch("/connections/inspect", json={}).status_code == 200
    assert fake.calls == [
        ("update", (ADAM, "inspect"), {"document": None, "secrets": {}, "scope": None})
    ]


def test_remove(client: TestClient, fake: FakeService) -> None:
    response = client.delete("/connections/inspect")

    assert response.status_code == 204
    assert fake.calls == [("remove", (ADAM, "inspect"), {"scope": None})]


def test_remove_in_use_names_the_agents(client: TestClient, fake: FakeService) -> None:
    fake.error = ConnectionInUse(["order-holds", "audit"])

    response = client.delete("/connections/inspect")

    assert response.status_code == 409
    assert response.json() == {
        "detail": "Connection is in use by agent(s): order-holds, audit; remove "
        "it from their manifests or bindings first",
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
    assert response.status_code == 401  # agno refuses a request with no credential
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


# ---------------------------------------------------------------------------
# What a failed sign-on tells the caller, through the real service
# ---------------------------------------------------------------------------


class _NotADaemon(FakeMapepire):
    """A TLS server that answers the WebSocket upgrade with 404."""

    def _process_request(self, ws: ServerConnection, request: Any) -> Any:
        return ws.respond(HTTPStatus.NOT_FOUND, "no daemon here\n")


@pytest.fixture
def network(
    monkeypatch: pytest.MonkeyPatch, callers: Callers
) -> Callable[[Principal], httpx.AsyncClient]:
    """Clients for the real router and service, signing on over real sockets.

    The vault is never reached: every sign-on here fails. A silent peer fails
    the certificate check and the opening handshake in half a second rather
    than ten.
    """
    service = ConnectionsService(vault=cast(Any, object()))
    monkeypatch.setattr(router_mod, "get_connections_service", lambda: service)
    monkeypatch.setattr(
        signon_mod,
        "MapepireConnection",
        functools.partial(MapepireConnection, open_timeout=0.5),
    )
    monkeypatch.setattr(
        service_mod,
        "fetch_certificate",
        functools.partial(fetch_certificate, timeout=0.5),
    )
    app = FastAPI()
    app.include_router(router_mod.connections_router)
    asgi = callers.app(app)

    def _client(principal: Principal) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=asgi),
            base_url="http://testserver",
            headers=callers.headers(principal),
        )

    return _client


def _body(port: int, fingerprint: str = PIN, host: str = "127.0.0.1") -> dict[str, Any]:
    return {
        "name": "ohinspect",
        "document": {
            "type": "ibmi",
            "host": host,
            "port": port,
            "user": "ohinspect",
            "password": "${PASSWORD}",
            "fingerprint": fingerprint,
        },
        "secrets": {"PASSWORD": "hunter2"},
    }


def _free_port() -> int:
    """A port nothing listens on: connecting is refused."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def test_an_unreachable_daemon_is_one_message_whatever_the_cause(
    network: Callable[[Principal], httpx.AsyncClient],
) -> None:
    """A member names any host and port: the answer must not map the
    API's network, as the probe's does not."""
    held: list[asyncio.StreamWriter] = []

    async def not_tls(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
        await writer.drain()
        writer.close()

    async def silent(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held.append(writer)  # never answers the TLS handshake

    plain = await asyncio.start_server(not_tls, "127.0.0.1", 0)
    mute = await asyncio.start_server(silent, "127.0.0.1", 0)
    refused = _free_port()
    try:
        async with _NotADaemon(tls=True) as not_a_daemon, network(ADAM) as client:
            assert not_a_daemon.pin is not None
            targets = {
                "refused": _body(refused),
                "no such host": _body(8076, host="no-such-host.invalid"),
                "not TLS": _body(plain.sockets[0].getsockname()[1]),
                "silent": _body(mute.sockets[0].getsockname()[1]),
                "pin matched, not a daemon": _body(not_a_daemon.port, not_a_daemon.pin),
            }
            answers = {}
            for cause, body in targets.items():
                response = await client.post("/connections", json=body)
                assert response.status_code == 400, cause
                answer = response.json()
                assert set(answer) == {"detail", "error_id"}, cause
                assert answer["error_id"] == "signon_failed", cause
                doc = body["document"]
                where = f"{doc['host']}:{doc['port']}"
                answers[cause] = answer["detail"].replace(where, "<where>")
    finally:
        for writer in held:
            writer.close()
        for server in (plain, mute):
            server.close()
            await server.wait_closed()

    assert len(set(answers.values())) == 1, answers


async def test_a_rejected_sign_on_says_so_and_no_more(
    network: Callable[[Principal], httpx.AsyncClient],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Once the pin matched, a rejection is told apart from an unreachable
    daemon, but not why it was rejected (wrong password, unknown profile...):
    that is for the server log."""
    caplog.set_level("INFO", logger="connections.service")
    async with (
        FakeMapepire(tls=True, reject_connect=True) as jt400,
        FakeMapepire(tls=True, reject_upgrade=True) as upgrade,
        network(ADAM) as client,
    ):
        answers = []
        for daemon in (jt400, upgrade):
            assert daemon.pin is not None
            response = await client.post(
                "/connections", json=_body(daemon.port, daemon.pin)
            )
            assert response.status_code == 400
            assert response.json()["error_id"] == "signon_failed"
            where = f"127.0.0.1:{daemon.port}"
            answers.append(response.json()["detail"].replace(where, "<where>"))
        unreachable = await client.post("/connections", json=_body(_free_port()))

    assert answers[0] == answers[1]
    assert "Password is incorrect" not in answers[0]
    assert "rejected" in answers[0]
    assert "rejected" not in unreachable.json()["detail"]
    assert any(
        "Password is incorrect" in r.getMessage() and "for adam" in r.getMessage()
        for r in caplog.records
    )


async def test_a_certificate_mismatch_shows_what_the_probe_shows(
    network: Callable[[Principal], httpx.AsyncClient],
) -> None:
    """The presented fingerprint is the one the probe returns for any host
    and port, so a mismatch may name it; no credentials are sent."""
    async with FakeMapepire(tls=True) as daemon, network(ADAM) as client:
        probe = await client.post(
            "/connections/probe", json={"host": "127.0.0.1", "port": daemon.port}
        )
        response = await client.post("/connections", json=_body(daemon.port, PIN))

    assert response.status_code == 400
    assert response.json()["error_id"] == "certificate_mismatch"
    assert response.json()["actual"] == probe.json()["fingerprint"] == daemon.pin
    assert response.json()["expected"] == PIN
    assert daemon.upgrades == 0


async def test_two_rejections_in_a_row_hold_the_profile_for_everyone(
    network: Callable[[Principal], httpx.AsyncClient],
) -> None:
    """Every rejected sign-on counts toward the profile's QMAXSIGN, and only a
    valid sign-on resets the count: after two in a row, the API sends no other
    for that profile on that system, whoever asks and by whatever host name."""
    async with (
        FakeMapepire(tls=True, reject_connect=True) as daemon,
        network(ADAM) as adam,
        network(BOB) as bob,
    ):
        assert daemon.pin is not None
        responses = [
            await adam.post("/connections", json=_body(daemon.port, daemon.pin))
            for _ in range(3)
        ]
        alias = await bob.post(
            "/connections", json=_body(daemon.port, daemon.pin, host="localhost")
        )

    assert [r.status_code for r in responses] == [400, 400, 429]
    assert alias.status_code == 429
    assert {r.json()["error_id"] for r in (responses[2], alias)} == {"rate_limited"}
    assert daemon.requests["connect"] == 2


@pytest.mark.parametrize("rejections_before", [0, 1])
async def test_a_host_that_does_not_present_the_pin_holds_no_one_else(
    network: Callable[[Principal], httpx.AsyncClient], rejections_before: int
) -> None:
    """Mallory names the real system's pin (any probe shows it) and the
    victim's profile, at a host that never finishes TLS. Her sign-on cannot
    reach the IBM i, so it holds nobody else's, whatever is on record."""
    held: list[asyncio.StreamWriter] = []

    async def silent(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        held.append(writer)  # never answers the TLS handshake

    mute = await asyncio.start_server(silent, "127.0.0.1", 0)
    try:
        async with (
            FakeMapepire(tls=True, reject_connect=True) as daemon,
            network(BOB) as mallory,
            network(ADAM) as victim,
        ):
            assert daemon.pin is not None
            for _ in range(rejections_before):
                await mallory.post("/connections", json=_body(daemon.port, daemon.pin))
            squat = asyncio.create_task(
                mallory.post(
                    "/connections",
                    json=_body(mute.sockets[0].getsockname()[1], daemon.pin),
                )
            )
            await asyncio.sleep(0.2)
            assert not squat.done()
            answer = await victim.post(
                "/connections", json=_body(daemon.port, daemon.pin)
            )
            squatted = await squat
    finally:
        for writer in held:
            writer.close()
        mute.close()
        await mute.wait_closed()

    assert (answer.status_code, answer.json()["error_id"]) == (400, "signon_failed")
    assert squatted.json()["error_id"] == "signon_failed"
    assert daemon.requests["connect"] == rejections_before + 1


async def test_people_signing_on_at_once_land_no_more_than_two_rejections(
    network: Callable[[Principal], httpx.AsyncClient],
) -> None:
    """Three people, three spellings of one host, at the same moment."""
    async with (
        FakeMapepire(tls=True, reject_connect=True, sign_on_delay=0.3) as daemon,
        network(ADAM) as adam,
        network(BOB) as bob,
        network(CAROL) as carol,
    ):
        assert daemon.pin is not None
        answers = await asyncio.gather(
            *(
                client.post("/connections", json=_body(daemon.port, daemon.pin, host))
                for client, host in (
                    (adam, "127.0.0.1"),
                    (bob, "localhost"),
                    (carol, "LOCALHOST"),
                )
            )
        )

    assert sorted(a.status_code for a in answers) == [400, 400, 429]
    assert daemon.requests["connect"] == 2


async def test_a_hold_says_the_same_whatever_caused_it(
    network: Callable[[Principal], httpx.AsyncClient],
) -> None:
    """A hold must not tell a member when someone else's sign-on as that
    profile was rejected, or that one is in progress."""
    async with (
        FakeMapepire(tls=True, reject_connect=True, sign_on_delay=0.3) as daemon,
        network(ADAM) as adam,
        network(BOB) as bob,
        network(CAROL) as carol,
    ):
        assert daemon.pin is not None
        body = _body(daemon.port, daemon.pin)
        in_flight = await asyncio.gather(
            *(client.post("/connections", json=body) for client in (adam, bob, carol))
        )
        after = await carol.post("/connections", json=body)

    [during] = [a for a in in_flight if a.status_code == 429]
    assert after.status_code == 429
    assert during.json() == after.json()
    message = after.json()["detail"]
    assert "OHINSPECT" in message and "24 hours" in message
    assert "progress" not in message and "second" not in message


async def test_a_pool_that_signs_on_lifts_the_hold(
    network: Callable[[Principal], httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job a pool opens as that profile on that system is a valid sign-on,
    which resets the IBM i's count: the hold goes with it."""
    service = router_mod.get_connections_service()
    monkeypatch.setattr(pool_mod, "on_sign_on", service.signed_on)
    async with (
        FakeMapepire(tls=True, reject_connect=True) as daemon,
        network(ADAM) as adam,
    ):
        assert daemon.pin is not None
        body = _body(daemon.port, daemon.pin)
        before = [
            (await adam.post("/connections", json=body)).status_code for _ in range(3)
        ]
        daemon.reject_connect = False
        pool = MapepirePool(
            _pooled(daemon.port, daemon.pin), max_size=1, lookup_as="test"
        )
        try:
            async with pool.connection():
                pass
        finally:
            await pool.close()
        daemon.reject_connect = True
        after = await adam.post("/connections", json=body)

    assert before == [400, 400, 429]
    assert (after.status_code, after.json()["error_id"]) == (400, "signon_failed")
    assert daemon.requests["connect"] == 4


async def test_a_pools_rejections_do_not_hold_the_new_password(
    network: Callable[[Principal], httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the password changed on the IBM i, the connection's pool is
    rejected with the stored one (once per back-off). That must not hold the
    update that stores the new password."""
    service = router_mod.get_connections_service()
    monkeypatch.setattr(pool_mod, "on_sign_on", service.signed_on)
    async with (
        FakeMapepire(tls=True, reject_connect=True) as daemon,
        network(ADAM) as adam,
    ):
        assert daemon.pin is not None
        pool = MapepirePool(
            _pooled(daemon.port, daemon.pin), auth_backoff=0, lookup_as="test"
        )
        try:
            for _ in range(2):
                with pytest.raises(MapepireAuthError):
                    async with pool.connection():
                        pass
        finally:
            await pool.close()
        answer = await adam.post("/connections", json=_body(daemon.port, daemon.pin))

    assert (answer.status_code, answer.json()["error_id"]) == (400, "signon_failed")
    assert daemon.requests["connect"] == 3


def _pooled(port: int, pin: str) -> DaemonServer:
    """The server a stored connection's pool signs on to."""
    return DaemonServer(
        host="127.0.0.1",
        port=port,
        user="OHINSPECT",
        password=SecretStr("hunter2"),
        fingerprint=pin,
    )


def test_the_process_service_hears_of_pools_signing_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pool_mod, "on_sign_on", None)
    get_connections_service.cache_clear()
    try:
        service = get_connections_service()
        assert pool_mod.on_sign_on == service.signed_on
    finally:
        get_connections_service.cache_clear()
