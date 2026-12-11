"""Roles and the service accounts that hold them, end to end on Postgres.

Through the ``stack`` fixture: ixora's ``/auth/roles``,
``/auth/service-accounts`` and ``/auth/users`` routes, agno's real
service-account verifier and a stand-in for agno's run route, behind agno's
``AuthMiddleware`` and ixora's caller middleware. Covers role CRUD and every
guard, minting and setting an account's role, each resync trigger (role edit,
reset, owner role change, boot), the use-time ceiling and its eviction,
accounts minted before roles, agno's change trail, and the escalation paths a
member or a service account might try.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.db.schemas.service_accounts import ServiceAccount
from agno.os.service_accounts import generate_token
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.engine import Engine

from auth.roles import MEMBER_V1, TEMPLATES, grouping, role_slug, role_store
from auth.scopes import ADMIN_ONLY_SCOPES, ADMIN_SCOPE
from auth.service_accounts import resync_service_accounts
from db.tables import role_templates, service_account_roles

PASSWORD = "correct horse battery"
OPS = ["agents:read", "agents:run", "connections:read"]
# The member role as shipped: every template version.
MEMBER = TEMPLATES["member"].scopes


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _admin(stack: SimpleNamespace) -> dict[str, str]:
    response = stack.client.post("/auth/token", headers=_bearer(stack.admin_key))
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


def _join(
    client: TestClient, admin: dict[str, str], name: str, role: str = "member"
) -> dict[str, str]:
    code = client.post(
        "/auth/users", json={"name": name, "role": role}, headers=admin
    ).json()["code"]
    signed = client.post("/auth/login", json={"code": code, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def _create(
    client: TestClient, admin: dict[str, str], name: str, scopes: list[str]
) -> dict[str, Any]:
    created = client.post(
        "/auth/roles", json={"name": name, "scopes": scopes}, headers=admin
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


def _mint(
    client: TestClient, headers: dict[str, str], name: str, role: str, **body: Any
) -> tuple[dict[str, Any], dict[str, str]]:
    """Mint ``name`` holding ``role``: its view and its token's headers."""
    minted = client.post(
        "/auth/service-accounts",
        json={"name": name, "role": role, **body},
        headers=headers,
    )
    assert minted.status_code == 201, minted.text
    view: dict[str, Any] = minted.json()
    return view, _bearer(view["token"])


def _refusal(response: Any) -> tuple[int, str]:
    return response.status_code, response.json().get("error_id")


def _stored(engine: Engine, name: str) -> list[str]:
    """The stored scopes of the unrevoked account ``name``."""
    with engine.connect() as conn:
        scopes = conn.execute(
            text(
                "SELECT scopes FROM ai.agno_service_accounts "
                "WHERE name = :name AND revoked_at IS NULL"
            ),
            {"name": name},
        ).scalar_one()
    return list(scopes)


def _changes(engine: Engine) -> list[tuple[str | None, str, str, Any, Any]]:
    """agno's change trail: (actor, action, target, before, after)."""
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT actor, action, target, before, after FROM ai.agno_authz_audit")
        ).all()
    return [
        (
            actor,
            action,
            target,
            None if before is None else json.loads(before),
            None if after is None else json.loads(after),
        )
        for actor, action, target, before, after in rows
    ]


def _run(client: TestClient, headers: dict[str, str]) -> int:
    """A call agno gates on ``agents:run``."""
    return client.post("/agents/order-status/runs", headers=headers).status_code


# --------------------------------------------------------------------------
# Role CRUD
# --------------------------------------------------------------------------


