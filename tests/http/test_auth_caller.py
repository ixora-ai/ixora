"""``CallerMiddleware`` behind agno's real ``AuthMiddleware``, as in token mode.

Access JWTs are signed by :mod:`auth.issuer` against a throwaway vault key;
service-account tokens go through a stand-in for agno's verifier; the principal
store is an in-memory fake, and agno's role store (which agno's gate and the
caller middleware both read) is on a throwaway SQLite database.
``tests/integration/test_principals.py`` and ``test_service_account_sql.py``
run the store's SQL against Postgres.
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
from agno.os.authz import Authorization
from agno.run.authorization import AUTHORIZATION_HEADER
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from starlette.websockets import WebSocketDisconnect

import auth.caller as caller
from auth import issuer
from auth.bootstrap import bootstrap_auth
from auth.context import current_principal
from auth.principals import Principal
from auth.roles import MEMBER_V1, MEMBER_V4, TEMPLATES, missing, role_scopes
from auth.scopes import ADMIN_SCOPE
from auth.service_accounts import Owner, scheduler_account
from tests.http.conftest import INTERNAL_TOKEN as INTERNAL
from tests.fakes.audit_sink import RecordingSink
from tests.http.conftest import FakeStore, FakeVerifier

NOW = datetime(2026, 9, 23, tzinfo=UTC)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, roles: Authorization) -> FakeStore:
    fake = FakeStore(roles)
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

    # An agno route (sessions:read) that shows the scopes its handler sees.
    @app.get("/sessions")
    def _sessions(request: Request) -> dict[str, Any]:
        return {"scopes": request.state.scopes}

    @app.delete("/service-accounts/{account_id}", status_code=204)
    def _revoke(account_id: str) -> None:
        if account_id == "unknown":
            raise HTTPException(404)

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
        ("DELETE", "/approvals/{approval_id}"),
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
        ("POST", "/teams/{team_id}/runs"),
        ("POST", "/agents/{agent_id}/runs/{run_id}/resume"),
        ("POST", "/a2a/agents/{agent_id}"),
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


def _jwt(name: str, role: str, sid: str) -> dict[str, str]:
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
    role: str = "member",
    account_role: str | None = None,
) -> dict[str, str]:
    """A service-account token ``name`` owned by ``owner`` (holding role
    ``account_role``; none: minted before roles)."""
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
    store.accounts[name] = Owner(
        account.id, None, owner_id, owner, owner_role, None, account_role, scopes
    )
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
        ("DELETE", "/approvals/x", None),  # agno refuses: approvals:delete
        ("DELETE", "/teams/x", None),  # teams:delete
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
    # Template version 5: Studio's builder lists the registry.
    assert client.get("/registry", headers=headers).status_code == 200
    assert client.post("/metrics/refresh", headers=headers).status_code == 200
    assert client.post("/agents/a/runs/r/resume", headers=headers).status_code == 200
    assert client.get("/connections", headers=headers).status_code == 200
    explore = client.post("/connections/bob/prod-ro/explore", headers=headers)
    assert explore.status_code == 200
    a2a = client.post("/a2a/agents/a", headers=headers)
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
    store.set_role("bob", "admin")

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (401, "session_stale")


def test_a_person_without_a_role_is_refused(
    client: TestClient, store: FakeStore
) -> None:
    sid = store.person("bob")
    headers = _jwt("bob", "member", sid)
    store.people["bob"] = (store.people["bob"][0], None)  # type: ignore[assignment]

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (403, "no_role")
    assert "ixora users role bob <role>" in response.json()["detail"]


def test_a_members_handler_sees_the_role_scopes(
    client: TestClient, store: FakeStore, roles: Authorization
) -> None:
    """A member's token carries no scopes; agno's role plane admits them, and
    the caller middleware puts the role's scopes where agno's handlers and
    gates read them."""
    member = client.get("/sessions", headers=_member(store))
    admin = client.get("/sessions", headers=_admin(store))

    assert member.status_code == 200
    assert member.json()["scopes"] == TEMPLATES["member"].scopes
    assert admin.json()["scopes"] == [ADMIN_SCOPE]  # the token's, unchanged

    # A role edit applies on the next request, with the same token.
    roles.set_role_scopes("role:member", ["agents:read"])
    headers = _member(store, "carol")
    assert client.get("/sessions", headers=headers).status_code == 403
    assert client.get("/agents", headers=headers).status_code == 200


def test_a_custom_role_decides_ixora_and_agno_routes(
    client: TestClient, store: FakeStore, roles: Authorization
) -> None:
    roles.set_role_scopes(
        "role:ops", ["connections:read", "agents:order-status:run"], name="ops"
    )
    headers = _jwt("devuser", "ops", store.person("devuser", "ops"))

    assert client.get("/connections", headers=headers).status_code == 200
    assert client.post("/connections/devuser/x/explore", headers=headers).json()[
        "error_id"
    ] == ("insufficient_scope")
    assert client.post("/agents/order-status/runs", headers=headers).status_code == 200
    assert client.post("/agents/other/runs", headers=headers).status_code == 403
    resume = client.post("/agents/order-status/runs/r/resume", headers=headers)
    assert resume.status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("path", ["/authz/roles", "/authz/subjects/bob/role"])
def test_agnos_role_api_is_read_only(
    client: TestClient, store: FakeStore, method: str, path: str
) -> None:
    for headers in (_admin(store), _member(store)):
        response = client.request(method, path, headers=headers)
        assert (response.status_code, response.json()["error_id"]) == (
            403,
            "authz_read_only",
        )


def test_agnos_role_api_reads_are_admin_only(
    client: TestClient, store: FakeStore
) -> None:
    member = client.get("/authz/roles", headers=_member(store))
    assert (member.status_code, member.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )
    # An admin passes the gate (this test app mounts no /authz route).
    assert client.get("/authz/roles", headers=_admin(store)).status_code == 404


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
        def list(self, owner: Principal, **_: Any) -> list[Any]:
            seen.append(owner)
            return []

        def get(self, owner: Principal, ref: str, scope: str | None = None) -> Any:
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
    store.accounts["ci"] = Owner(
        row.id, None, row.owner_id, "bob", "member", NOW, None, row.scopes
    )

    response = client.get("/auth/me", headers=headers)

    assert response.json()["error_id"] == "service_account_owner_disabled"


def test_an_account_beyond_its_owners_role_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    """The owner's role no longer grants what the account stores."""
    headers = _account(
        store, verifier, "deploy", ["agents:write"], owner="carol", role="admin"
    )
    row = store.accounts["deploy"]
    store.accounts["deploy"] = Owner(
        row.id, None, row.owner_id, "carol", "member", None, None, row.scopes
    )

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (
        401,
        "service_account_exceeds_role",
    )


