"""Sign-in from agno's control plane (auth/control_plane.py), end to end.

The ``stack`` fixture's app (agno's ``AuthMiddleware`` with ixora's
authorization, and ixora's caller middleware), with
:class:`~auth.control_plane.ControlPlaneExchange` outside it, as
``install_control_plane`` puts it. Tokens are signed here with a test RSA key
standing in for os.agno.com's.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from sqlalchemy import func, select

import auth.control_plane as control_plane
import auth.principals as principals_module
import config
from auth.control_plane import ControlPlaneExchange, check_settings
from db.tables import control_plane_accounts, sign_in_keys

AUDIENCE = "ixora-test-os"


def _pem(key: Any) -> str:
    return (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode()
    )


@pytest.fixture(scope="module")
def rsa_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def cp(
    stack: SimpleNamespace,
    rsa_key: rsa.RSAPrivateKey,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SimpleNamespace]:
    """The stack with control-plane sign-in on; ``token(sub)`` signs a
    control-plane token, ``admin`` is the bootstrap admin's access header."""
    monkeypatch.setenv("IXORA_CONTROL_PLANE_PUBLIC_KEY", _pem(rsa_key))
    monkeypatch.setenv("IXORA_CONTROL_PLANE_AUDIENCE", AUDIENCE)
    config.reload()
    monkeypatch.setattr(control_plane, "get_principal_service", lambda: stack.service)
    stack.app.add_middleware(ControlPlaneExchange)

    def token(sub: str, **claims: Any) -> dict[str, str]:
        now = int(time.time())
        body = {"sub": sub, "aud": AUDIENCE, "iat": now, "exp": now + 300, **claims}
        return _bearer(jwt.encode(body, rsa_key, algorithm="RS256"))

    admin = _access(stack, stack.admin_key)
    yield SimpleNamespace(**vars(stack), token=token, admin=admin)
    config.reload()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _access(stack: SimpleNamespace, key: str) -> dict[str, str]:
    response = stack.client.post("/auth/token", headers=_bearer(key))
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


def _request_id(cp: SimpleNamespace, sub: str) -> int:
    refused = cp.client.get("/auth/me", headers=cp.token(sub, name="William Smith"))
    assert refused.status_code == 403, refused.text
    assert refused.json()["error_id"] == "not_linked"
    [pending] = [
        r
        for r in cp.client.get("/auth/access-requests", headers=cp.admin).json()
        if r["subject"] == sub
    ]
    assert pending["display"] == "William Smith"
    return pending["id"]


def test_unlinked_account_is_refused_and_recorded(cp: SimpleNamespace) -> None:
    request = _request_id(cp, "user_unlinked")
    response = cp.client.get("/auth/me", headers=cp.token("user_unlinked"))
    assert response.status_code == 403
    assert f"request {request}" in response.json()["detail"]
    # A second sign-in refreshes the one request.
    with cp.engine.connect() as conn:
        assert (
            conn.scalar(select(func.count()).select_from(control_plane_accounts)) == 1
        )


def test_linked_admin_is_the_same_user_as_the_cli(cp: SimpleNamespace) -> None:
    request = _request_id(cp, "user_admin")
    linked = cp.client.post(
        "/auth/users/admin:link", json={"request": request}, headers=cp.admin
    )
    assert linked.status_code == 200, linked.text
    assert linked.json() == {"name": "admin", "subject": "user_admin"}

    me = cp.client.get("/auth/me", headers=cp.token("user_admin")).json()
    assert (me["user_id"], me["name"], me["role"]) == ("admin", "admin", "admin")
    assert me["control_plane"] == "user_admin"
    assert me["sign_in_key"]["kind"] == "control_plane"

    # A run from os.agno.com and one from the CLI belong to the same user.
    web = cp.client.post("/agents/a1/runs", headers=cp.token("user_admin")).json()
    cli = cp.client.post("/agents/a1/runs", headers=cp.admin).json()
    assert web["user_id"] == cli["user_id"] == "admin"

    users = {
        u["name"]: u for u in cp.client.get("/auth/users", headers=cp.admin).json()
    }
    assert users["admin"]["control_plane"] == "user_admin"
    # The request is no longer pending.
    assert cp.client.get("/auth/access-requests", headers=cp.admin).json() == []