def test_an_admin_creates_edits_and_deletes_a_role(stack: SimpleNamespace) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)

    created = client.post(
        "/auth/roles",
        json={"name": "ops", "scopes": [*OPS, "agents:*:read"], "description": "Ops"},
        headers=admin,
    )

    assert created.status_code == 201, created.text
    assert created.json() == {
        "name": "ops",
        "description": "Ops",
        "builtin": False,
        "locked": False,
        "default": False,
        "privileged": False,
        "scopes": OPS,  # agents:*:read is stored as agents:read
        "users": 0,
        "service_accounts": 0,
        "grantable": True,
    }
    listed = client.get("/auth/roles", headers=admin).json()
    assert [r["name"] for r in listed] == ["admin", "member", "scheduler", "ops"]
    admin_role, member = listed[0], listed[1]
    assert (admin_role["locked"], admin_role["builtin"], admin_role["users"]) == (
        True,
        True,
        1,
    )
    assert admin_role["scopes"] == [ADMIN_SCOPE] and admin_role["privileged"]
    assert (member["default"], member["scopes"]) == (True, MEMBER)
    assert member["description"] == TEMPLATES["member"].description

    described = client.patch(
        "/auth/roles/ops", json={"description": "Runs agents"}, headers=admin
    ).json()
    assert described == {
        "role": {**created.json(), "description": "Runs agents"},
        "resynced_service_accounts": [],
    }
    cleared = client.patch("/auth/roles/ops", json={"description": ""}, headers=admin)
    assert cleared.json()["role"]["description"] is None
    per_agent = client.patch(
        "/auth/roles/ops",
        json={"scopes": ["agents:order-status:run", "connections:read"]},
        headers=admin,
    )
    assert per_agent.json()["role"]["scopes"] == [
        "agents:order-status:run",
        "connections:read",
    ]

    default = client.patch("/auth/roles/ops", json={"default": True}, headers=admin)
    assert default.json()["role"]["default"] is True
    assert client.get("/auth/roles/member", headers=admin).json()["default"] is False
    # An invite without a role takes the default.
    invited = client.post("/auth/users", json={"name": "devuser"}, headers=admin)
    assert invited.json()["role"] == "ops"
    client.patch("/auth/users/devuser", json={"role": "member"}, headers=admin)
    client.patch("/auth/roles/member", json={"default": True}, headers=admin)

    assert client.delete("/auth/roles/ops", headers=admin).status_code == 204
    assert _refusal(client.get("/auth/roles/ops", headers=admin)) == (
        404,
        "role_not_found",
    )


