"""``IxoraAuthMiddleware``: token and none modes, exempt paths, the scheduler
loopback, rate limits, and WebSocket handshakes.

The principal store is an in-memory fake here; ``tests/integration/
test_principals.py`` runs the same middleware against Postgres (revoked and
expired tokens, the last-used throttle).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import auth.middleware as middleware
from auth.context import current_principal
from auth.principals import (
    LOCAL_PRINCIPAL,
    Principal,
    PrincipalService,
    Role,
    generate_token,
)

INTERNAL = "internal-service-token"


class FakePrincipals:
    """``authenticate``/``get`` over a dict; records every token it is asked about."""

    def __init__(self) -> None:
        self.tokens: dict[str, Principal] = {}
        self.asked: list[str] = []

    def add(self, name: str, role: Role = "member") -> str:
        token = generate_token()
        self.tokens[token] = Principal(uuid4(), name, role, token_id=uuid4())
        return token

    def authenticate(self, token: str) -> Principal | None:
        self.asked.append(token)
        return self.tokens.get(token)

    def get(self, name: str) -> Principal | None:
        return next(
            (
                Principal(p.id, p.name, p.role)
                for p in self.tokens.values()
                if p.name == name
            ),
            None,
        )


def _routes(app: FastAPI) -> None:
    @app.get("/whoami")
    def _whoami(request: Request) -> dict[str, Any]:
        principal = request.state.principal
        assert current_principal.get() == principal
        return {
            "name": principal.name,
            "role": principal.role,
            "user_id": getattr(request.state, "user_id", None),
            "scopes": request.state.scopes,
            "admin_scope": request.state.admin_scope,
        }

    @app.get("/vault/status")
    def _status() -> dict[str, str]:
        return {"status": "sealed"}

    @app.delete("/agents/{agent_id}")
    def _delete(agent_id: str) -> dict[str, str]:
        return {"deleted": agent_id}

    @app.websocket("/workflows/ws")
    async def _ws(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"principal": websocket.state.principal.name})
        await websocket.close()

    instance = FastAPI()

    @instance.get("/health")
    def _instance_health() -> dict[str, str]:
        return {"status": "ok"}

    app.mount("/full", instance)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakePrincipals:
    principals = FakePrincipals()
    monkeypatch.setattr(middleware, "get_principal_service", lambda: principals)
    return principals


@pytest.fixture
def app(build_app: Callable[..., FastAPI], fake: FakePrincipals) -> FastAPI:
    return build_app(extra_routes=_routes, mount_paths=("/full",))


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------
# IXORA_AUTH=none
# --------------------------------------------------------------------------


def test_none_mode_runs_every_request_as_the_local_admin(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, fake: FakePrincipals
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    client = TestClient(app)

    for headers in ({}, _bearer("garbage"), _bearer(fake.add("bob"))):
        response = client.get("/whoami", headers=headers)
        assert response.status_code == 200
        assert response.json() == {
            "name": "local",
            "role": "admin",
            "user_id": None,  # left to the client; agno keeps its value
            "scopes": ["admin"],
            "admin_scope": "admin",
        }
    assert fake.asked == []


def test_none_mode_still_knows_the_scheduler_loopback(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, fake: FakePrincipals
) -> None:
    """A scheduled run is never the local user's run: it uses bindings only."""
    monkeypatch.setenv("IXORA_AUTH", "none")
    app.state.internal_service_token = INTERNAL
    client = TestClient(app)

    body = client.get("/whoami", headers=_bearer(INTERNAL)).json()
    assert (body["name"], body["user_id"]) == ("__scheduler__", None)
    assert "admin" not in body["scopes"]
    assert client.get("/whoami", headers=_bearer("other")).json()["name"] == "local"
    assert fake.asked == []


def test_none_mode_client_user_id_is_not_overridden(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")

    def _routes(app: FastAPI) -> None:
        @app.get("/state")
        def _state(request: Request) -> dict[str, bool]:
            return {"has_user_id": hasattr(request.state, "user_id")}

    assert TestClient(build_app(_routes)).get("/state").json() == {"has_user_id": False}


# --------------------------------------------------------------------------
# IXORA_AUTH=token (the default)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/health", "/full/health", "/docs", "/openapi.json"])
def test_exempt_paths_need_no_token(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [("DELETE", "/agents/health"), ("GET", "/elsewhere/health"), ("GET", "/x/healthz")],
)
def test_only_liveness_paths_are_exempt_not_every_health_suffix(
    client: TestClient, method: str, path: str
) -> None:
    assert client.request(method, path).status_code == 401


def test_options_needs_no_token(client: TestClient) -> None:
    assert client.options("/whoami").status_code != 401


def test_a_status_route_is_not_a_liveness_probe(
    client: TestClient, fake: FakePrincipals
) -> None:
    assert client.get("/vault/status").status_code == 401
    assert client.get(
        "/vault/status", headers=_bearer(fake.add("root", "admin"))
    ).json() == {"status": "sealed"}


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": ""},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer   "},
        {"Authorization": "Basic dXNlcjpwYXNz"},
    ],
)
def test_missing_bearer_is_401(
    client: TestClient, fake: FakePrincipals, headers: dict[str, str]
) -> None:
    response = client.get("/whoami", headers=headers)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert "Bearer" in response.json()["detail"]
    assert response.json()["error_id"] == "authentication_required"
    assert fake.asked == []