def test_invite_with_request_links_in_one_step(cp: SimpleNamespace) -> None:
    request = _request_id(cp, "user_william")
    invited = cp.client.post(
        "/auth/users",
        json={"name": "william", "role": "member", "request": request},
        headers=cp.admin,
    )
    assert invited.status_code == 201, invited.text
    me = cp.client.get("/auth/me", headers=cp.token("user_william")).json()
    assert (me["name"], me["role"]) == ("william", "member")
    users = {
        u["name"]: u for u in cp.client.get("/auth/users", headers=cp.admin).json()
    }
    assert users["william"]["status"] == "active"


def test_link_refusals(cp: SimpleNamespace) -> None:
    missing = cp.client.post(
        "/auth/users/admin:link", json={"request": 999}, headers=cp.admin
    )
    assert missing.status_code == 404
    assert missing.json()["error_id"] == "request_not_found"
    first = _request_id(cp, "user_one")
    second = _request_id(cp, "user_two")
    assert (
        cp.client.post(
            "/auth/users/admin:link", json={"request": first}, headers=cp.admin
        ).status_code
        == 200
    )
    again = cp.client.post(
        "/auth/users/admin:link", json={"request": second}, headers=cp.admin
    )
    assert again.status_code == 409
    assert again.json()["error_id"] == "already_linked"
    # Linking needs users:write: the token of a linked member is refused.
    member_request = _request_id(cp, "user_member")
    cp.client.post(
        "/auth/users",
        json={"name": "mem", "role": "member", "request": member_request},
        headers=cp.admin,
    )
    by_member = cp.client.post(
        "/auth/users/admin:link",
        json={"request": second},
        headers=cp.token("user_member"),
    )
    assert by_member.status_code == 403


def test_unlink_revokes_the_sign_in(cp: SimpleNamespace) -> None:
    request = _request_id(cp, "user_gone")
    cp.client.post(
        "/auth/users/admin:link", json={"request": request}, headers=cp.admin
    )
    assert cp.client.get("/auth/me", headers=cp.token("user_gone")).status_code == 200
    unlinked = cp.client.post("/auth/users/admin:unlink", headers=cp.admin)
    assert unlinked.json() == {"name": "admin", "subject": "user_gone"}
    after = cp.client.get("/auth/me", headers=cp.token("user_gone"))
    assert after.json()["error_id"] == "not_linked"
    with cp.engine.connect() as conn:
        live = conn.scalar(
            select(func.count())
            .select_from(sign_in_keys)
            .where(
                sign_in_keys.c.kind == "control_plane",
                sign_in_keys.c.revoked_at.is_(None),
            )
        )
    assert live == 0
    again = cp.client.post("/auth/users/admin:unlink", headers=cp.admin)
    assert again.status_code == 404


def test_disabled_user_is_refused(cp: SimpleNamespace) -> None:
    request = _request_id(cp, "user_dis")
    cp.client.post(
        "/auth/users",
        json={"name": "dis", "role": "member", "request": request},
        headers=cp.admin,
    )
    assert (
        cp.client.post("/auth/users/dis:disable", headers=cp.admin).status_code == 200
    )
    refused = cp.client.get("/auth/me", headers=cp.token("user_dis"))
    assert refused.status_code == 401
    assert refused.json()["error_id"] == "account_disabled"


def test_disable_revokes_the_key_and_a_later_sign_in_makes_one(
    cp: SimpleNamespace,
) -> None:
    request = _request_id(cp, "user_reset")
    cp.client.post(
        "/auth/users",
        json={"name": "res", "role": "member", "request": request},
        headers=cp.admin,
    )
    first = cp.client.get("/auth/me", headers=cp.token("user_reset")).json()
    cp.service.disable("res")
    cp.service.enable("res")
    second = cp.client.get("/auth/me", headers=cp.token("user_reset")).json()
    assert second["name"] == "res"
    assert second["sign_in_key"]["id"] != first["sign_in_key"]["id"]


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-os"},
        {"exp": int(time.time()) - 10},
    ],
    ids=["wrong-audience", "expired"],
)
def test_bad_control_plane_token_is_401(cp: SimpleNamespace, claims: dict) -> None:
    response = cp.client.get("/auth/me", headers=cp.token("user_x", **claims))
    assert response.status_code == 401
    assert response.json()["error_id"] == "invalid_token"