def test_a_member_sees_the_roles_they_may_grant_and_changes_none(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    _create(client, admin, "wide", ["approvals:delete"])
    bob = _join(client, admin, "bob")

    listed = client.get("/auth/roles", headers=bob).json()

    assert [(r["name"], r["grantable"]) for r in listed] == [
        ("member", True),
        ("ops", True),
    ]
    assert {(r["users"], r["service_accounts"]) for r in listed} == {(None, None)}
    for hidden in ("admin", "wide"):
        assert _refusal(client.get(f"/auth/roles/{hidden}", headers=bob)) == (
            404,
            "role_not_found",
        )
    for method, path, body in (
        ("POST", "/auth/roles", {"name": "mine", "scopes": ["agents:read"]}),
        ("PATCH", "/auth/roles/ops", {"scopes": ["approvals:delete"]}),
        (
            "PATCH",
            "/auth/roles/member",
            {"scopes": [*MEMBER_V1, "approvals:delete"]},
        ),
        ("DELETE", "/auth/roles/ops", None),
        ("POST", "/auth/roles/member:reset", None),
    ):
        refused = client.request(method, path, json=body, headers=bob)
        assert _refusal(refused) == (403, "insufficient_scope"), (method, path)
    assert client.get("/auth/roles/ops", headers=admin).json()["scopes"] == OPS


def test_an_admin_service_account_changes_no_role_and_no_user(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    view, ops_bot = _mint(
        client, admin, "ops-bot", "admin", allow_privileged=True, never_expires=True
    )
    assert (view["role"], view["expires_at"]) == ("admin", None)

    for method, path, body in (
        ("POST", "/auth/roles", {"name": "mine", "scopes": ["agents:read"]}),
        ("PATCH", "/auth/roles/ops", {"scopes": ["agents:read"]}),
        ("DELETE", "/auth/roles/ops", None),
        ("POST", "/auth/roles/member:reset", None),
        ("POST", "/auth/users", {"name": "eve", "role": "admin"}),
        ("PATCH", "/auth/users/admin", {"role": "member"}),
        ("POST", "/auth/service-accounts", {"name": "x", "role": "ops"}),
        ("PATCH", "/auth/service-accounts/ops-bot", {"role": "ops"}),
    ):
        refused = client.request(method, path, json=body, headers=ops_bot)
        assert _refusal(refused) == (403, "people_only"), (method, path)
    # It reads like an admin, and agno's role API stays read-only for it too.
    assert client.get("/auth/roles", headers=ops_bot).json()[0]["users"] == 1
    for method, path in (("POST", "/authz/roles"), ("PUT", "/authz/subjects/x/role")):
        refused = client.request(method, path, json={}, headers=ops_bot)
        assert _refusal(refused) == (403, "authz_read_only")
    me = client.get("/auth/me", headers=ops_bot).json()
    assert (me["role"], me["service_account"]["role"]) == ("admin", "admin")


def test_every_role_guard_answers_its_id(stack: SimpleNamespace) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)

    def refusal(method: str, path: str, body: Any = None) -> tuple[int, str]:
        return _refusal(client.request(method, path, json=body, headers=admin))

    assert refusal("PATCH", "/auth/roles/admin", {"description": "x"}) == (
        409,
        "role_locked",
    )
    assert refusal("DELETE", "/auth/roles/admin") == (409, "role_locked")
    assert refusal("DELETE", "/auth/roles/member") == (409, "role_default")
    for name in ("admin", "member", "Ops", "1ops", "o" * 33, "op s"):
        body = {"name": name, "scopes": ["agents:read"]}
        assert refusal("POST", "/auth/roles", body) == (400, "invalid_role_name")
    for scopes in (["nope:read"], ["agents:fly"], ["agents:*:*"], []):
        body = {"name": "x", "scopes": scopes}
        assert refusal("POST", "/auth/roles", body) == (400, "invalid_scope")
        assert refusal("PATCH", "/auth/roles/ops", {"scopes": scopes}) == (
            400,
            "invalid_scope",
        )
    for scope in ADMIN_ONLY_SCOPES:
        body = {"name": "x", "scopes": ["agents:read", scope]}
        assert refusal("POST", "/auth/roles", body) == (400, "scope_reserved")
        assert refusal("PATCH", "/auth/roles/ops", {"scopes": [scope]}) == (
            400,
            "scope_reserved",
        )
    assert refusal("POST", "/auth/roles", {"name": "ops", "scopes": OPS}) == (
        409,
        "role_exists",
    )
    assert refusal("PATCH", "/auth/roles/ghost", {"scopes": OPS}) == (
        404,
        "role_not_found",
    )
    assert refusal("DELETE", "/auth/roles/ghost") == (404, "role_not_found")
    assert refusal("POST", "/auth/roles/ops:reset") == (409, "role_not_builtin")
    for body in ({}, {"default": False}, {"description": None}, {"name": "x"}):
        assert refusal("PATCH", "/auth/roles/ops", body) == (422, "invalid_request")
    assert client.get("/auth/roles/ops", headers=admin).json()["scopes"] == OPS


def test_a_role_held_by_a_user_or_an_account_cannot_be_deleted(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    _join(client, admin, "bob", "ops")

    by_user = client.delete("/auth/roles/ops", headers=admin)
    assert _refusal(by_user) == (409, "role_in_use")
    assert (by_user.json()["users"], by_user.json()["service_accounts"]) == (
        ["bob"],
        [],
    )
    assert "held by 1 user(s) and 0 service account(s)" in by_user.json()["detail"]

    client.patch("/auth/users/bob", json={"role": "member"}, headers=admin)
    view, _ = _mint(client, admin, "ci", "ops")
    # An expired account still holds its role, and cannot be moved: the
    # refusal says to revoke it.
    with stack.engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ai.agno_service_accounts SET expires_at = :past "
                "WHERE name = 'ci'"
            ),
            {"past": int(time.time()) - 60},
        )
    by_account = client.delete("/auth/roles/ops", headers=admin)
    assert (by_account.json()["users"], by_account.json()["service_accounts"]) == (
        [],
        ["ci"],
    )
    assert "`ixora sa revoke <name>`" in by_account.json()["detail"]
    moved = client.patch(
        "/auth/service-accounts/ci", json={"role": "member"}, headers=admin
    )
    assert _refusal(moved) == (404, "service_account_not_found")

    # A revoked account holds nothing; agno's revoke reaches an expired one.
    assert (
        client.delete(f"/service-accounts/{view['id']}", headers=admin).status_code
        == 204
    )
    assert client.delete("/auth/roles/ops", headers=admin).status_code == 204


