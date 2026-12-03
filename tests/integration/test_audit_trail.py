"""agno's audit trail on the real app and real Postgres tables.

The app is the one ``app.factory.create_agent_os`` builds in token mode
(``AgentOS(authorization=authorization())`` with ixora's routes, caller
middleware and the unreached-decision recorder), over the test database, with
two code agents. People sign in through ``/auth``; service accounts are minted
through ``/auth/service-accounts``; ``/mcp`` is called with real JSON-RPC.
Rows are read back from ``ai.agno_authz_audit`` and ``ai.agno_authz_decisions``.

Covers who may read the trails, the change trail with its actor, one decision
row per request (allowed, denied, service account, agno's gate, the outer
recorder, MCP tool gates), the ``jti`` link between a token and its rows, the
prune, and that none mode serves no trail.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from agno.agent import Agent
from agno.registry import Registry
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from auth.audit import PRUNE_BATCH, prune_decisions

PASSWORD = "correct horse battery"
ORDERS, BILLING = "order-status", "billing"
_JSON = {"Accept": "application/json, text/event-stream"}


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def build(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., SimpleNamespace]]:
    """``build(mode="token")``: the real app over the test database, and its
    admin's sign-in key. ``client`` runs the app's lifespan."""
    import app.factory as factory
    import auth.caller as caller
    import auth.router as router_mod
    import config
    from app.packs import Deployment
    from auth import issuer
    from auth.decisions import UnreachedRecorder
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
    monkeypatch.setattr(router_mod, "_client_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(
        router_mod,
        "get_connections_service",
        lambda: SimpleNamespace(default=lambda principal: None),
    )
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    monkeypatch.setattr(factory, "create_registry", Registry)
    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment(
            [Agent(id=ORDERS, name=ORDERS), Agent(id=BILLING, name=BILLING)],
            [],
            [],
            [],
            {},
            [],
        ),
    )
    clients: list[TestClient] = []

    def _build(mode: str = "token") -> SimpleNamespace:
        monkeypatch.setenv("IXORA_AUTH", mode)
        config.reload()
        issuer.signing_keys.cache_clear()
        service = PrincipalService(bound_engine)
        monkeypatch.setattr(caller, "get_principal_service", lambda: service)
        base = factory.ixora_base_app()
        base.add_middleware(caller.CallerMiddleware)
        agent_os, _ = factory.create_agent_os(
            name="trail", deployment_config_path=None, tracing=False, base_app=base
        )
        app: FastAPI = agent_os.get_app()
        app.add_middleware(UnreachedRecorder)
        key = generate_token()
        if mode == "token":
            service.ensure_bootstrap_admin(hash_token(key))
        client = TestClient(app, base_url="http://localhost:8000")
        client.__enter__()
        clients.append(client)
        return SimpleNamespace(client=client, admin_key=key, engine=bound_engine)

    yield _build
    for client in clients:
        client.__exit__(None, None, None)
    issuer.signing_keys.cache_clear()
    with bound_engine.begin() as conn:
        if conn.execute(
            text("SELECT to_regclass('ai.agno_service_accounts') IS NOT NULL")
        ).scalar_one():
            conn.execute(text("DELETE FROM ai.agno_service_accounts"))


@pytest.fixture
def served(build: Callable[..., SimpleNamespace]) -> SimpleNamespace:
    return build()


def _admin(served: SimpleNamespace) -> dict[str, str]:
    response = served.client.post("/auth/token", headers=_bearer(served.admin_key))
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


def _join(
    served: SimpleNamespace, admin: dict[str, str], name: str, role: str = "member"
) -> dict[str, str]:
    code = served.client.post(
        "/auth/users", json={"name": name, "role": role}, headers=admin
    ).json()["code"]
    signed = served.client.post(
        "/auth/login", json={"code": code, "password": PASSWORD}
    )
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def _mint(
    served: SimpleNamespace, headers: dict[str, str], name: str, role: str
) -> dict[str, str]:
    minted = served.client.post(
        "/auth/service-accounts",
        json={"name": name, "role": role, "allow_privileged": True},
        headers=headers,
    )
    assert minted.status_code == 201, minted.text
    return _bearer(minted.json()["token"])


def _decisions(engine: Engine, where: str = "true", **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT actor, action, target, token_ref, required, scopes "
                    f"FROM ai.agno_authz_decisions WHERE {where} ORDER BY created_at"
                ),
                params,
            ).all()
        )


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(f"SELECT count(*) FROM ai.agno_authz_{table}")
            ).scalar_one()
        )


def _jti(headers: dict[str, str]) -> str:
    token = headers["Authorization"].removeprefix("Bearer ")
    return str(jwt.decode(token, options={"verify_signature": False})["jti"])


def _token_hash(engine: Engine, name: str) -> str:
    with engine.connect() as conn:
        return str(
            conn.execute(
                text("SELECT token_hash FROM ai.agno_service_accounts WHERE name = :n"),
                {"n": name},
            ).scalar_one()
        )


# --------------------------------------------------------------------------
# Who may read the trails
# --------------------------------------------------------------------------


@pytest.mark.parametrize("trail", ["audit", "decisions"])
def test_admins_read_the_trails_and_nobody_else_does(
    served: SimpleNamespace, trail: str
) -> None:
    client = served.client
    admin = _admin(served)
    member = _join(served, admin, "devuser")
    admin_account = _mint(served, admin, "ops-admin", "admin")
    member_account = _mint(served, member, "ci", "member")

    def status(headers: dict[str, str] | None) -> int:
        return client.get(f"/authz/{trail}", headers=headers or {}).status_code

    assert status(admin) == 200
    assert status(admin_account) == 200
    assert status(member) == 403
    assert status(member_account) == 403
    assert status(None) == 401
    refused = client.get(f"/authz/{trail}", headers=member)
    assert refused.json()["error_id"] == "insufficient_scope"


def test_none_mode_serves_no_trail(
    build: Callable[..., SimpleNamespace],
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IXORA_AUDIT_RETENTION_DAYS", "1")
    _old_and_new_rows(bound_engine, old=5, new=0)

    none = build("none")

    for trail in ("audit", "decisions"):
        assert none.client.get(f"/authz/{trail}").status_code == 404
    # ... and records nothing about its own requests, and prunes nothing.
    assert none.client.get("/auth/me").status_code == 200
    time.sleep(0.5)
    assert [r.actor for r in _decisions(none.engine)] == ["bob"] * 5


# --------------------------------------------------------------------------
# The change trail
# --------------------------------------------------------------------------


def test_an_admin_sees_a_role_edit_and_who_made_it(served: SimpleNamespace) -> None:
    client = served.client
    admin = _admin(served)
    _join(served, admin, "devuser")

    created = client.post(
        "/auth/roles",
        json={"name": "ops", "scopes": ["agents:read", "agents:run"]},
        headers=admin,
    )
    assert created.status_code == 201, created.text
    edited = client.patch(
        "/auth/roles/ops",
        json={"scopes": ["agents:read", "agents:run", "sessions:read"]},
        headers=admin,
    )
    assert edited.status_code == 200, edited.text
    assigned = client.patch("/auth/users/devuser", json={"role": "ops"}, headers=admin)
    assert assigned.status_code == 200, assigned.text

    page = client.get("/authz/audit", params={"search": "ops"}, headers=admin)

    assert page.status_code == 200, page.text
    rows = page.json()["data"]
    scopes = [
        (r["actor"], r["action"], r["target"], sorted(s["scope"] for s in r["after"]))
        for r in rows
        if r["action"] == "role.set_scopes"
    ]
    assert (
        "admin",
        "role.set_scopes",
        "role:ops",
        ["agents:read", "agents:run"],
    ) in scopes
    assert (
        "admin",
        "role.set_scopes",
        "role:ops",
        ["agents:read", "agents:run", "sessions:read"],
    ) in scopes
    [assignment] = [
        r
        for r in client.get(
            "/authz/audit", params={"search": "devuser"}, headers=admin
        ).json()["data"]
        if r["action"] == "user.assigned" and r["after"] == ["role:ops"]
    ]
    assert (assignment["actor"], assignment["before"]) == ("admin", ["role:member"])


# --------------------------------------------------------------------------
# The decision trail: one row per request
# --------------------------------------------------------------------------


def test_a_members_allowed_request_is_one_row_linked_to_the_token(
    served: SimpleNamespace,
) -> None:
    admin = _admin(served)
    member = _join(served, admin, "devuser")

    assert served.client.get("/connections", headers=member).status_code == 200

    [row] = _decisions(
        served.engine, "actor = 'devuser' AND target = 'GET /connections'"
    )
    assert row.action == "access.allowed"
    assert json.loads(row.required) == ["connections:read"]
    assert row.scopes is None
    assert row.token_ref == _jti(member)


def test_a_members_refused_request_names_its_reason(served: SimpleNamespace) -> None:
    admin = _admin(served)
    member = _join(served, admin, "devuser")

    assert served.client.get("/secrets", headers=member).status_code == 403

    [row] = _decisions(
        served.engine, "actor = 'devuser' AND target LIKE 'GET /secrets%'"
    )
    assert (row.action, row.target) == (
        "access.denied",
        "GET /secrets (insufficient_scope)",
    )
    assert "agents:read" in json.loads(row.scopes)  # what the member held


def test_a_request_to_an_agno_route_is_agnos_row_alone(
    served: SimpleNamespace,
) -> None:
    admin = _admin(served)
    member = _join(served, admin, "devuser")

    assert served.client.get("/agents", headers=member).status_code == 200

    [row] = _decisions(served.engine, "actor = 'devuser' AND target = 'GET /agents'")
    assert row.action == "access.allowed"
    assert json.loads(row.required) == ["agents:read"]
    assert row.token_ref == _jti(member)


def test_a_service_accounts_request_is_ixoras_row(served: SimpleNamespace) -> None:
    admin = _admin(served)
    member = _join(served, admin, "devuser")
    account = _mint(served, member, "ci", "member")

    assert served.client.get("/agents", headers=account).status_code == 200

    [row] = _decisions(served.engine, "actor = 'sa:ci'")
    assert (row.action, row.target) == ("access.allowed", "GET /agents")
    assert row.token_ref == _token_hash(served.engine, "ci")[:12]


def test_an_account_outside_its_scopes_is_the_outer_recorders_row(
    served: SimpleNamespace,
) -> None:
    admin = _admin(served)
    client = served.client
    assert (
        client.post(
            "/auth/roles",
            json={"name": "reader", "scopes": ["agents:read"]},
            headers=admin,
        ).status_code
        == 201
    )
    account = _mint(served, admin, "reader-bot", "reader")

    assert client.get("/sessions", headers=account).status_code == 403

    [row] = _decisions(served.engine, "actor = 'sa:reader-bot'")
    assert (row.action, row.target) == ("access.denied", "GET /sessions")
    assert json.loads(row.required) == ["sessions:read"]
    assert row.token_ref == _token_hash(served.engine, "reader-bot")[:12]


def test_a_revoked_token_leaves_no_row(served: SimpleNamespace) -> None:
    """agno no longer verifies it, so it is no credential at all."""
    admin = _admin(served)
    client = served.client
    account = _mint(served, admin, "ci", "admin")
    token_ref = _token_hash(served.engine, "ci")[:12]
    listed = client.get("/service-accounts", headers=admin).json()
    account_id = next(a["id"] for a in listed["data"] if a["name"] == "ci")
    assert client.delete(
        f"/service-accounts/{account_id}", headers=admin
    ).status_code in (
        200,
        204,
    )

    assert client.get("/agents", headers=account).status_code == 401
    assert (
        client.get("/agents", headers=_bearer("agno_pat_" + "x" * 40)).status_code
        == 401
    )

    assert (
        _decisions(
            served.engine, "token_ref = :ref AND target = 'GET /agents'", ref=token_ref
        )
        == []
    )
    assert _decisions(served.engine, "actor IS NULL") == []


def test_a_refusal_by_a_handler_carries_its_error_id(served: SimpleNamespace) -> None:
    """A service account may not issue a login link: the handler refuses."""
    admin = _admin(served)
    member = _join(served, admin, "devuser")
    account = _mint(served, member, "ci", "member")

    response = served.client.post("/auth/login-links", headers=account)

    assert (response.status_code, response.json()["error_id"]) == (403, "people_only")
    [row] = _decisions(served.engine, "actor = 'sa:ci'")
    assert (row.action, row.target) == (
        "access.denied",
        "POST /auth/login-links (people_only)",
    )


def test_a_request_without_a_valid_credential_leaves_no_row(
    served: SimpleNamespace,
) -> None:
    admin = _admin(served)
    member = _join(served, admin, "devuser")
    from auth import issuer

    claims = jwt.decode(
        member["Authorization"][7:], options={"verify_signature": False}
    )
    expired = jwt.encode(
        {**claims, "exp": int(time.time()) - 60},
        issuer.signing_keys()[0],
        algorithm="HS256",
    )
    before = _count(served.engine, "decisions")

    assert served.client.get("/agents").status_code == 401
    assert served.client.get("/agents", headers=_bearer(expired)).status_code == 401
    assert served.client.get("/agents", headers=_bearer("junk")).status_code == 401

    assert _count(served.engine, "decisions") == before


def test_reading_the_trail_writes_a_row(served: SimpleNamespace) -> None:
    admin = _admin(served)

    served.client.get("/authz/decisions", headers=admin)

    rows = _decisions(
        served.engine, "actor = 'admin' AND target = 'GET /authz/decisions'"
    )
    assert [r.action for r in rows] == ["access.allowed"]
    assert json.loads(rows[0].required) == ["agent_os:admin"]


# --------------------------------------------------------------------------
# MCP: a tool call writes the tool gate's row and the transport's
# --------------------------------------------------------------------------


def _rpc(
    client: TestClient,
    headers: dict[str, str],
    method: str,
    params: dict[str, Any],
    session: str | None = None,
    id: int | None = 1,
) -> Any:
    sent = {**_JSON, **headers, **({"mcp-session-id": session} if session else {})}
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
    if id is not None:
        body["id"] = id
    return client.post("/mcp", json=body, headers=sent)


def test_an_mcp_tool_call_by_a_token_writes_both_rows(served: SimpleNamespace) -> None:
    admin = _admin(served)
    client = served.client
    assert (
        client.post(
            "/auth/roles",
            json={"name": "mcp-client", "scopes": ["agents:read", "agents:run"]},
            headers=admin,
        ).status_code
        == 201
    )
    account = _mint(served, admin, "claude", "mcp-client")
    initialized = _rpc(
        client,
        account,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert initialized.status_code == 200, initialized.text
    session = initialized.headers.get("mcp-session-id")
    _rpc(client, account, "notifications/initialized", {}, session, id=None)

    _rpc(
        client,
        account,
        "tools/call",
        {
            "name": "run_agent_async",
            "arguments": {"agent_id": ORDERS, "message": "hi"},
        },
        session,
        id=2,
    )

    rows = _decisions(served.engine, "actor = 'sa:claude'")
    targets = [(r.action, r.target) for r in rows]
    assert ("access.allowed", "POST /mcp") in targets
    assert ("access.allowed", f"POST /agents/{ORDERS}/runs") in targets
    tool_gate = next(r for r in rows if r.target == f"POST /agents/{ORDERS}/runs")
    assert json.loads(tool_gate.required) == ["agents:run"]


# --------------------------------------------------------------------------
# jti
# --------------------------------------------------------------------------


def test_a_tokens_rows_link_to_its_sign_in_key(served: SimpleNamespace) -> None:
    admin = _admin(served)
    code = served.client.post(
        "/auth/users", json={"name": "devuser", "role": "member"}, headers=admin
    ).json()["code"]
    signed = served.client.post(
        "/auth/login", json={"code": code, "password": PASSWORD}
    ).json()
    member = _bearer(signed["access_token"])
    served.client.get("/connections", headers=member)

    jti = _jti(member)
    assert re.fullmatch(r"[0-9a-f-]{36}\.[0-9a-f]{12}", jti)
    with served.engine.connect() as conn:
        signed_in = conn.execute(
            text(
                "SELECT credential_id FROM ixora.auth_audit "
                "WHERE action = 'invite.redeem' AND actor = 'devuser'"
            )
        ).scalar_one()
    assert jti.startswith(f"{signed_in}.")
    [row] = _decisions(
        served.engine, "actor = 'devuser' AND target = 'GET /connections'"
    )
    assert row.token_ref == jti


# --------------------------------------------------------------------------
# Retention
# --------------------------------------------------------------------------


def _old_and_new_rows(engine: Engine, old: int, new: int) -> None:
    """``old`` decision rows from three days ago and ``new`` from now, and a
    three-day-old change row."""
    with engine.begin() as conn:
        for count, age, tag in ((old, 3 * 86400, "old"), (new, 0, "new")):
            conn.execute(
                text(
                    "INSERT INTO ai.agno_authz_decisions "
                    "(event_id, created_at, actor, action, target) "
                    "SELECT :tag || i::text, extract(epoch FROM now())::bigint - :age, "
                    "'bob', 'access.allowed', 'GET /agents' FROM generate_series(1, :n) i"
                ),
                {"tag": tag, "age": age, "n": count},
            )
        conn.execute(
            text(
                "INSERT INTO ai.agno_authz_audit "
                "(event_id, created_at, actor, action, target) "
                "VALUES ('old-change', extract(epoch FROM now())::bigint - 259200, "
                "'admin', 'user.assigned', 'bob')"
            )
        )


def test_pruning_deletes_rows_past_retention_in_batches_and_keeps_the_rest(
    bound_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import config

    monkeypatch.setenv("IXORA_AUDIT_RETENTION_DAYS", "1")
    config.reload()
    old = 2 * PRUNE_BATCH + 5  # three batches, the last one partial
    changes = _count(bound_engine, "audit") + 1  # the shipped roles', and one old
    _old_and_new_rows(bound_engine, old=old, new=5)
    caplog.set_level("INFO", logger="auth.audit")

    pruned = prune_decisions(bound_engine)

    assert pruned == old
    assert _count(bound_engine, "decisions") == 5
    assert all(r.actor == "bob" for r in _decisions(bound_engine))
    assert _count(bound_engine, "audit") == changes  # the change trail is kept
    assert any(f"Pruned {old} decision row(s)" in m for m in caplog.messages)
    assert prune_decisions(bound_engine) == 0


def test_a_longer_retention_keeps_what_a_shorter_one_would_delete(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import config

    _old_and_new_rows(bound_engine, old=10, new=2)
    monkeypatch.setenv("IXORA_AUDIT_RETENTION_DAYS", "7")
    config.reload()

    assert prune_decisions(bound_engine) == 0
    assert _count(bound_engine, "decisions") == 12


def test_the_boot_does_not_prune(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import config
    from auth.bootstrap import bootstrap_auth
    from db.migrate import ensure_authz_tables
    from db.tables import ensure_ixora_tables

    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")
    monkeypatch.setenv("IXORA_AUDIT_RETENTION_DAYS", "1")
    config.reload()
    _old_and_new_rows(bound_engine, old=20, new=1)

    ensure_authz_tables()
    ensure_ixora_tables(bound_engine)
    bootstrap_auth()

    assert _count(bound_engine, "decisions") == 21


def test_the_lifespan_prunes_at_startup(
    build: Callable[..., SimpleNamespace],
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One task per process, started by the app's lifespan: it prunes right
    away, off the event loop."""
    import config

    monkeypatch.setenv("IXORA_AUDIT_RETENTION_DAYS", "1")
    config.reload()
    _old_and_new_rows(bound_engine, old=30, new=3)

    build()  # enters the lifespan

    deadline = time.monotonic() + 10
    while _count(bound_engine, "decisions") != 3 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _count(bound_engine, "decisions") == 3