def test_an_account_follows_its_owners_role_as_edited(
    client: TestClient,
    store: FakeStore,
    verifier: FakeVerifier,
    roles: Authorization,
) -> None:
    headers = _account(store, verifier, "ci", ["agents:read", "metrics:read"])
    assert client.get("/auth/me", headers=headers).status_code == 200

    roles.set_role_scopes("role:member", [s for s in MEMBER_V1 if s != "metrics:read"])

    response = client.get("/auth/me", headers=headers)
    assert response.json()["error_id"] == "service_account_exceeds_role"


def test_an_account_stays_within_its_own_role(
    client: TestClient,
    store: FakeStore,
    verifier: FakeVerifier,
    roles: Authorization,
) -> None:
    """An account that holds a role is bounded by it as well as by its
    owner's: the stored scopes left over from before a role edit are refused
    (a resync stores the new meet; this is the window before it)."""
    roles.set_role_scopes("role:runner", ["agents:read", "agents:run"], name="runner")
    headers = _account(
        store, verifier, "ci", ["agents:read", "agents:run"], account_role="runner"
    )
    assert client.post("/agents/a/runs", headers=headers).status_code == 200

    roles.set_role_scopes("role:runner", ["agents:read"])

    response = client.post("/agents/a/runs", headers=headers)
    assert (response.status_code, response.json()["error_id"]) == (
        401,
        "service_account_exceeds_role",
    )
    assert "`ixora sa role ci <role>`" in response.json()["detail"]


