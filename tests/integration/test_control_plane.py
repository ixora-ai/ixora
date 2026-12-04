"""Sign-in from agno's control plane (auth/control_plane.py), end to end.

The ``stack`` fixture's app (agno's ``AuthMiddleware`` with ixora's
authorization, and ixora's caller middleware), with
:class:`~auth.control_plane.ControlPlaneExchange` outside it, as
``install_control_plane`` puts it. The instance is connected through
``PUT /auth/control-plane``; tokens are signed here with a test RSA key standing
in for os.agno.com's.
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
from sqlalchemy import delete, select

import auth.control_plane as control_plane
import auth.router as router_mod
from auth.control_plane import ISSUER, ControlPlaneExchange, ControlPlaneStore
from auth.principals import name_from_email
from db.tables import control_plane as control_plane_table
from db.tables import sign_in_keys

OS_ID = "ixora-test-os"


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
    """The stack with the exchange installed and the instance connected;
    ``token(sub)`` signs a control-plane token, ``admin`` is the bootstrap
    admin's access header, ``connect(**body)`` re-runs the connect route."""
    store = ControlPlaneStore(stack.engine)
    monkeypatch.setattr(control_plane, "get_principal_service", lambda: stack.service)
    monkeypatch.setattr(control_plane, "get_control_plane_store", lambda: store)
    stack.app.dependency_overrides[router_mod.get_control_plane_store] = lambda: store
    stack.app.add_middleware(ControlPlaneExchange)
    admin = _access(stack, stack.admin_key)

    def connect(**body: Any) -> Any:
        body = {"os_id": OS_ID, "public_key": _pem(rsa_key), **body}
        return stack.client.put("/auth/control-plane", json=body, headers=admin)

    def token(sub: str, key: Any = rsa_key, **claims: Any) -> dict[str, str]:
        now = int(time.time())
        body = {
            "sub": sub,
            "aud": OS_ID,
            "iss": ISSUER,
            "iat": now,
            "exp": now + 300,
            **claims,
        }
        return _bearer(jwt.encode(body, key, algorithm="RS256"))

    assert connect().status_code == 200
    yield SimpleNamespace(
        **vars(stack), token=token, admin=admin, connect=connect, store=store
    )
    with stack.engine.begin() as conn:
        conn.execute(delete(control_plane_table))


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _access(stack: SimpleNamespace, key: str) -> dict[str, str]:
    response = stack.client.post("/auth/token", headers=_bearer(key))
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


def _invite(cp: SimpleNamespace, name: str, email: str, role: str = "member") -> None:
    response = cp.client.post(
        "/auth/users",
        json={"name": name, "role": role, "email": email},
        headers=cp.admin,
    )
    assert response.status_code == 201, response.text


def _error(response: Any) -> tuple[int, str]:
    return response.status_code, response.json().get("error_id")


def test_connect_status_disconnect(cp: SimpleNamespace, rsa_key: Any) -> None:
    status = cp.client.get("/auth/control-plane", headers=cp.admin).json()
    assert status["connected"] is True
    assert status["os_id"] == OS_ID
    assert status["join_mode"] == "invite"
    assert status["connected_by"] == "admin"
    assert status["fingerprint"].startswith("SHA256:")

    # The one-line PEM os.agno.com shows is accepted.
    one_line = _pem(rsa_key).replace("\n", "\\n")
    assert cp.connect(public_key=one_line).status_code == 200
    assert _error(cp.connect(public_key="not a key")) == (422, "invalid_public_key")
    ec_key = _pem(ec.generate_private_key(ec.SECP256R1()))
    assert _error(cp.connect(public_key=ec_key)) == (422, "invalid_public_key")

    gone = cp.client.delete("/auth/control-plane", headers=cp.admin)
    assert gone.status_code == 200, gone.text
    assert cp.client.get("/auth/control-plane", headers=cp.admin).json() == {
        "connected": False,
        "os_id": None,
        "fingerprint": None,
        "join_mode": None,
        "connected_by": None,
        "connected_at": None,
    }
    again = cp.client.delete("/auth/control-plane", headers=cp.admin)
    assert _error(again) == (404, "not_connected")