def test_unknown_token_is_401(client: TestClient, fake: FakePrincipals) -> None:
    token = generate_token()

    response = client.get("/whoami", headers=_bearer(token))

    assert response.status_code == 401
    assert response.json() == {
        "detail": "Invalid, expired, or revoked access token",
        "error_id": "invalid_token",
    }
    assert fake.asked == [token]


def test_member_token(client: TestClient, fake: FakePrincipals) -> None:
    response = client.get("/whoami", headers=_bearer(fake.add("bob")))

    assert response.status_code == 200
    assert response.json() == {
        "name": "bob",
        "role": "member",
        "user_id": "bob",
        "scopes": ["agents:run", "teams:run", "workflows:run"],
        "admin_scope": "admin",
    }


def test_admin_token(client: TestClient, fake: FakePrincipals) -> None:
    response = client.get("/whoami", headers=_bearer(fake.add("root", "admin")))

    assert response.json()["scopes"] == ["admin"]
    assert response.json()["user_id"] == "root"


def test_bearer_scheme_is_case_insensitive(
    client: TestClient, fake: FakePrincipals
) -> None:
    token = fake.add("bob")
    response = client.get("/whoami", headers={"Authorization": f"bearer {token}"})
    assert response.status_code == 200


def test_context_variable_is_reset_after_the_request(
    client: TestClient, fake: FakePrincipals
) -> None:
    client.get("/whoami", headers=_bearer(fake.add("bob")))
    assert current_principal.get() is None


def test_bad_checksum_is_refused_before_any_lookup(
    build_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real service: a mistyped token never reaches the database."""

    class _NoDatabase:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"database touched: engine.{name}")

    service = PrincipalService(engine=_NoDatabase())  # type: ignore[arg-type]
    monkeypatch.setattr(middleware, "get_principal_service", lambda: service)
    token = generate_token()
    typo = token[:10] + ("x" if token[10] != "x" else "y") + token[11:]

    response = TestClient(build_app(_routes)).get("/whoami", headers=_bearer(typo))

    assert response.status_code == 401


def test_rate_limit_per_client(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, fake: FakePrincipals
) -> None:
    monkeypatch.setenv("AUTH_RATE_LIMIT", "2/60")
    client = TestClient(app)
    token = fake.add("bob")

    assert client.get("/whoami", headers=_bearer(token)).status_code == 200
    assert client.get("/whoami", headers=_bearer("wrong")).status_code == 401
    limited = client.get("/whoami", headers=_bearer(token))

    assert limited.status_code == 429
    assert limited.json()["error_id"] == "rate_limited"
    assert limited.headers["Retry-After"] == "60"
    assert client.get("/health").status_code == 200  # probes are never limited


# --------------------------------------------------------------------------
# Scheduler loopback (agno's internal service token)
# --------------------------------------------------------------------------


@pytest.fixture
def scheduler_client(app: FastAPI) -> TestClient:
    app.state.internal_service_token = INTERNAL
    return TestClient(app)


def test_scheduler_runs_as_the_schedule_owner(
    scheduler_client: TestClient, fake: FakePrincipals
) -> None:
    fake.add("ops.bot")

    response = scheduler_client.get(
        "/whoami",
        headers={**_bearer(INTERNAL), "X-Schedule-Owner": quote("ops.bot", safe="")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "__scheduler__"
    assert body["role"] == "member"
    assert body["user_id"] == "ops.bot"
    assert "admin" not in body["scopes"]
    assert "agents:run" in body["scopes"]
    assert fake.asked == []  # the internal token is never looked up


def test_unowned_schedule_keeps_the_sentinel(scheduler_client: TestClient) -> None:
    response = scheduler_client.get("/whoami", headers=_bearer(INTERNAL))

    assert response.status_code == 200
    # agno's run routes keep the executor's form-field user_id for the sentinel.
    assert response.json()["user_id"] == "__scheduler__"


@pytest.mark.parametrize("owner", ["ghost", "__scheduler__", "sa:bot", ""])
def test_schedule_owner_must_be_an_active_principal(
    scheduler_client: TestClient, owner: str
) -> None:
    response = scheduler_client.get(
        "/whoami", headers={**_bearer(INTERNAL), "X-Schedule-Owner": owner}
    )

    assert response.status_code == 401
    assert response.json()["error_id"] == "invalid_token"
    assert "not an active principal" in response.json()["detail"]


def test_internal_token_is_refused_when_the_app_has_none(
    client: TestClient, fake: FakePrincipals
) -> None:
    assert client.get("/whoami", headers=_bearer(INTERNAL)).status_code == 401
    assert fake.asked == [INTERNAL]


# --------------------------------------------------------------------------
# WebSocket handshakes
# --------------------------------------------------------------------------


def test_websocket_needs_a_token(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/workflows/ws"):
            pass
    assert refused.value.code == 1008


def test_websocket_with_a_token(client: TestClient, fake: FakePrincipals) -> None:
    with client.websocket_connect(
        "/workflows/ws", headers=_bearer(fake.add("bob"))
    ) as ws:
        assert ws.receive_json() == {"principal": "bob"}


def test_websocket_in_none_mode(monkeypatch: pytest.MonkeyPatch, app: FastAPI) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    with TestClient(app).websocket_connect("/workflows/ws") as ws:
        assert ws.receive_json() == {"principal": LOCAL_PRINCIPAL.name}