def test_an_account_minted_before_roles_has_only_its_owners_bound(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "legacy", ["agents:run", "metrics:read"])

    assert client.post("/agents/a/runs", headers=headers).status_code == 200


def test_an_account_whose_owner_holds_no_role_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:read"])
    row = store.accounts["ci"]
    store.accounts["ci"] = Owner(
        row.id, None, row.owner_id, "bob", None, None, None, row.scopes
    )

    response = client.get("/auth/me", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (403, "no_role")
    assert "bob, holds no role" in response.json()["detail"]


def test_an_expired_account_row_is_refused(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    headers = _account(store, verifier, "ci", ["agents:run"])
    row = store.accounts["ci"]
    store.accounts["ci"] = Owner(
        row.id, 1, row.owner_id, "bob", "member", None, None, row.scopes
    )

    assert client.get("/auth/me", headers=headers).json()["error_id"] == "invalid_token"


# --------------------------------------------------------------------------
# agno's service-account routes: mint refused, revoke recorded
# --------------------------------------------------------------------------


@pytest.mark.parametrize("caller", ["member", "admin", "account"])
def test_agnos_mint_is_refused_for_every_caller(
    client: TestClient, store: FakeStore, verifier: FakeVerifier, caller: str
) -> None:
    """An account holds a role: ``POST /auth/service-accounts`` mints it. agno's
    own mint would store raw scopes and no role."""
    headers = {
        "member": lambda: _member(store),
        "admin": lambda: _admin(store),
        "account": lambda: _account(
            store, verifier, "minter", ["service_accounts:write"]
        ),
    }[caller]()
    body = {"name": "ci", "scopes": [{"scope": "agents:run"}]}

    response = client.post("/service-accounts", headers=headers, json=body)

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "service_account_mint_moved",
    )
    assert "POST /auth/service-accounts" in response.json()["detail"]
    assert store.events == []


_ACCOUNT_WRITES = [
    ("PATCH", ""),
    ("PATCH", "/"),
    ("POST", "/tokens"),
    ("POST", "/tokens/t1/rotate"),
    ("DELETE", "/tokens/t1"),
]


@pytest.mark.parametrize("account", ["sa-1", scheduler_account()._id])
@pytest.mark.parametrize(("method", "path"), _ACCOUNT_WRITES)
def test_agnos_other_account_writes_are_refused(
    client: TestClient, store: FakeStore, account: str, method: str, path: str
) -> None:
    """agno can suspend an account and give it named tokens; ixora's own mint,
    role and revoke are the only writes, and a token revoke is not recorded as
    an account's."""
    response = client.request(
        method, f"/service-accounts/{account}{path}", headers=_admin(store)
    )

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "service_account_write_refused",
    )
    assert store.events == []


@pytest.mark.parametrize(("method", "path"), _ACCOUNT_WRITES)
def test_none_mode_refuses_agnos_other_account_writes_too(
    monkeypatch: pytest.MonkeyPatch,
    build_app: Callable[..., FastAPI],
    method: str,
    path: str,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    client = TestClient(build_app(_routes), base_url="http://localhost")

    response = client.request(method, f"/service-accounts/sa-1{path}")

    assert response.json()["error_id"] == "service_account_write_refused"


def test_a_revoke_agno_accepts_is_recorded(
    client: TestClient, store: FakeStore
) -> None:
    headers = _member(store)

    assert client.delete("/service-accounts/sa-1", headers=headers).status_code == 204
    assert (
        client.delete("/service-accounts/unknown", headers=headers).status_code == 404
    )

    assert store.events == [("service_account.revoke", "sa-1")]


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


def test_a_schedule_stops_once_its_owners_role_loses_the_scope(
    client: TestClient, store: FakeStore, roles: Authorization
) -> None:
    """The caller middleware re-checks the owner's role on each firing. agno
    re-checks only an owner who holds a stored role, on a schedule that saved
    no authority."""
    store.person("bob")
    assert client.post("/agents/a/runs", headers=_scheduled("bob")).status_code == 200

    roles.set_role_scopes("role:member", [s for s in MEMBER_V1 if s != "agents:run"])

    response = client.post("/agents/a/runs", headers=_scheduled("bob"))
    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "schedule_owner_denied",
    )
    assert response.json()["detail"] == (
        "Schedule owner 'bob' no longer holds agents:run for POST /agents/a/runs."
    )
    # ixora's own routes too.
    roles.set_role_scopes("role:member", ["agents:run"])
    listing = client.get("/connections", headers=_scheduled("bob"))
    assert listing.json()["error_id"] == "schedule_owner_denied"


