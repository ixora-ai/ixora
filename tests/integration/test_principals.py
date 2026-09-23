"""Principals and access tokens against real Postgres.

The token is stored only as its SHA-256; revoked, expired, and disabled tokens
do not authenticate (through the service and through the middleware);
``last_used_at`` is written at most once per five minutes; the bootstrap admin
and ``python -m auth mint-admin`` produce working admin tokens; the boot step
is idempotent.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Table, func, select, text, update
from sqlalchemy.engine import Engine

import auth.__main__ as auth_cli
from auth.bootstrap import bootstrap_auth
from auth.middleware import IxoraAuthMiddleware
from auth.principals import (
    LOCAL_PRINCIPAL,
    Principal,
    PrincipalService,
    generate_token,
    hash_token,
)
from db.tables import access_tokens, principals


@pytest.fixture
def service(bound_engine: Engine) -> PrincipalService:
    return PrincipalService(bound_engine)


def _token_row(engine: Engine, token_id: UUID) -> dict[str, Any]:
    with engine.connect() as conn:
        row = conn.execute(
            select(access_tokens).where(access_tokens.c.id == token_id)
        ).one()
    return dict(row._mapping)


def _count(engine: Engine, table: Table) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def _set(engine: Engine, token_id: UUID, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(access_tokens).where(access_tokens.c.id == token_id).values(**values)
        )


# --------------------------------------------------------------------------
# Issuing
# --------------------------------------------------------------------------


def test_issue_creates_a_member_and_stores_only_the_hash(
    service: PrincipalService, bound_engine: Engine
) -> None:
    issued = service.issue_token("bob", label="laptop")

    assert issued.user == "bob"
    assert issued.role == "member"
    assert issued.prefix == issued.token[:12]
    row = _token_row(bound_engine, issued.id)
    assert row["token_hash"] == hashlib.sha256(issued.token.encode()).hexdigest()
    assert row["prefix"] == issued.prefix
    assert row["label"] == "laptop"
    assert issued.token not in str(row.values())
    with bound_engine.connect() as conn:
        dumped = conn.execute(
            text("SELECT string_agg(t::text, ' ') FROM ixora.access_tokens t")
        ).scalar_one()
    assert issued.token not in dumped


def test_expiry_defaults_to_90_days_and_none_never_expires(
    service: PrincipalService,
) -> None:
    before = datetime.now(UTC)
    default = service.issue_token("bob")
    never = service.issue_token("bob", expires_in_days=None)

    assert default.expires_at is not None
    assert (
        timedelta(days=90)
        <= default.expires_at - before
        <= timedelta(days=90, minutes=1)
    )
    assert never.expires_at is None


def test_roles(service: PrincipalService) -> None:
    root = service.issue_token("root", role="admin")
    again = service.issue_token("root")  # no role: keeps the existing one

    assert root.role == again.role == "admin"
    with pytest.raises(ValueError, match="exists with role admin"):
        service.issue_token("root", role="member")
    with pytest.raises(ValueError, match="Invalid role"):
        service.issue_token("eve", role="owner")
    with pytest.raises(ValueError, match="reserved"):
        service.issue_token("local", role="admin")
    with pytest.raises(ValueError, match="Invalid user name"):
        service.issue_token("Eve")
    assert service.get("eve") is None


def test_created_by_is_recorded(
    service: PrincipalService, bound_engine: Engine
) -> None:
    root = service.issue_token("root", role="admin")
    admin = service.authenticate(root.token)

    issued = service.issue_token("bob", created_by=admin)

    assert admin is not None
    assert _token_row(bound_engine, issued.id)["created_by"] == admin.id


# --------------------------------------------------------------------------
# Authenticating
# --------------------------------------------------------------------------


def test_authenticate(service: PrincipalService) -> None:
    issued = service.issue_token("bob")

    principal = service.authenticate(issued.token)

    assert principal is not None
    assert (principal.name, principal.role, principal.token_id) == (
        "bob",
        "member",
        issued.id,
    )
    assert service.get("bob") == Principal(principal.id, "bob", "member")


def test_unknown_and_mistyped_tokens(service: PrincipalService) -> None:
    issued = service.issue_token("bob")
    typo = issued.token[:-1] + ("0" if issued.token[-1] != "0" else "1")

    assert service.authenticate(generate_token()) is None
    assert service.authenticate(typo) is None
    assert service.authenticate("") is None


def test_revoked_token(service: PrincipalService, bound_engine: Engine) -> None:
    issued = service.issue_token("bob")

    assert service.revoke_token(issued.id) is True
    first = _token_row(bound_engine, issued.id)["revoked_at"]
    assert service.revoke_token(issued.id) is True  # idempotent
    assert _token_row(bound_engine, issued.id)["revoked_at"] == first
    assert service.authenticate(issued.token) is None
    assert service.revoke_token(uuid4()) is False


def test_expired_token(service: PrincipalService, bound_engine: Engine) -> None:
    issued = service.issue_token("bob", expires_in_days=1)
    _set(bound_engine, issued.id, expires_at=datetime.now(UTC) - timedelta(seconds=1))

    assert service.authenticate(issued.token) is None


def test_disabled_principal(service: PrincipalService, bound_engine: Engine) -> None:
    issued = service.issue_token("bob")
    with bound_engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.name == "bob")
            .values(disabled_at=func.now())
        )

    assert service.authenticate(issued.token) is None
    assert service.get("bob") is None
    with pytest.raises(ValueError, match="disabled"):
        service.issue_token("bob")


def test_last_used_is_written_at_most_every_five_minutes(
    service: PrincipalService, bound_engine: Engine
) -> None:
    issued = service.issue_token("bob")
    assert _token_row(bound_engine, issued.id)["last_used_at"] is None

    service.authenticate(issued.token)
    first = _token_row(bound_engine, issued.id)["last_used_at"]
    service.authenticate(issued.token)

    assert first is not None
    assert _token_row(bound_engine, issued.id)["last_used_at"] == first

    stale = datetime.now(UTC) - timedelta(minutes=5, seconds=1)
    _set(bound_engine, issued.id, last_used_at=stale)
    service.authenticate(issued.token)

    assert _token_row(bound_engine, issued.id)["last_used_at"] > stale


# --------------------------------------------------------------------------
# Listing
# --------------------------------------------------------------------------


def test_list_tokens(service: PrincipalService) -> None:
    root = service.issue_token("root", role="admin", label="a")
    bob = service.issue_token("bob", label="b")
    service.revoke_token(bob.id)

    everyone = service.list_tokens()
    only_bob = service.list_tokens(principal_name="bob")

    assert [(t.id, t.user, t.role) for t in everyone] == [
        (root.id, "root", "admin"),
        (bob.id, "bob", "member"),
    ]
    assert [t.id for t in only_bob] == [bob.id]
    assert only_bob[0].revoked_at is not None
    assert service.list_tokens(principal_name="nobody") == []


# --------------------------------------------------------------------------
# Through the middleware
# --------------------------------------------------------------------------


@pytest.fixture
def client(bound_engine: Engine) -> TestClient:
    app = FastAPI()

    @app.get("/protected")
    def _protected(request: Request) -> dict[str, Any]:
        return {"user_id": request.state.user_id}

    app.add_middleware(IxoraAuthMiddleware)
    return TestClient(app)


def test_middleware_refuses_revoked_and_expired_tokens(
    client: TestClient, service: PrincipalService, bound_engine: Engine
) -> None:
    live = service.issue_token("bob")
    revoked = service.issue_token("bob")
    expired = service.issue_token("bob")
    service.revoke_token(revoked.id)
    _set(bound_engine, expired.id, expires_at=datetime.now(UTC) - timedelta(days=1))

    ok = client.get("/protected", headers={"Authorization": f"Bearer {live.token}"})

    assert ok.status_code == 200
    assert ok.json()["user_id"] == "bob"
    for token in (revoked.token, expired.token, generate_token()):
        response = client.get(
            "/protected", headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 401


# --------------------------------------------------------------------------
# Boot and operator bootstrap
# --------------------------------------------------------------------------


def test_bootstrap_admin_is_idempotent(
    service: PrincipalService, bound_engine: Engine
) -> None:
    token = generate_token()  # what the laptop CLI generates; only the hash is sent

    service.ensure_bootstrap_admin(hash_token(token))
    service.ensure_bootstrap_admin(hash_token(token))

    principal = service.authenticate(token)
    assert principal is not None
    assert (principal.name, principal.role) == ("admin", "admin")
    [info] = service.list_tokens(principal_name="admin")
    assert (info.label, info.prefix, info.expires_at) == ("bootstrap", "ixp_", None)
    assert _count(bound_engine, principals) == 1
    assert _count(bound_engine, access_tokens) == 1


def test_a_revoked_bootstrap_token_stays_revoked(service: PrincipalService) -> None:
    token = generate_token()
    service.ensure_bootstrap_admin(hash_token(token))
    [info] = service.list_tokens(principal_name="admin")
    service.revoke_token(info.id)

    service.ensure_bootstrap_admin(hash_token(token))

    assert service.authenticate(token) is None


def test_a_new_bootstrap_hash_revokes_the_earlier_bootstrap_token(
    service: PrincipalService, caplog: pytest.LogCaptureFixture
) -> None:
    """A reinstall generates a new admin token; the old one must stop working."""
    old, new = generate_token(), generate_token()
    service.ensure_bootstrap_admin(hash_token(old))
    minted = service.issue_token(
        "admin", role="admin", label="mint-admin", expires_in_days=None
    )

    with caplog.at_level("WARNING", logger="auth.principals"):
        service.ensure_bootstrap_admin(hash_token(new))

    assert service.authenticate(old) is None
    assert service.authenticate(new) is not None
    # Only bootstrap tokens are replaced: a minted admin token stays.
    assert service.authenticate(minted.token) is not None
    assert "Revoked 1 earlier bootstrap token(s) of admin" in caplog.text

    # Booting again with the same hash revokes nothing more.
    caplog.clear()
    with caplog.at_level("WARNING", logger="auth.principals"):
        service.ensure_bootstrap_admin(hash_token(new))
    assert "Revoked" not in caplog.text
    assert service.authenticate(new) is not None


def test_bootstrap_admin_refuses_a_member_named_admin(
    service: PrincipalService,
) -> None:
    service.issue_token("admin")

    with pytest.raises(ValueError, match="exists with role member"):
        service.ensure_bootstrap_admin(hash_token(generate_token()))


def test_local_principal_is_idempotent(
    service: PrincipalService, bound_engine: Engine
) -> None:
    assert service.ensure_local_principal() == LOCAL_PRINCIPAL
    assert service.ensure_local_principal() == LOCAL_PRINCIPAL

    assert service.get("local") == LOCAL_PRINCIPAL
    assert _count(bound_engine, principals) == 1


def test_bootstrap_auth(
    monkeypatch: pytest.MonkeyPatch, service: PrincipalService, bound_engine: Engine
) -> None:
    token = generate_token()
    monkeypatch.setenv("IXORA_AUTH", "none")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", hash_token(token).upper())

    bootstrap_auth()
    bootstrap_auth()

    assert service.get("local") == LOCAL_PRINCIPAL
    admin = service.authenticate(token)
    assert admin is not None and admin.is_admin
    assert _count(bound_engine, principals) == 2
    assert _count(bound_engine, access_tokens) == 1


def test_bootstrap_auth_in_token_mode_without_a_hash_creates_nothing(
    monkeypatch: pytest.MonkeyPatch,
    bound_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")

    bootstrap_auth()

    assert _count(bound_engine, principals) == 0
    # Nobody could administer this instance: the log names the way out.
    assert "python -m auth mint-admin" in caplog.text


def test_bootstrap_auth_is_quiet_once_an_admin_can_sign_in(
    monkeypatch: pytest.MonkeyPatch,
    service: PrincipalService,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")
    service.issue_token("root", role="admin")

    bootstrap_auth()

    assert "mint-admin" not in caplog.text


def test_has_active_admin_token(
    service: PrincipalService, bound_engine: Engine
) -> None:
    assert service.has_active_admin_token() is False
    service.issue_token("bob")
    assert service.has_active_admin_token() is False  # a member's token

    issued = service.issue_token("root", role="admin", expires_in_days=1)
    assert service.has_active_admin_token() is True

    _set(bound_engine, issued.id, expires_at=datetime.now(UTC) - timedelta(seconds=1))
    assert service.has_active_admin_token() is False
    _set(bound_engine, issued.id, expires_at=None, revoked_at=datetime.now(UTC))
    assert service.has_active_admin_token() is False


def test_mint_admin_prints_a_working_token_once(
    capsys: pytest.CaptureFixture[str], service: PrincipalService
) -> None:
    assert auth_cli.main(["mint-admin"]) == 0
    out, err = capsys.readouterr()

    token = out.strip()
    assert out == f"{token}\n"  # stdout carries the token and nothing else
    assert token not in err
    principal = service.authenticate(token)
    assert principal is not None
    assert (principal.name, principal.role) == ("admin", "admin")
    [info] = service.list_tokens(principal_name="admin")
    assert (info.label, info.expires_at) == ("mint-admin", None)


def test_mint_admin_with_a_name_and_refusals(
    capsys: pytest.CaptureFixture[str], service: PrincipalService
) -> None:
    assert auth_cli.main(["mint-admin", "--name", "ops"]) == 0
    token = capsys.readouterr().out.strip()
    principal = service.authenticate(token)
    assert principal is not None
    assert (principal.name, principal.role) == ("ops", "admin")

    service.issue_token("bob")
    assert auth_cli.main(["mint-admin", "--name", "bob"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "exists with role member" in err