def test_member_cannot_connect(cp: SimpleNamespace) -> None:
    _invite(cp, "mem", "mem@example.com")
    member = cp.token("mem@example.com")
    assert cp.client.get("/auth/me", headers=member).status_code == 200
    assert cp.client.get("/auth/control-plane", headers=member).status_code == 403
    put = cp.client.put(
        "/auth/control-plane", json={"os_id": "x", "public_key": "y"}, headers=member
    )
    assert put.status_code == 403


def test_invited_email_is_the_same_user_as_the_cli(cp: SimpleNamespace) -> None:
    _invite(cp, "william.smith", "William.Smith@IBM.com ")
    me = cp.client.get("/auth/me", headers=cp.token("william.smith@ibm.com")).json()
    assert (me["user_id"], me["name"], me["role"]) == (
        "william.smith",
        "william.smith",
        "member",
    )
    assert me["email"] == "william.smith@ibm.com"
    assert me["sign_in_key"]["kind"] == "control_plane"

    run = cp.client.post(
        "/agents/a1/runs", headers=cp.token("william.smith@ibm.com")
    ).json()
    assert run["user_id"] == "william.smith"

    users = {
        u["name"]: u for u in cp.client.get("/auth/users", headers=cp.admin).json()
    }
    assert users["william.smith"]["email"] == "william.smith@ibm.com"
    assert users["william.smith"]["control_plane_seen_at"] is not None
    # An os.agno.com sign-in activates an invited user.
    assert users["william.smith"]["status"] == "active"


def test_unknown_email_is_refused(cp: SimpleNamespace) -> None:
    refused = cp.client.get("/auth/me", headers=cp.token("nobody@example.com"))
    assert _error(refused) == (403, "not_invited")
    assert "ixora users invite nobody@example.com" in refused.json()["detail"]


def test_auto_join_makes_a_member(cp: SimpleNamespace) -> None:
    assert cp.connect(join_mode="auto").status_code == 200
    me = cp.client.get("/auth/me", headers=cp.token("Jane.Doe@example.com")).json()
    assert (me["name"], me["role"], me["email"]) == (
        "jane.doe",
        "member",
        "jane.doe@example.com",
    )
    # Another org's jane.doe gets a free name.
    other = cp.client.get("/auth/me", headers=cp.token("jane.doe@other.com")).json()
    assert other["name"] == "jane.doe-2"


def test_admin_needs_the_allowance(cp: SimpleNamespace) -> None:
    edit = cp.client.patch(
        "/auth/users/admin", json={"email": "boss@example.com"}, headers=cp.admin
    )
    assert edit.status_code == 200, edit.text
    refused = cp.client.get("/auth/me", headers=cp.token("boss@example.com"))
    assert _error(refused) == (403, "control_plane_admin")

    allowed = cp.client.patch(
        "/auth/users/admin", json={"allow_control_plane": True}, headers=cp.admin
    )
    assert allowed.json()["user"]["control_plane_allowed"] is True
    me = cp.client.get("/auth/me", headers=cp.token("boss@example.com")).json()
    assert (me["name"], me["role"]) == ("admin", "admin")

    # Taking it away stops the next request.
    cp.client.patch(
        "/auth/users/admin", json={"allow_control_plane": False}, headers=cp.admin
    )
    again = cp.client.get("/auth/me", headers=cp.token("boss@example.com"))
    assert _error(again) == (403, "control_plane_admin")


def test_email_change_revokes_the_old_account(cp: SimpleNamespace) -> None:
    _invite(cp, "eve", "eve@example.com")
    first = cp.client.get("/auth/me", headers=cp.token("eve@example.com")).json()
    key_id = first["sign_in_key"]["id"]
    # A token for the old email stops at its next request.
    held = cp.token("eve@example.com")

    cp.client.patch(
        "/auth/users/eve", json={"email": "eve@new.example.com"}, headers=cp.admin
    )
    with cp.engine.connect() as conn:
        revoked = conn.scalar(
            select(sign_in_keys.c.revoked_at).where(sign_in_keys.c.id == key_id)
        )
    assert revoked is not None
    assert _error(cp.client.get("/auth/me", headers=held)) == (403, "not_invited")
    now = cp.client.get("/auth/me", headers=cp.token("eve@new.example.com")).json()
    assert now["name"] == "eve"
    assert now["sign_in_key"]["id"] != key_id

    cleared = cp.client.patch("/auth/users/eve", json={"email": None}, headers=cp.admin)
    assert cleared.json()["user"]["email"] is None
    assert _error(
        cp.client.get("/auth/me", headers=cp.token("eve@new.example.com"))
    ) == (403, "not_invited")