def test_an_accounts_schedule_runs_on_its_stored_scopes(
    client: TestClient, store: FakeStore, verifier: FakeVerifier
) -> None:
    _account(store, verifier, "reader", ["agents:read"])
    _account(store, verifier, "runner", ["agents:run"])

    denied = client.post("/agents/a/runs", headers=_scheduled("sa:reader"))
    assert (denied.status_code, denied.json()["error_id"]) == (
        403,
        "schedule_owner_denied",
    )
    assert "'sa:reader' no longer holds agents:run" in denied.json()["detail"]
    ran = client.post("/agents/a/runs", headers=_scheduled("sa:runner"))
    assert ran.status_code == 200


def test_an_accounts_schedule_stays_within_its_roles(
    client: TestClient,
    store: FakeStore,
    verifier: FakeVerifier,
    roles: Authorization,
) -> None:
    roles.set_role_scopes("role:runner", ["agents:read"], name="runner")
    _account(store, verifier, "ci", ["agents:run"], account_role="runner")

    response = client.post("/agents/a/runs", headers=_scheduled("sa:ci"))

    assert (response.status_code, response.json()["error_id"]) == (
        401,
        "service_account_exceeds_role",
    )


def test_an_admins_schedule_passes_the_owner_check(
    client: TestClient, store: FakeStore
) -> None:
    store.person("admin", "admin")

    assert client.post("/agents/a/runs", headers=_scheduled("admin")).status_code == 200


def _saved(owner: str, scopes: list[str], **marks: Any) -> dict[str, str]:
    """A firing that carries the authority agno saved with the schedule or
    Routine when ``owner`` wrote it (``scopes``: what their request held)."""
    snapshot = {
        "context": {"principal_id": owner, "scopes": scopes},
        "service_account": False,
        "enforce_tools": True,
        "saved": True,
        **marks,
    }
    return {**_scheduled(owner), AUTHORIZATION_HEADER: json.dumps(snapshot)}


@pytest.mark.parametrize(
    "marks",
    [{"scheduled": True}, {"company_routine": True, "company_routine_id": "r1"}],
    ids=["schedule", "routine"],
)
@pytest.mark.parametrize(
    "path",
    [
        "/agents/miniagent/runs",
        "/agents/platform-builder/runs",
        "/teams/superagent/runs",
    ],
)
def test_a_members_work_saved_on_a_built_in_component_keeps_running(
    client: TestClient,
    store: FakeStore,
    roles: Authorization,
    marks: dict[str, Any],
    path: str,
) -> None:
    """A member's Routine or schedule saved before agno 3.3 targets Mini Agent
    with the scopes the member held then (``agents:run``). agno lets that
    saved authority reach Mini Agent; the caller middleware asks the owner's
    role as it is now, which names each built-in since template version 4.
    Without those scopes the firing is refused."""
    store.person("bob")
    saved = _saved("bob", ["agents:run", "teams:run"], **marks)

    assert client.post(path, headers=saved).status_code == 200

    roles.set_role_scopes(
        "role:member", sorted(set(TEMPLATES["member"].scopes) - set(MEMBER_V4))
    )
    response = client.post(path, headers=saved)
    assert response.status_code == 403
    if path == "/agents/miniagent/runs":
        # agno passes Mini Agent on the saved scopes; ixora's check refuses.
        assert response.json() == {
            "error_id": "schedule_owner_denied",
            "detail": "Schedule owner 'bob' no longer holds agents:run for "
            "POST /agents/miniagent/runs.",
        }
    assert client.post("/agents/a/runs", headers=saved).status_code == 200