def test_token_from_another_key_is_401(cp: SimpleNamespace) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())
    forged = jwt.encode(
        {"sub": "user_admin", "aud": AUDIENCE, "exp": now + 60},
        other,
        algorithm="RS256",
    )
    assert cp.client.get("/auth/me", headers=_bearer(forged)).status_code == 401


def test_public_key_as_hs256_secret_is_refused(
    cp: SimpleNamespace, rsa_key: rsa.RSAPrivateKey
) -> None:
    """The algorithm-confusion forgery: an HS256 token keyed with the public
    key. The exchange leaves it alone (not RS256) and agno refuses it."""
    request = _request_id(cp, "user_conf")
    cp.client.post(
        "/auth/users/admin:link", json={"request": request}, headers=cp.admin
    )
    now = int(time.time())
    claims = {"sub": "user_conf", "aud": AUDIENCE, "exp": now + 60}
    forged = _hs256(claims, _pem(rsa_key).encode())
    assert cp.client.get("/auth/me", headers=_bearer(forged)).status_code == 401
    unsigned = jwt.encode(claims, None, algorithm="none")
    assert cp.client.get("/auth/me", headers=_bearer(unsigned)).status_code == 401


def _hs256(claims: dict[str, Any], secret: bytes) -> str:
    """HS256 by hand: PyJWT refuses a PEM as an HMAC secret."""
    import base64
    import hashlib
    import hmac
    import json

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = b64(json.dumps(claims).encode())
    sig = hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(sig)}"


def test_pending_requests_are_capped(
    cp: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(principals_module, "MAX_PENDING_REQUESTS", 2)
    for sub in ("user_a", "user_b", "user_c"):
        cp.client.get("/auth/me", headers=cp.token(sub))
    subjects = {
        r["subject"]
        for r in cp.client.get("/auth/access-requests", headers=cp.admin).json()
    }
    assert subjects == {"user_b", "user_c"}


def test_off_without_settings(
    stack: SimpleNamespace, rsa_key: rsa.RSAPrivateKey
) -> None:
    """No exchange installed: agno refuses an RS256 token."""
    now = int(time.time())
    token = jwt.encode(
        {"sub": "user_admin", "aud": AUDIENCE, "exp": now + 60},
        rsa_key,
        algorithm="RS256",
    )
    assert stack.client.get("/auth/me", headers=_bearer(token)).status_code == 401


def test_check_settings(
    monkeypatch: pytest.MonkeyPatch, rsa_key: rsa.RSAPrivateKey
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_CONTROL_PLANE_PUBLIC_KEY", _pem(rsa_key))
    monkeypatch.delenv("IXORA_CONTROL_PLANE_AUDIENCE", raising=False)
    config.reload()
    with pytest.raises(RuntimeError, match="both"):
        check_settings()
    monkeypatch.setenv("IXORA_CONTROL_PLANE_AUDIENCE", AUDIENCE)
    monkeypatch.setenv(
        "IXORA_CONTROL_PLANE_PUBLIC_KEY", _pem(ec.generate_private_key(ec.SECP256R1()))
    )
    config.reload()
    with pytest.raises(RuntimeError, match="RSA"):
        check_settings()
    monkeypatch.setenv(
        "IXORA_CONTROL_PLANE_PUBLIC_KEY", _pem(rsa_key).replace("\n", "\\n")
    )
    config.reload()
    check_settings()  # one env line with literal \n is a valid PEM
    config.reload()


def test_parallel_first_sign_ins_make_one_key(cp: SimpleNamespace) -> None:
    from concurrent.futures import ThreadPoolExecutor

    request = _request_id(cp, "user_burst")
    cp.client.post(
        "/auth/users/admin:link", json={"request": request}, headers=cp.admin
    )
    with ThreadPoolExecutor(8) as pool:
        codes = list(
            pool.map(
                lambda _: cp.service.control_plane_sign_in("user_burst", None).key_id,
                range(8),
            )
        )
    assert len(set(codes)) == 1