def test_email_is_unique_and_validated(cp: SimpleNamespace) -> None:
    _invite(cp, "ann", "ann@example.com")
    taken = cp.client.post(
        "/auth/users",
        json={"name": "ann2", "role": "member", "email": "ANN@example.com"},
        headers=cp.admin,
    )
    assert _error(taken) == (409, "email_taken")
    bad = cp.client.patch(
        "/auth/users/ann", json={"email": "not-an-email"}, headers=cp.admin
    )
    assert _error(bad) == (422, "invalid_email")
    empty = cp.client.patch("/auth/users/ann", json={}, headers=cp.admin)
    assert empty.status_code == 422


def test_disconnect_and_key_change_revoke_sign_ins(
    cp: SimpleNamespace, rsa_key: Any
) -> None:
    _invite(cp, "rev", "rev@example.com")
    assert (
        cp.client.get("/auth/me", headers=cp.token("rev@example.com")).status_code
        == 200
    )

    # A new key: old-key tokens fail, the user's key is revoked, new-key ones work.
    new_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert cp.connect(public_key=_pem(new_key)).status_code == 200
    old = cp.client.get("/auth/me", headers=cp.token("rev@example.com"))
    assert _error(old) == (401, "invalid_token")
    assert "control-plane connect" in old.json()["detail"]
    fresh = cp.client.get("/auth/me", headers=cp.token("rev@example.com", key=new_key))
    assert fresh.status_code == 200

    gone = cp.client.delete("/auth/control-plane", headers=cp.admin).json()
    assert gone["revoked_sign_in_keys"] == 1
    off = cp.client.get("/auth/me", headers=cp.token("rev@example.com", key=new_key))
    assert _error(off) == (401, "invalid_token")
    # The CLI still works.
    assert cp.client.get("/auth/me", headers=cp.admin).status_code == 200


def test_disabled_user_is_refused(cp: SimpleNamespace) -> None:
    _invite(cp, "dis", "dis@example.com")
    assert (
        cp.client.post("/auth/users/dis:disable", headers=cp.admin).status_code == 200
    )
    refused = cp.client.get("/auth/me", headers=cp.token("dis@example.com"))
    assert _error(refused) == (401, "account_disabled")


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "another-os"},
        {"iss": "someone-else"},
        {"exp": int(time.time()) - 10},
    ],
    ids=["wrong-audience", "wrong-issuer", "expired"],
)
def test_bad_control_plane_token_is_401(cp: SimpleNamespace, claims: dict) -> None:
    _invite(cp, "bad", "bad@example.com")
    response = cp.client.get("/auth/me", headers=cp.token("bad@example.com", **claims))
    assert _error(response) == (401, "invalid_token")


def test_sub_must_be_an_email(cp: SimpleNamespace) -> None:
    response = cp.client.get("/auth/me", headers=cp.token("user_123"))
    assert _error(response) == (401, "invalid_token")


def test_token_from_another_key_is_401(cp: SimpleNamespace) -> None:
    _invite(cp, "fk", "fk@example.com")
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    response = cp.client.get("/auth/me", headers=cp.token("fk@example.com", key=other))
    assert _error(response) == (401, "invalid_token")


def test_public_key_as_hs256_secret_is_refused(
    cp: SimpleNamespace, rsa_key: rsa.RSAPrivateKey
) -> None:
    """The algorithm-confusion forgery: an HS256 token keyed with the public
    key. The exchange leaves it alone (not RS256) and agno refuses it."""
    _invite(cp, "conf", "conf@example.com")
    now = int(time.time())
    claims = {"sub": "conf@example.com", "aud": OS_ID, "iss": ISSUER, "exp": now + 60}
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