# --------------------------------------------------------------------------
# Accounts holding a role: mint, edit, demotion, legacy, reset, boot
# --------------------------------------------------------------------------


def test_a_role_edit_rescopes_its_accounts_at_once(stack: SimpleNamespace) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    bob = _join(client, admin, "bob")

    view, ci = _mint(client, bob, "ci", "ops")

    assert (view["role"], view["clamped"], view["user_id"]) == ("ops", False, "bob")
    assert [s["raw"] for s in view["scopes"]] == OPS
    assert _stored(stack.engine, "ci") == OPS
    listed = client.get("/auth/service-accounts", headers=bob).json()
    assert [(a["name"], a["role"], a["clamped"]) for a in listed] == [
        ("ci", "ops", False)
    ]
    assert "token" not in listed[0]
    assert _run(client, ci) == 200  # agno's verifier now caches the account

    narrowed = client.patch(
        "/auth/roles/ops",
        json={"scopes": ["agents:read", "connections:read"]},
        headers=admin,
    )

    assert narrowed.json()["resynced_service_accounts"] == ["ci"]
    assert _stored(stack.engine, "ci") == ["agents:read", "connections:read"]
    assert _run(client, ci) == 403  # evicted: no 30-second wait
    same = client.patch(
        "/auth/roles/ops",
        json={"scopes": ["agents:read", "connections:read"]},
        headers=admin,
    )
    assert same.json()["resynced_service_accounts"] == []
    widened = client.patch("/auth/roles/ops", json={"scopes": OPS}, headers=admin)
    assert widened.json()["resynced_service_accounts"] == ["ci"]
    assert _run(client, ci) == 200


