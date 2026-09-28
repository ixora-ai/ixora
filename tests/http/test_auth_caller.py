"""``CallerMiddleware`` behind agno's real ``AuthMiddleware``, as in token mode.

Access JWTs are signed by :mod:`auth.issuer` against a throwaway vault key;
service-account tokens go through a stand-in for agno's verifier; the principal
store is an in-memory fake. ``tests/integration/test_principals.py`` and
``test_service_account_sql.py`` run the store's SQL against Postgres.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from agno.db.schemas.service_accounts import ServiceAccount
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from starlette.websockets import WebSocketDisconnect

import auth.caller as caller
from auth import issuer
from auth.bootstrap import bootstrap_auth
from auth.context import current_principal
from auth.principals import Principal, Role
from auth.scopes import ADMIN_SCOPE, ROLE_SCOPES
from auth.service_accounts import Owner
from tests.http.conftest import INTERNAL_TOKEN as INTERNAL
from tests.http.conftest import FakeStore, FakeVerifier

NOW = datetime(2026, 9, 23, tzinfo=UTC)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(caller, "get_principal_service", lambda: fake)
    return fake


@pytest.fixture
def verifier() -> FakeVerifier:
    return FakeVerifier()


def _routes(app: FastAPI) -> None:
    # A stand-in for GET /auth/me (any caller).
    @app.get("/auth/me")
    def _me(request: Request) -> dict[str, Any]:
        principal = request.state.principal
        assert current_principal.get() == principal
        return {
            "name": principal.name,
            "role": principal.role,
            "is_admin": principal.is_admin,
            "via": principal.via,
            "credential_id": principal.credential_id,
            "user_id": getattr(request.state, "user_id", None),
        }

    @app.post("/service-accounts")
    async def _mint(request: Request) -> dict[str, Any]:
        return {"body": await request.json()}

    @app.delete("/service-accounts/{account_id}", status_code=204)
    def _revoke(account_id: str) -> None:
        if account_id == "unknown":
            raise HTTPException(404)

    @app.post("/learnings")
    async def _learn(request: Request) -> dict[str, Any]:
        return {"body": (await request.body()).decode()}

    @app.websocket("/workflows/ws")
    async def _ws(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"principal": "principal" in websocket.state._state})
        await websocket.close()

    def ok() -> dict[str, str]:
        return {"ok": "yes"}

    for method, path in [
        ("GET", "/registry"),
        ("DELETE", "/components/{component_id}"),
        ("DELETE", "/agents/{agent_id}"),
        ("DELETE", "/teams/{team_id}"),
        ("GET", "/eval-runs"),
        ("POST", "/eval-runs"),
        ("GET", "/metrics"),
        ("POST", "/metrics/refresh"),
        ("POST", "/knowledge/content"),
        ("DELETE", "/learnings/{learning_id}"),
        ("POST", "/databases/all/migrate"),
        ("GET", "/secrets"),
        ("GET", "/auth/users"),
        ("PUT", "/agents/{agent_id}/model"),
        ("DELETE", "/agents/{agent_id}/model"),
        ("PATCH", "/teams/{team_id}/model"),
        ("GET", "/agents"),
        ("POST", "/agents/{agent_id}/runs"),
        ("POST", "/agents/{agent_id}/runs/{run_id}/resume"),
        ("POST", "/a2a/agents/{agent_id}/v1/message:send"),
        ("GET", "/connections"),
        ("POST", "/connections/{ref:path}/explore"),
        ("GET", "/test-only/unmapped"),
        ("GET", "/healthz"),
        ("POST", "/auth/login"),
    ]:
        app.add_api_route(path, ok, methods=[method])


@pytest.fixture
def app(add_auth: Callable[..., FastAPI], verifier: FakeVerifier) -> FastAPI:
    app = FastAPI()
    _routes(app)
    app.state.internal_service_token = INTERNAL
    return add_auth(app, verifier=verifier)


@pytest.fixture
def client(app: FastAPI, store: FakeStore) -> TestClient:
    return TestClient(app)


def _jwt(name: str, role: Role, sid: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.issue(name, role, UUID(sid))}"}


def _member(store: FakeStore, name: str = "bob") -> dict[str, str]:
    return _jwt(name, "member", store.person(name))


def _admin(store: FakeStore, name: str = "admin") -> dict[str, str]:
    return _jwt(name, "admin", store.person(name, "admin"))


def _account(
    store: FakeStore,
    verifier: FakeVerifier,
    name: str,
    scopes: list[str],
    *,
    owner: str = "bob",
    role: Role = "member",
) -> dict[str, str]:
    """A service-account token ``name`` owned by ``owner``."""
    if owner not in store.people:
        store.person(owner, role)
    owner_id, owner_role = store.people[owner]
    token = f"agno_pat_{name}{'x' * 20}"
    account = ServiceAccount(
        id=str(uuid4()),
        name=name,
        token_hash=f"hash-{name}",
        token_prefix=token[:16],
        scopes=scopes,
        user_id=owner,
    )
    verifier.tokens[token] = account
    store.accounts[name] = Owner(account.id, None, owner_id, owner, owner_role, None)
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------
# People (access JWTs)
# --------------------------------------------------------------------------


def test_a_member_jwt_resolves_the_person(client: TestClient, store: FakeStore) -> None:
    sid = store.person("bob")
    body = client.get("/auth/me", headers=_jwt("bob", "member", sid)).json()

    assert body == {
        "name": "bob",
        "role": "member",
        "is_admin": False,
        "via": None,
        "credential_id": sid,
        "user_id": "bob",
    }


@pytest.mark.parametrize(
    ("method", "path", "error_id"),
    [
        ("GET", "/registry", None),  # agno refuses: registry:read
        ("DELETE", "/teams/x", None),  # teams:delete
        ("POST", "/metrics/refresh", None),  # metrics:write
        ("POST", "/databases/all/migrate", None),
        ("PATCH", "/teams/x/model", None),  # teams:write
        ("GET", "/secrets", "insufficient_scope"),  # ixora refuses: vault:read
        ("GET", "/auth/users", "insufficient_scope"),
        ("GET", "/test-only/unmapped", "route_unmapped"),
    ],
)
def test_member_matrix(
    client: TestClient,
    store: FakeStore,
    method: str,
    path: str,
    error_id: str | None,
) -> None:
    member = client.request(method, path, headers=_member(store))
    admin = client.request(method, path, headers=_admin(store))

    assert member.status_code == 403
    assert member.json().get("error_id") == error_id
    assert member.json()["detail"].startswith(
        "Insufficient permissions" if error_id != "route_unmapped" else method
    )
    assert admin.status_code == 200


def test_member_may_change_a_model_route_the_handler_then_gates(
    client: TestClient, store: FakeStore
) -> None:
    """``PUT /agents/*/model`` is components:write; the handler checks ownership."""
    assert client.put("/agents/x/model", headers=_member(store)).status_code == 200


def test_the_member_bundle_reaches_run_read_and_connection_routes(
    client: TestClient, store: FakeStore
) -> None:
    headers = _member(store)

    assert client.get("/agents", headers=headers).status_code == 200
    assert client.post("/agents/a/runs", headers=headers).status_code == 200
    assert client.post("/agents/a/runs/r/resume", headers=headers).status_code == 200
    assert client.get("/connections", headers=headers).status_code == 200
    explore = client.post("/connections/bob/prod-ro/explore", headers=headers)
    assert explore.status_code == 200
    a2a = client.post("/a2a/agents/a/v1/message:send", headers=headers)
    assert a2a.status_code == 200


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("DELETE", "/agents/x"),  # the handler allows only the owner
        ("DELETE", "/components/x"),  # agno allows only the owner
        ("GET", "/eval-runs"),
        ("POST", "/eval-runs"),
        ("GET", "/metrics"),
        ("POST", "/knowledge/content"),
        ("DELETE", "/learnings/x"),
    ],
)
def test_members_reach_their_own_data(
    client: TestClient, store: FakeStore, method: str, path: str
) -> None:
    """agno's user isolation and the handlers keep each to the caller's rows."""
    assert client.request(method, path, headers=_member(store)).status_code == 200


def test_a_revoked_or_expired_sign_in_key_ends_the_session(
    client: TestClient, store: FakeStore
) -> None:
    sid = store.person("bob")
    headers = _jwt("bob", "member", sid)
    del store.sessions[sid]  # logout, reset, or expiry

    response = client.get("/auth/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error_id"] == "session_revoked"


def test_a_disabled_user_is_refused(client: TestClient, store: FakeStore) -> None:
    headers = _member(store)
    store.disabled.add("bob")

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (
        401,
        "session_revoked",
    )


def test_a_role_change_makes_the_access_token_stale(
    client: TestClient, store: FakeStore
) -> None:
    sid = store.person("bob")
    headers = _jwt("bob", "member", sid)
    store.people["bob"] = (store.people["bob"][0], "admin")

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (401, "session_stale")


def test_a_database_error_refuses_rather_than_passing(
    client: TestClient, store: FakeStore
) -> None:
    headers = _member(store)
    store.error = OperationalError("SELECT", {}, Exception("down"))

    response = client.get("/auth/me", headers=headers)

    assert response.status_code == 503
    assert response.json()["error_id"] == "auth_unavailable"


def test_agno_answers_a_missing_or_foreign_jwt(client: TestClient) -> None:
    assert client.get("/auth/me").status_code == 401
    forged = {"Authorization": "Bearer eyJhbGciOiJIUzI1NiJ9.e30.x"}
    assert client.get("/auth/me", headers=forged).status_code == 401


# --------------------------------------------------------------------------
# Service accounts
# --------------------------------------------------------------------------


def test_a_service_account_acts_for_its_owner(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci-nightly", ["agents:read", "agents:run"])

    body = client.get("/auth/me", headers=headers).json()

    assert body["name"] == "bob"
    assert body["via"] == "sa:ci-nightly"
    assert body["user_id"] == "sa:ci-nightly"  # agno's data stays the account's
    assert body["credential_id"] == store.accounts["ci-nightly"].id
    assert client.post("/agents/a/runs", headers=headers).status_code == 200


def test_a_service_account_holds_only_its_own_scopes(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:run"])

    assert client.get("/agents", headers=headers).status_code == 200  # filtered list
    listing = client.get("/connections", headers=headers)
    assert listing.status_code == 403
    assert listing.json()["detail"] == (
        "Insufficient permissions. Required scope(s): connections:read"
    )


def test_a_per_agent_scope_reaches_only_that_agent(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "orders-portal", ["agents:order-status:run"])

    assert client.post("/agents/order-status/runs", headers=headers).status_code == 200
    resume = client.post("/agents/order-status/runs/r/resume", headers=headers)
    assert resume.status_code == 200
    assert client.post("/agents/other/runs", headers=headers).status_code == 403
    other = client.post("/agents/other/runs/r/resume", headers=headers)
    assert other.status_code == 403


def test_is_admin_comes_from_the_token_not_the_owner(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    """An admin's narrowly scoped token gets no admin reach."""
    narrow = _account(
        store, verifier, "reader", ["connections:read"], owner="admin", role="admin"
    )
    wide = _account(store, verifier, "ops", [ADMIN_SCOPE], owner="admin", role="admin")

    assert client.get("/auth/me", headers=narrow).json()["is_admin"] is False
    assert client.get("/test-only/unmapped", headers=narrow).status_code == 403
    assert client.get("/auth/me", headers=wide).json()["is_admin"] is True


def test_an_admins_narrow_token_gets_no_admin_reach_on_connections(
    add_auth: Callable[..., FastAPI],
    verifier: FakeVerifier,
    store: FakeStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the real connections router: an admin-owned token holding only
    ``connections:read`` is refused every owner's list, and the service sees a
    non-admin caller (which cannot name another owner's connection: 404)."""
    import connections.router as connections_router
    from connections.service import ConnectionNotFound

    seen: list[Principal] = []

    class _Service:
        def list(self, owner: Principal, *, all_owners: bool = False) -> list[Any]:
            seen.append(owner)
            return []

        def get(self, owner: Principal, ref: str) -> Any:
            seen.append(owner)
            raise ConnectionNotFound(f"Connection '{ref}' not found")

    monkeypatch.setattr(connections_router, "get_connections_service", _Service)
    app = FastAPI()
    app.include_router(connections_router.connections_router)
    client = TestClient(add_auth(app, verifier=verifier))
    headers = _account(
        store, verifier, "reader", ["connections:read"], owner="admin", role="admin"
    )

    everyone = client.get("/connections?all=true", headers=headers)
    assert (everyone.status_code, everyone.json()["error_id"]) == (
        403,
        "admin_required",
    )
    assert client.get("/connections", headers=headers).status_code == 200
    assert client.get("/connections/bob/prod-ro", headers=headers).status_code == 404
    assert [(p.name, p.is_admin) for p in seen] == [("admin", False)] * 2


def test_a_revoked_account_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:run"])
    del store.accounts["ci"]  # revoked; agno's cache still verifies it

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (401, "invalid_token")


def test_a_disabled_owner_stops_their_accounts(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:run"])
    row = store.accounts["ci"]
    store.accounts["ci"] = Owner(row.id, None, row.owner_id, "bob", "member", NOW)

    response = client.get("/auth/me", headers=headers)

    assert response.json()["error_id"] == "service_account_owner_disabled"


def test_an_account_beyond_its_owners_role_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    """The owner was demoted in SQL, bypassing the demote cascade."""
    headers = _account(
        store, verifier, "deploy", ["agents:write"], owner="carol", role="admin"
    )
    row = store.accounts["deploy"]
    store.accounts["deploy"] = Owner(
        row.id, None, row.owner_id, "carol", "member", None
    )

    response = client.get("/auth/me", headers=headers)

    assert response.json()["error_id"] == "service_account_exceeds_owner"


def test_an_expired_account_row_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:run"])
    row = store.accounts["ci"]
    store.accounts["ci"] = Owner(row.id, 1, row.owner_id, "bob", "member", None)

    assert client.get("/auth/me", headers=headers).json()["error_id"] == "invalid_token"


# --------------------------------------------------------------------------
# The mint guard
# --------------------------------------------------------------------------


def test_people_mint_and_the_body_reaches_agno(
    client: TestClient, store: FakeStore
) -> None:
    body = {"name": "ci-nightly", "scopes": [{"scope": "agents:run"}]}

    response = client.post("/service-accounts", headers=_member(store), json=body)

    assert response.status_code == 200
    assert response.json() == {"body": body}
    assert store.events == [("service_account.mint", "sa:ci-nightly", None)]


@pytest.mark.parametrize(
    "lifetime",
    [
        {"never_expires": True},
        {"never_expires": "true"},
        {"expires_in_days": 91},
        {"expires_in_days": "365"},
        {"expires_in_days": 30, "never_expires": 1},
    ],
)
def test_a_members_account_expires_within_90_days(
    client: TestClient, store: FakeStore, lifetime: dict[str, Any]
) -> None:
    body = {"name": "ci", **lifetime}

    response = client.post("/service-accounts", headers=_member(store), json=body)

    assert response.status_code == 403
    assert response.json()["error_id"] == "service_account_lifetime"
    assert store.events == []


@pytest.mark.parametrize(
    ("headers", "lifetime"),
    [
        (_member, {"expires_in_days": 90, "never_expires": False}),
        (_member, {}),
        (_admin, {"never_expires": True}),
        (_admin, {"expires_in_days": 3650}),
    ],
)
def test_lifetimes_within_the_cap_and_any_for_admins(
    client: TestClient,
    store: FakeStore,
    headers: Callable[[FakeStore], dict[str, str]],
    lifetime: dict[str, Any],
) -> None:
    response = client.post(
        "/service-accounts", headers=headers(store), json={"name": "ci", **lifetime}
    )

    assert response.status_code == 200


def test_a_revoke_agno_accepts_is_recorded(
    client: TestClient, store: FakeStore
) -> None:
    headers = _member(store)

    assert client.delete("/service-accounts/sa-1", headers=headers).status_code == 204
    assert (
        client.delete("/service-accounts/unknown", headers=headers).status_code == 404
    )

    assert store.events == [("service_account.revoke", None, "sa-1")]


# --------------------------------------------------------------------------
# A member's learning is their own
# --------------------------------------------------------------------------


def _learn(client: TestClient, headers: dict[str, str], body: Any) -> Any:
    response = client.post("/learnings", headers=headers, json=body)
    assert response.status_code == 200
    return json.loads(response.json()["body"])


def test_a_members_learning_is_stamped_with_their_id(
    client: TestClient, store: FakeStore
) -> None:
    body = {"learning_type": "learned_knowledge", "namespace": "ibmi"}

    assert _learn(client, _member(store), body) == {**body, "user_id": "bob"}


def test_a_service_accounts_learning_is_stamped_with_its_id(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["learnings:write"])

    assert _learn(client, headers, {"namespace": "ibmi"})["user_id"] == "sa:ci"


def test_a_named_user_id_is_left_for_agno_to_check(
    client: TestClient, store: FakeStore
) -> None:
    body = {"namespace": "ibmi", "user_id": "eve"}

    assert _learn(client, _member(store), body) == body


def test_an_admins_learning_may_be_shared(client: TestClient, store: FakeStore) -> None:
    body = {"namespace": "ibmi"}

    assert _learn(client, _admin(store), body) == body


def test_a_body_that_is_not_an_object_reaches_agno_unchanged(
    client: TestClient, store: FakeStore
) -> None:
    response = client.post("/learnings", headers=_member(store), content=b"not json")

    assert response.json() == {"body": "not json"}


def test_only_people_mint(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "minter", ["service_accounts:write"])

    response = client.post("/service-accounts", headers=headers, json={"name": "x"})

    assert (response.status_code, response.json()["error_id"]) == (403, "people_only")


def test_a_name_stays_with_its_first_owner(
    client: TestClient, store: FakeStore
) -> None:
    store.taken.add("ci")

    response = client.post(
        "/service-accounts", headers=_member(store), json={"name": "ci"}
    )

    assert response.status_code == 409
    assert response.json()["error_id"] == "service_account_name_taken"


def test_the_mint_guard_fails_closed(client: TestClient, store: FakeStore) -> None:
    headers = _member(store)

    def broken(name: str, owner: str) -> bool:
        raise OperationalError("SELECT", {}, Exception("down"))

    store.service_account_name_taken = broken  # type: ignore[method-assign]
    response = client.post("/service-accounts", headers=headers, json={"name": "ci"})

    assert (response.status_code, response.json()["error_id"]) == (
        503,
        "auth_unavailable",
    )


# --------------------------------------------------------------------------
# The scheduler loopback
# --------------------------------------------------------------------------


def _scheduled(owner: str | None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {INTERNAL}"}
    if owner is not None:
        headers["X-Schedule-Owner"] = quote(owner)
    return headers


def test_an_unowned_schedule_runs_as_the_scheduler(client: TestClient) -> None:
    assert client.post("/agents/a/runs", headers=_scheduled(None)).status_code == 200
    body = client.get("/auth/me", headers=_scheduled(None)).json()
    assert (body["name"], body["via"], body["user_id"]) == (
        "__scheduler__",
        "__scheduler__",
        "__scheduler__",
    )


@pytest.mark.parametrize("owner", ["bob", "sa:ci-nightly"])
def test_a_schedule_runs_for_its_active_owner(
    client: TestClient, store: FakeStore, verifier: FakeVerifier, owner: str
) -> None:
    _account(store, verifier, "ci-nightly", ["agents:run"])

    assert client.post("/agents/a/runs", headers=_scheduled(owner)).status_code == 200
    body = client.get("/auth/me", headers=_scheduled(owner)).json()
    assert (body["name"], body["via"], body["is_admin"]) == (
        "bob",
        "__scheduler__",
        False,
    )


@pytest.mark.parametrize("owner", ["carol", "sa:gone"])
def test_an_inactive_schedule_owner_is_refused(
    client: TestClient, store: FakeStore, owner: str
) -> None:
    response = client.post("/agents/a/runs", headers=_scheduled(owner))

    assert response.status_code == 401
    assert response.json()["error_id"] == "schedule_owner_inactive"


def test_a_revoked_accounts_schedule_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    _account(store, verifier, "ci-nightly", ["agents:run"])
    del store.accounts["ci-nightly"]

    response = client.post("/agents/a/runs", headers=_scheduled("sa:ci-nightly"))

    assert response.json()["error_id"] == "schedule_owner_inactive"


# --------------------------------------------------------------------------
# Public paths, WebSockets, mounts, none mode, boot
# --------------------------------------------------------------------------


def test_public_paths_need_no_credential(client: TestClient) -> None:
    assert client.get("/healthz").status_code == 200
    assert client.post("/auth/login").status_code == 200


def test_token_mode_refuses_websockets(client: TestClient) -> None:
    """agno checks a WebSocket's credential once; no ixora client uses one."""
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/workflows/ws"):
            pass

    assert closed.value.code == 1008


def test_scopes_apply_mount_relative_under_a_mount(
    add_auth: Callable[..., FastAPI],
    store: FakeStore,
    verifier: FakeVerifier,
) -> None:
    """``app.multi_main`` mounts each instance, with its own auth, at a prefix."""
    instance = FastAPI()
    _routes(instance)
    add_auth(instance, verifier=verifier)
    parent = FastAPI()
    parent.mount("/full", instance)
    client = TestClient(parent)
    headers = _account(store, verifier, "ci", ["agents:run"])

    assert client.post("/full/agents/a/runs", headers=headers).status_code == 200
    assert client.get("/full/registry", headers=headers).status_code == 403
    assert client.get("/full/connections", headers=headers).status_code == 403
    assert client.get("/full/test-only/unmapped", headers=headers).status_code == 403
    assert client.get("/full/healthz").status_code == 200


def test_none_mode_runs_as_the_local_admin(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = build_app(_routes)
    app.state.internal_service_token = INTERNAL
    client = TestClient(app, base_url="http://localhost:8000")

    body = client.get("/auth/me").json()
    assert (body["name"], body["is_admin"], body["user_id"]) == ("local", True, None)
    assert client.get("/test-only/unmapped").status_code == 200
    scheduled = client.get("/auth/me", headers=_scheduled(None)).json()
    assert (scheduled["name"], scheduled["is_admin"]) == ("__scheduler__", False)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/service-accounts"),
        ("DELETE", "/service-accounts/x"),
        ("POST", "/auth/login"),
        ("POST", "/auth/token"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/login-links"),
        ("GET", "/auth/users"),
        ("POST", "/auth/users/bob:disable"),
    ],
)
def test_none_mode_refuses_the_credential_routes(
    monkeypatch: pytest.MonkeyPatch,
    build_app: Callable[..., FastAPI],
    method: str,
    path: str,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    client = TestClient(build_app(_routes), base_url="http://localhost")
    response = client.request(method, path)

    assert (response.status_code, response.json()["error_id"]) == (409, "auth_disabled")


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "localhost:8000"},
        {"Host": "127.0.0.1"},
        {"Host": "[::1]:8000"},
        {"Host": "LOCALHOST:8000", "Origin": "http://localhost:3000"},
        {"Host": "127.0.0.1:8000", "Origin": "https://127.0.0.1"},
        {"Host": "localhost", "Origin": "http://[::1]:13000"},
    ],
)
def test_none_mode_serves_this_machine(
    monkeypatch: pytest.MonkeyPatch,
    build_app: Callable[..., FastAPI],
    headers: dict[str, str],
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    response = TestClient(build_app(_routes)).get("/auth/me", headers=headers)

    assert response.json()["name"] == "local"


@pytest.mark.parametrize(
    "headers",
    [
        # DNS rebinding: a name that resolves to this machine.
        {"Host": "evil.example:8000"},
        {"Host": "agentos-api:8000"},
        {"Host": "192.168.1.20:8000"},
        {"Host": "localhost.evil.example"},
        # A page elsewhere posting to localhost.
        {"Host": "localhost:8000", "Origin": "https://evil.example"},
        {"Host": "localhost:8000", "Origin": "http://localhost.evil.example"},
        {"Host": "localhost:8000", "Origin": "null"},
    ],
)
def test_none_mode_refuses_other_hosts_and_origins(
    monkeypatch: pytest.MonkeyPatch,
    build_app: Callable[..., FastAPI],
    headers: dict[str, str],
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    response = TestClient(build_app(_routes)).get(
        "/test-only/unmapped", headers=headers
    )

    assert (response.status_code, response.json()["error_id"]) == (403, "loopback_only")


def test_none_mode_websockets_serve_this_machine_only(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    client = TestClient(build_app(_routes))
    local = {"Host": "localhost:8000"}

    with client.websocket_connect("/workflows/ws", headers=local) as ws:
        assert ws.receive_json() == {"principal": False}
    for headers in ({"Host": "evil.example"}, {**local, "Origin": "https://x.example"}):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/workflows/ws", headers=headers):
                pass


@pytest.mark.parametrize("name", ["JWT_VERIFICATION_KEY", "JWT_JWKS_FILE"])
def test_boot_refuses_a_planted_jwt_key(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "planted")

    with pytest.raises(RuntimeError, match=name):
        bootstrap_auth()


def test_the_member_bundle_is_what_a_member_jwt_carries(
    client: TestClient, store: FakeStore
) -> None:
    import jwt

    token = issuer.issue("bob", "member", uuid4())
    claims = jwt.decode(token, options={"verify_signature": False})

    assert claims["scopes"] == ROLE_SCOPES["member"]


def test_without_agnos_verification_nothing_passes(
    build_app: Callable[..., FastAPI], store: FakeStore
) -> None:
    """The caller middleware needs agno to have verified a credential; it
    never authenticates a bearer itself."""
    client = TestClient(build_app(_routes))

    response = client.get("/auth/me", headers=_member_unverified())

    assert response.status_code == 401
    assert response.json()["error_id"] == "authentication_required"
    assert client.get("/healthz").status_code == 200


def _member_unverified() -> dict[str, str]:
    return {"Authorization": "Bearer not-checked-by-anyone"}