def test_not_connected_is_401(cp: SimpleNamespace) -> None:
    _invite(cp, "nc", "nc@example.com")
    cp.client.delete("/auth/control-plane", headers=cp.admin)
    response = cp.client.get("/auth/me", headers=cp.token("nc@example.com"))
    assert _error(response) == (401, "invalid_token")
    assert "control-plane connect" in response.json()["detail"]


def test_parallel_first_sign_ins_make_one_key(cp: SimpleNamespace) -> None:
    from concurrent.futures import ThreadPoolExecutor

    _invite(cp, "burst", "burst@example.com")
    with ThreadPoolExecutor(8) as pool:
        keys = list(
            pool.map(
                lambda _: (
                    cp.service.control_plane_sign_in(
                        "burst@example.com", join=False
                    ).key_id
                ),
                range(8),
            )
        )
    assert len(set(keys)) == 1


def test_parallel_auto_joins_make_one_user(cp: SimpleNamespace) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(8) as pool:
        names = list(
            pool.map(
                lambda _: (
                    cp.service.control_plane_sign_in(
                        "crowd@example.com", join=True
                    ).name
                ),
                range(8),
            )
        )
    assert set(names) == {"crowd"}


@pytest.mark.parametrize(
    ("email", "name"),
    [
        ("local@example.com", "local-user"),
        ("...@example.com", "user"),
        ("a+b c@example.com", "a-b-c"),
        (f"{'x' * 80}@example.com", "x" * 60),
    ],
)
def test_name_from_email(stack: SimpleNamespace, email: str, name: str) -> None:
    with stack.engine.connect() as conn:
        assert name_from_email(conn, email) == name


def test_invite_by_email_alone_names_the_user(cp: SimpleNamespace) -> None:
    invited = cp.client.post(
        "/auth/users", json={"email": "Mary.Jones@ibm.com"}, headers=cp.admin
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["name"] == "mary.jones"
    again = cp.client.post(
        "/auth/users", json={"email": "mary.jones@other.com"}, headers=cp.admin
    )
    assert again.json()["name"] == "mary.jones-2"
    neither = cp.client.post("/auth/users", json={}, headers=cp.admin)
    assert neither.status_code == 422


def test_promotion_to_admin_revokes_the_login_link_key(cp: SimpleNamespace) -> None:
    """A member's os.agno.com session mints a login link; once they become an
    admin without the allowance, the key the link gave stops too."""
    _invite(cp, "climber", "climber@example.com")
    member = cp.token("climber@example.com")
    link = cp.client.post("/auth/login-links", headers=member)
    assert link.status_code == 201, link.text
    signed_in = cp.client.post(
        "/auth/login",
        json={"code": link.json()["code"], "client": "browser", "label": "ui"},
    )
    assert signed_in.status_code == 200, signed_in.text
    browser_key = signed_in.json()["sign_in_key"]
    assert (
        cp.client.post("/auth/token", headers=_bearer(browser_key)).status_code == 200
    )

    promoted = cp.client.patch(
        "/auth/users/climber", json={"role": "admin"}, headers=cp.admin
    )
    assert promoted.status_code == 200, promoted.text
    assert (
        cp.client.post("/auth/token", headers=_bearer(browser_key)).status_code == 401
    )
    refused = cp.client.get("/auth/me", headers=cp.token("climber@example.com"))
    assert _error(refused) == (403, "control_plane_admin")


def test_invite_code_still_redeems_after_an_os_agno_sign_in(
    cp: SimpleNamespace,
) -> None:
    """CLI first: a user who signed in from os.agno.com before redeeming their
    invite code still redeems it, as the same user."""
    invited = cp.client.post(
        "/auth/users",
        json={"name": "late", "role": "member", "email": "late@example.com"},
        headers=cp.admin,
    )
    code = invited.json()["code"]
    assert (
        cp.client.get("/auth/me", headers=cp.token("late@example.com")).status_code
        == 200
    )

    redeemed = cp.client.post(
        "/auth/login",
        json={
            "code": code,
            "password": "a-long-test-password",
            "client": "cli",
            "label": "t",
        },
    )
    assert redeemed.status_code == 200, redeemed.text
    assert redeemed.json()["user"]["name"] == "late"