def test_a_member_role_stored_by_agno_3_2_upgrades_to_template_version_4(
    roles: Authorization,
) -> None:
    """The first boot on agno 3.3 (``auth.roles.reconcile_templates``): the
    role's rows still name ``products``. agno reads them back as ``goals``,
    the boot adds only version 4's scopes, and the role is the template."""
    import auth.roles

    db = auth.roles.get_postgres_db()  # the fixture's SQLite database
    slug = "role:member"
    earlier = sorted(set(TEMPLATES["member"].scopes) - set(MEMBER_V4))
    roles.set_role_scopes(slug, earlier)
    for action in ("read", "write", "delete"):
        db.delete_authz_policy(role=slug, resource="goals/*", action=action)
        db.upsert_authz_policy(
            role=slug, resource="products/*", action=action, effect="allow"
        )

    current = roles.get_role_scopes(slug)
    assert sorted(current) == earlier
    assert missing(current, sorted(MEMBER_V4)) == sorted(MEMBER_V4)

    roles.set_role_scopes(slug, sorted({*current, *MEMBER_V4}))

    assert sorted(roles.get_role_scopes(slug)) == TEMPLATES["member"].scopes
    assert not [row for row in db.get_authz_policies([slug]) if "products" in row[1]]


def test_a_schedule_on_a_built_in_agent_needs_a_saved_authority(
    client: TestClient, store: FakeStore
) -> None:
    """agno's rule since 3.3, for every owner: with no authority saved, nobody
    can be shown to hold the built-in's own scope."""
    store.person("bob")

    response = client.post("/agents/miniagent/runs", headers=_scheduled("bob"))

    assert response.status_code == 403
    assert response.json() == {
        "detail": "Insufficient permissions for scheduled target"
    }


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