def test_an_owners_demotion_clamps_their_accounts_and_promotion_restores_them(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    root2 = _join(client, admin, "root2", "admin")
    _, deployer = _mint(client, root2, "deployer", "admin", allow_privileged=True)
    assert _stored(stack.engine, "deployer") == [ADMIN_SCOPE]

    demoted = client.patch("/auth/users/root2", json={"role": "member"}, headers=admin)

    assert demoted.json()["resynced_service_accounts"] == ["deployer"]
    assert _stored(stack.engine, "deployer") == MEMBER
    listed = client.get("/auth/service-accounts", headers=admin).json()
    assert [(a["name"], a["role"], a["clamped"]) for a in listed] == [
        ("deployer", "admin", True)
    ]
    me = client.get("/auth/me", headers=deployer)  # clamped, not revoked
    assert (me.status_code, me.json()["scopes"]) == (200, MEMBER)

    promoted = client.patch("/auth/users/root2", json={"role": "admin"}, headers=admin)

    assert promoted.json()["resynced_service_accounts"] == ["deployer"]
    assert _stored(stack.engine, "deployer") == [ADMIN_SCOPE]
    assert client.get("/auth/me", headers=deployer).json()["scopes"] == [ADMIN_SCOPE]
    again = client.patch("/auth/users/root2", json={"role": "admin"}, headers=admin)
    assert again.json()["resynced_service_accounts"] == []


def test_an_account_minted_before_roles_keeps_working_until_its_owner_narrows(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    bob = _join(client, admin, "bob")
    token, token_hash, prefix = generate_token()
    stack.db.create_service_account(
        ServiceAccount(
            id=str(uuid4()),
            name="legacy",
            token_hash=token_hash,
            token_prefix=prefix,
            scopes=["agents:run", "metrics:read"],
            user_id="bob",
            created_by="bob",
        ).to_dict()
    )
    legacy = _bearer(token)
    assert _run(client, legacy) == 200
    listed = client.get("/auth/service-accounts", headers=bob).json()
    assert [(a["role"], a["clamped"]) for a in listed] == [(None, False)]
    assert (
        client.get("/auth/me", headers=legacy).json()["service_account"]["role"] is None
    )

    narrowed = client.patch(
        "/auth/roles/member",
        json={"scopes": [s for s in MEMBER_V1 if s != "metrics:read"]},
        headers=admin,
    )

    assert narrowed.json()["resynced_service_accounts"] == []  # it holds no role
    assert _refusal(client.get("/auth/me", headers=legacy)) == (
        401,
        "service_account_exceeds_role",
    )

    bound = client.patch(
        "/auth/service-accounts/legacy",
        json={"role": "member", "allow_privileged": True},
        headers=bob,
    )

    assert bound.status_code == 200, bound.text
    assert (bound.json()["role"], bound.json()["clamped"]) == ("member", False)
    assert "metrics:read" not in _stored(stack.engine, "legacy")
    assert _run(client, legacy) == 200
    assert (
        "bob",
        "service_account.assigned",
        "sa:legacy",
        [],
        [role_slug("member")],
    ) in _changes(stack.engine)


def test_a_member_cannot_reach_past_their_role_through_an_account(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    _create(client, admin, "wide", ["agents:read", "approvals:delete"])
    bob = _join(client, admin, "bob")
    carol = _join(client, admin, "carol")

    def mint(headers: dict[str, str], **body: Any) -> Any:
        return client.post("/auth/service-accounts", json=body, headers=headers)

    # A role beyond bob's is one the role routes hide from him: minting or
    # moving an account to it answers as GET /auth/roles/{name} does, and
    # names none of its scopes.
    _, ci = _mint(client, bob, "ci", "ops")
    for role in ("admin", "wide"):
        hidden = client.get(f"/auth/roles/{role}", headers=bob)
        assert _refusal(hidden) == (404, "role_not_found")
        minted = mint(bob, name="x", role=role, allow_privileged=True)
        moved = client.patch(
            "/auth/service-accounts/ci",
            json={"role": role, "allow_privileged": True},
            headers=bob,
        )
        assert minted.json() == moved.json() == hidden.json()
        assert minted.status_code == moved.status_code == 404
    assert _stored(stack.engine, "ci") == OPS
    # An admin sees every role, and is told what the owner's role lacks.
    to_wide = client.patch(
        "/auth/service-accounts/ci", json={"role": "wide"}, headers=admin
    )
    assert _refusal(to_wide) == (403, "role_exceeds_owner")
    assert to_wide.json()["missing"] == ["approvals:delete"]
    assert "Role 'wide' grants scopes bob's role does not" in to_wide.json()["detail"]
    assert _stored(stack.engine, "ci") == OPS
    # Another person's account is not there for carol; agno's mint is gone.
    other = client.patch(
        "/auth/service-accounts/ci", json={"role": "member"}, headers=carol
    )
    assert _refusal(other) == (404, "service_account_not_found")
    agno_mint = client.post("/service-accounts", json={"name": "y"}, headers=bob)
    assert _refusal(agno_mint) == (403, "service_account_mint_moved")
    # Lifetimes, privileged roles, names and unknown roles.
    for lifetime in ({"never_expires": True}, {"expires_in_days": 91}):
        long = mint(bob, name="y", role="ops", **lifetime)
        assert _refusal(long) == (403, "service_account_lifetime")
    privileged = mint(bob, name="y", role="member")
    assert _refusal(privileged) == (400, "privileged_scopes")
    assert "agents:delete" in privileged.json()["scopes"]
    assert _refusal(mint(bob, name="ci", role="ops")) == (409, "service_account_exists")
    assert _refusal(mint(carol, name="ci", role="ops")) == (
        409,
        "service_account_name_taken",
    )
    assert _refusal(mint(bob, name="y", role="ghost")) == (404, "role_not_found")
    # An account, even one holding service_accounts:write, mints nothing.
    _, writer = _mint(client, bob, "writer", "member", allow_privileged=True)
    assert _refusal(mint(writer, name="z", role="ops")) == (403, "people_only")
    assert client.get("/auth/service-accounts", headers=ci).status_code == 403
    assert client.get("/auth/service-accounts", headers=writer).json() == []


def test_reset_restores_a_built_in_role_and_recreates_a_deleted_member(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    bob = _join(client, admin, "bob")
    _mint(client, bob, "ci", "member", allow_privileged=True)
    client.patch(
        "/auth/roles/member",
        json={"scopes": ["agents:read"], "description": "Narrow"},
        headers=admin,
    )
    assert _stored(stack.engine, "ci") == ["agents:read"]

    reset = client.post("/auth/roles/member:reset", headers=admin).json()

    assert reset["resynced_service_accounts"] == ["ci"]
    assert reset["role"]["scopes"] == MEMBER
    assert reset["role"]["description"] == TEMPLATES["member"].description
    assert reset["role"]["default"] is True
    assert _stored(stack.engine, "ci") == MEMBER

    # A deleted member comes back through reset only, not as the default
    # while another role is.
    _create(client, admin, "ops", OPS)
    client.patch("/auth/roles/ops", json={"default": True}, headers=admin)
    client.patch("/auth/users/bob", json={"role": "ops"}, headers=admin)
    client.patch("/auth/service-accounts/ci", json={"role": "ops"}, headers=admin)
    assert client.delete("/auth/roles/member", headers=admin).status_code == 204
    recreate = client.post(
        "/auth/roles", json={"name": "member", "scopes": OPS}, headers=admin
    )
    assert _refusal(recreate) == (400, "invalid_role_name")

    back = client.post("/auth/roles/member:reset", headers=admin).json()["role"]

    assert (back["scopes"], back["default"]) == (MEMBER, False)
    locked = client.post("/auth/roles/admin:reset", headers=admin).json()["role"]
    assert locked["scopes"] == [ADMIN_SCOPE]
    with stack.engine.connect() as conn:
        versions = dict(
            conn.execute(select(role_templates.c.role, role_templates.c.version)).all()
        )
    assert versions == {name: t.version for name, t in TEMPLATES.items()}


def test_the_boot_and_a_same_scopes_edit_heal_an_interrupted_sync(
    stack: SimpleNamespace,
) -> None:
    """The store holds a role edit whose resync never committed (a crash, or
    a failed commit after the store write)."""
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    bob = _join(client, admin, "bob")
    view, ci = _mint(client, bob, "ci", "ops")
    role_store().set_role_scopes(role_slug("ops"), ["agents:read"])

    # The ceiling refuses the account in the meantime.
    assert _refusal(client.get("/auth/me", headers=ci)) == (
        401,
        "service_account_exceeds_role",
    )
    assert resync_service_accounts(stack.engine) == ["ci"]
    assert resync_service_accounts(stack.engine) == []
    # The boot's process has no verifier cache yet; this one forgets its entry.
    with stack.engine.connect() as conn:
        token_hash = conn.execute(
            text("SELECT token_hash FROM ai.agno_service_accounts WHERE id = :id"),
            {"id": view["id"]},
        ).scalar_one()
    client.app.state.service_account_verifier.invalidate(token_hash)  # type: ignore[attr-defined]
    assert client.get("/auth/me", headers=ci).status_code == 200

    role_store().set_role_scopes(role_slug("ops"), ["connections:read"])
    healed = client.patch(
        "/auth/roles/ops", json={"scopes": ["connections:read"]}, headers=admin
    )
    assert healed.json()["resynced_service_accounts"] == ["ci"]
    assert _stored(stack.engine, "ci") == ["connections:read"]


def test_the_change_trail_names_who_changed_each_role_and_assignment(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    _create(client, admin, "ops", OPS)
    bob = _join(client, admin, "bob")
    client.patch("/auth/roles/ops", json={"scopes": ["agents:read"]}, headers=admin)
    _mint(client, bob, "ci", "ops")
    client.patch(
        "/auth/service-accounts/ci",
        json={"role": "member", "allow_privileged": True},
        headers=bob,
    )
    client.patch(
        "/auth/service-accounts/ci",
        json={"role": "member", "allow_privileged": True},
        headers=bob,
    )
    client.patch("/auth/users/bob", json={"role": "ops"}, headers=admin)
    client.delete("/auth/roles/member", headers=admin)  # refused: the default

    changes = [c for c in _changes(stack.engine) if c[0] not in ("boot", "migration")]

    ops = role_slug("ops")
    scopes = [{"scope": s, "effect": "allow"} for s in OPS]
    assert ("admin", "role.set_scopes", ops, [], scopes) in changes
    assert (
        "admin",
        "role.set_scopes",
        ops,
        scopes,
        [{"scope": "agents:read", "effect": "allow"}],
    ) in changes
    assert ("bob", "service_account.assigned", "sa:ci", [], [ops]) in changes
    member = role_slug("member")
    reassigned = ("bob", "service_account.assigned", "sa:ci", [ops], [member])
    assert changes.count(reassigned) == 1  # the same role again writes no row
    assert ("admin", "user.assigned", "bob", [member], [ops]) in changes
    assert not [c for c in changes if c[1] == "role.removed"]


def test_removing_the_owner_drops_their_accounts_roles_and_assignment(
    stack: SimpleNamespace,
) -> None:
    client: TestClient = stack.client
    admin = _admin(stack)
    bob = _join(client, admin, "bob")
    _mint(client, bob, "ci", "member", allow_privileged=True)

    removed = client.delete("/auth/users/bob", headers=admin)

    assert removed.status_code == 200, removed.text
    assert removed.json()["rows"]["ixora.service_account_roles"] == 1
    with stack.engine.connect() as conn:
        assert (
            conn.execute(
                select(func.count()).select_from(service_account_roles)
            ).scalar_one()
            == 0
        )
        table = grouping()
        assert (
            conn.execute(select(table.c.role).where(table.c.subject == "bob")).all()
            == []
        )


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/authz/roles"),
        ("PUT", "/authz/subjects/bob/role"),
        ("DELETE", "/authz/roles/role:member"),
    ],
)
def test_agnos_role_api_refuses_writes_from_admins_too(
    stack: SimpleNamespace, method: str, path: str
) -> None:
    client: TestClient = stack.client
    refused = client.request(
        method, path, json={"role": "role:admin"}, headers=_admin(stack)
    )

    assert _refusal(refused) == (403, "authz_read_only")
    assert role_store().get_role_scopes(role_slug("member")) == MEMBER


# --------------------------------------------------------------------------
# The scheduler role: nobody is given it
# --------------------------------------------------------------------------


def test_no_route_gives_the_scheduler_role(stack: SimpleNamespace) -> None:
    """Each route that assigns a role refuses ``scheduler``: the invite, a
    person's role change, the mint and an account's role change."""
    client: TestClient = stack.client
    admin = _admin(stack)
    bob = _join(client, admin, "bob")
    _mint(client, bob, "ci", "member", allow_privileged=True)

    refusals = [
        client.post(
            "/auth/users", json={"name": "carol", "role": "scheduler"}, headers=admin
        ),
        client.patch("/auth/users/bob", json={"role": "scheduler"}, headers=admin),
        client.post(
            "/auth/service-accounts",
            json={"name": "ops", "role": "scheduler"},
            headers=admin,
        ),
        client.patch(
            "/auth/service-accounts/ci", json={"role": "scheduler"}, headers=admin
        ),
    ]

    assert [_refusal(r) for r in refusals] == [(409, "role_reserved")] * 4
    with stack.engine.connect() as conn:
        table = grouping()
        assert (
            conn.execute(
                select(table.c.subject).where(table.c.role == role_slug("scheduler"))
            ).all()
            == []
        )
        assert (
            conn.execute(
                select(service_account_roles.c.role).where(
                    service_account_roles.c.role == "scheduler"
                )
            ).all()
            == []
        )