def test_auth_refused_logs_escape_the_path(
    client: TestClient, store: FakeStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A percent-decoded newline in the path cannot start a forged log line
    (the WebSocket refusal needs no credential). Over HTTP, agno answers 404
    to a path with a control character before it reads the credential, so
    the caller middleware never sees one."""
    forged = "/x%0AINFO auth.principals: forged"
    with caplog.at_level("WARNING", logger="auth.caller"):
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(forged):
                pass
        assert client.get("/secrets%0Ax", headers=_member(store)).status_code == 404
    refused = [
        r.getMessage() for r in caplog.records if "auth_refused" in r.getMessage()
    ]
    assert len(refused) == 1, refused
    assert all("\n" not in line for line in refused)


def test_scopes_apply_mount_relative_under_a_mount(
    add_auth: Callable[..., FastAPI],
    store: FakeStore,
    verifier: FakeVerifier,
) -> None:
    """An app mounted at a prefix, with its own auth."""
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
        ("DELETE", "/service-accounts/x"),
        ("POST", "/auth/login"),
        ("POST", "/auth/token"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/login-links"),
        ("GET", "/auth/users"),
        ("POST", "/auth/users/bob:disable"),
        ("GET", "/auth/roles"),
        ("POST", "/auth/roles"),
        ("POST", "/auth/roles/member:reset"),
        ("GET", "/auth/service-accounts"),
        ("PATCH", "/auth/service-accounts/ci"),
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


def test_none_mode_refuses_agnos_mint_too(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    client = TestClient(build_app(_routes), base_url="http://localhost")

    response = client.post("/service-accounts", json={"name": "ci"})

    assert response.json()["error_id"] == "service_account_mint_moved"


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


def test_none_mode_serves_agnos_own_in_process_requests(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    """agno starts a Company Task's run through an in-process ASGI transport,
    whose Host is not a loopback name; its internal token is what admits it,
    as the scheduler. Without the token the same Host is refused."""
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = build_app(_routes)
    app.state.internal_service_token = INTERNAL
    client = TestClient(app, base_url="http://company")

    task_run = client.get("/auth/me", headers=_scheduled("local"))
    assert (task_run.status_code, task_run.json()["name"]) == (200, "__scheduler__")
    for headers in ({}, {"Authorization": "Bearer not-the-token"}):
        response = client.get("/auth/me", headers=headers)
        assert (response.status_code, response.json()["error_id"]) == (
            403,
            "loopback_only",
        )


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


def test_only_an_admins_jwt_carries_a_scope(
    client: TestClient, store: FakeStore
) -> None:
    import jwt

    def claims(role: str) -> dict[str, Any]:
        token = issuer.issue("bob", role, uuid4())
        return jwt.decode(token, options={"verify_signature": False})

    assert (claims("member")["scopes"], claims("member")["role"]) == ([], "member")
    assert claims("ops")["scopes"] == []
    assert claims("admin")["scopes"] == [ADMIN_SCOPE]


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


# --------------------------------------------------------------------------
# Decision trail: one row per authenticated request
# --------------------------------------------------------------------------


@pytest.fixture
def trail(
    add_auth: Callable[..., FastAPI], verifier: FakeVerifier, store: FakeStore
) -> tuple[TestClient, RecordingSink]:
    """An app with the error handlers and routes ixora's own routes have, and
    a recording sink where AgentOS puts the sink of ``Authorization(audit=)``."""
    from fastapi import APIRouter

    from app.errors import ApiError, ApiRoute, install_error_handlers

    app = FastAPI()
    install_error_handlers(app)
    _routes(app)
    app.state.internal_service_token = INTERNAL

    ixora_routes = APIRouter(route_class=ApiRoute)

    @ixora_routes.get("/connections/refused")
    def _refused() -> None:
        raise ApiError(403, "not_yours", "That connection is not yours")

    @ixora_routes.get("/connections/gone")
    def _gone() -> None:
        raise ApiError(404, "connection_not_found", "No such connection")

    app.include_router(ixora_routes)

    @app.get("/connections/plain-refusal")
    def _plain() -> None:
        raise ApiError(403, "agno_style", "Refused outside an ApiRoute")

    @app.get("/connections/boom")
    def _boom() -> None:
        raise RuntimeError("boom")

    sink = RecordingSink()
    app.state.authz_audit = sink
    add_auth(app, verifier=verifier)
    return TestClient(app, raise_server_exceptions=False), sink


def _jti(headers: dict[str, str]) -> str:
    import jwt

    token = headers["Authorization"].removeprefix("Bearer ")
    return str(jwt.decode(token, options={"verify_signature": False})["jti"])


def test_a_members_allowed_request_to_an_ixora_route_is_one_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail
    headers = _member(store)

    assert client.get("/connections", headers=headers).status_code == 200

    assert sink.decisions() == [
        ("access.allowed", "bob", "GET /connections", ["connections:read"], None)
    ]
    # The token reference is the JWT's jti: the row links to the token.
    assert {e.metadata["token"] for e in sink.events} == {_jti(headers)}


def test_a_refusal_by_the_middleware_is_a_denied_row_with_its_error_id(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail

    assert client.get("/secrets", headers=_member(store)).status_code == 403

    assert sink.decisions() == [
        (
            "access.denied",
            "bob",
            "GET /secrets",
            ["vault:read"],
            "insufficient_scope",
        )
    ]
    # The row carries the scopes that were held, for the admin who reads it.
    [row] = [e for e in sink.events if e.action == "access.denied"]
    assert "agents:read" in row.metadata["scopes"]


def test_a_members_request_to_an_agno_route_is_agnos_row_alone(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail

    assert client.get("/agents", headers=_member(store)).status_code == 200

    assert sink.decisions() == [
        ("access.allowed", "bob", "GET /agents", ["agents:read"], None)
    ]
    # agno's gate wrote it, before the role's scopes were materialized.
    assert [e.metadata["scopes"] for e in sink.events] == [[]]


def test_an_agno_route_refused_after_agnos_gate_has_both_rows(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """agno admits the request; the caller middleware then finds the sign-in
    revoked."""
    client, sink = trail
    headers = _member(store)
    store.sessions.clear()

    assert client.get("/agents", headers=headers).status_code == 401

    assert sink.decisions() == [
        ("access.allowed", "bob", "GET /agents", ["agents:read"], None),
        ("access.denied", "bob", "GET /agents", ["agents:read"], "session_revoked"),
    ]


def test_a_service_accounts_request_is_ixoras_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore, verifier: FakeVerifier
) -> None:
    client, sink = trail
    headers = _account(store, verifier, "ci", ["agents:read"])

    assert client.get("/agents", headers=headers).status_code == 200

    assert sink.decisions() == [
        ("access.allowed", "sa:ci", "GET /agents", ["agents:read"], None)
    ]
    # No claims: the reference is a hash of the token, not a jti.
    assert len(sink.events[0].metadata["token"]) == 12


def test_a_service_account_refused_by_the_middleware_is_a_denied_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore, verifier: FakeVerifier
) -> None:
    client, sink = trail
    headers = _account(store, verifier, "ci", ["agents:read"])

    assert client.get("/connections", headers=headers).status_code == 403

    assert sink.decisions() == [
        (
            "access.denied",
            "sa:ci",
            "GET /connections",
            ["connections:read"],
            "insufficient_scope",
        )
    ]


def test_a_scheduled_run_is_the_owners_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """The row names the schedule's owner, not ``__scheduler__``."""
    client, sink = trail
    store.person("bob")

    response = client.post(
        "/agents/a/runs",
        headers={
            "Authorization": f"Bearer {INTERNAL}",
            "X-Schedule-Owner": "bob",
        },
    )

    assert response.status_code == 200
    assert sink.decisions() == [
        (
            "access.allowed",
            "bob",
            "POST /agents/a/runs",
            ["agents:run"],
            None,
        )
    ]


def test_a_scheduled_runs_row_holds_the_owners_scopes(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """The owner's scopes decided the request, so the row records them."""
    client, sink = trail
    store.person("bob")
    headers = {"Authorization": f"Bearer {INTERNAL}", "X-Schedule-Owner": "bob"}

    response = client.post("/agents/a/runs", headers=headers)

    assert response.status_code == 200
    [row] = [e for e in sink.events if e.action == "access.allowed"]
    assert row.actor == "bob"
    assert row.metadata["scopes"] == role_scopes("member")


@pytest.mark.parametrize(
    ("method", "path", "required"),
    [
        ("GET", "/auth/me", []),
        ("POST", "/mcp", []),
        ("GET", "/test-only/unmapped", [ADMIN_SCOPE]),
    ],
)
def test_a_route_with_no_scope_is_ixoras_row_with_the_policys_scopes(
    trail: tuple[TestClient, RecordingSink],
    store: FakeStore,
    method: str,
    path: str,
    required: list[str],
) -> None:
    client, sink = trail

    client.request(method, path, headers=_admin(store))

    assert sink.decisions() == [
        ("access.allowed", "admin", f"{method} {path}", required, None)
    ]


def test_a_unmapped_route_is_denied_to_a_member_with_its_error_id(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail

    client.get("/test-only/unmapped", headers=_member(store))

    assert sink.decisions() == [
        (
            "access.denied",
            "bob",
            "GET /test-only/unmapped",
            [ADMIN_SCOPE],
            "route_unmapped",
        )
    ]


def test_a_write_to_agnos_role_api_is_a_denied_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail

    assert client.post("/authz/roles", headers=_admin(store)).status_code == 403

    assert sink.decisions() == [
        (
            "access.denied",
            "admin",
            "POST /authz/roles",
            [ADMIN_SCOPE],
            "authz_read_only",
        )
    ]


def test_a_filesystem_request_without_agents_read_is_one_denied_row(
    trail: tuple[TestClient, RecordingSink],
    store: FakeStore,
    verifier: FakeVerifier,
) -> None:
    """agno's gate asks no scope there and keeps no row; the caller
    middleware asks ``agents:read`` and records the refusal."""
    client, sink = trail
    headers = _account(store, verifier, "ci", ["sessions:read"], owner="devuser")

    response = client.get("/filesystem/files", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "insufficient_scope",
    )
    assert sink.decisions() == [
        (
            "access.denied",
            "sa:ci",
            "GET /filesystem/files",
            ["agents:read"],
            "insufficient_scope",
        ),
    ]


def test_a_handlers_403_is_a_denied_row_with_its_error_id(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """The route's own refusal, on ``ApiRoute`` and through the app's
    ``HTTPException`` handler."""
    client, sink = trail
    headers = _member(store)

    assert client.get("/connections/refused", headers=headers).status_code == 403
    assert client.get("/connections/plain-refusal", headers=headers).status_code == 403

    assert [(d[0], d[2], d[4]) for d in sink.decisions()] == [
        ("access.denied", "GET /connections/refused", "not_yours"),
        ("access.denied", "GET /connections/plain-refusal", "agno_style"),
    ]


def test_any_other_status_is_allowed(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """The decision is about access: a 404 the handler answers passed the gate."""
    client, sink = trail

    assert client.get("/connections/gone", headers=_member(store)).status_code == 404

    assert [(d[0], d[2]) for d in sink.decisions()] == [
        ("access.allowed", "GET /connections/gone")
    ]


def test_a_request_that_fails_inside_the_app_still_has_its_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    """The 500 is answered by an outer middleware, so the response never
    passes the caller middleware: the row is written as the error leaves it."""
    client, sink = trail

    assert client.get("/connections/boom", headers=_member(store)).status_code == 500

    assert [(d[0], d[2]) for d in sink.decisions()] == [
        ("access.allowed", "GET /connections/boom")
    ]


def test_a_request_without_a_credential_or_with_a_bad_jwt_has_no_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail
    expired = issuer.issue("bob", "member", UUID(store.person("bob")))
    import jwt

    claims = jwt.decode(expired, options={"verify_signature": False})
    stale = jwt.encode(
        {**claims, "exp": claims["iat"] - 10},
        issuer.signing_keys()[0],
        algorithm="HS256",
    )

    assert client.get("/agents").status_code == 401
    assert (
        client.get("/agents", headers={"Authorization": f"Bearer {stale}"}).status_code
        == 401
    )
    assert (
        client.get("/agents", headers={"Authorization": "Bearer junk"}).status_code
        == 401
    )

    assert sink.events == []


def test_public_paths_and_preflights_have_no_row(
    trail: tuple[TestClient, RecordingSink], store: FakeStore
) -> None:
    client, sink = trail

    assert client.get("/healthz").status_code == 200
    assert client.post("/auth/login").status_code == 200
    # A preflight is not a request for the route, even with a credential.
    client.options("/agents", headers=_member(store))

    assert sink.events == []


def test_the_caller_middleware_alone_records_nothing_for_an_unverified_bearer(
    build_app: Callable[..., FastAPI],
) -> None:
    """No credential agno verified: a 401 the caller middleware answers is
    not a decision about anyone."""
    app = build_app(_routes)
    sink = RecordingSink()
    app.state.authz_audit = sink

    response = TestClient(app).get("/auth/me", headers=_member_unverified())

    assert response.status_code == 401
    assert sink.events == []


def test_none_mode_records_nothing(
    monkeypatch: pytest.MonkeyPatch, build_app: Callable[..., FastAPI]
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    app = build_app(_routes)
    sink = RecordingSink()
    app.state.authz_audit = sink

    response = TestClient(app).get("/auth/me", headers={"Host": "localhost:8000"})

    assert response.status_code == 200
    assert sink.events == []
