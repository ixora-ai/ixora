"""Access JWTs: claims, audience, lifetime, and keys derived from the vault keyring."""

from __future__ import annotations

import base64
import re
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import jwt
import pytest

from auth import issuer
from auth.scopes import ADMIN_SCOPE
from vault.keyring import KEY_BYTES


def _line(fill: int) -> str:
    return base64.urlsafe_b64encode(bytes([fill]) * KEY_BYTES).rstrip(b"=").decode()


@pytest.fixture
def key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "vault.key"
    path.write_text(_line(1) + "\n" + _line(2) + "\n")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(path))
    issuer.signing_keys.cache_clear()
    yield path
    issuer.signing_keys.cache_clear()


def test_one_key_per_keyring_line_stable_and_not_the_vault_key(key_file: Path) -> None:
    keys = issuer.signing_keys()

    assert len(keys) == 2
    assert keys[0] != keys[1]
    assert _line(1) not in keys
    issuer.signing_keys.cache_clear()
    assert issuer.signing_keys() == keys  # derivation is deterministic


def test_claims(key_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IXORA_SYSTEM_ID", "prod")
    sid = uuid4()

    token = issuer.issue("bob", "member", sid)
    claims = jwt.decode(
        token, issuer.signing_keys()[0], algorithms=["HS256"], audience="ixora:prod"
    )

    assert claims["sub"] == "bob"
    assert claims["role"] == "member"
    assert claims["sid"] == str(sid)
    # agno decides a member by their role, never by the token.
    assert claims["scopes"] == []
    assert claims["exp"] - claims["iat"] == 900
    assert "session_id" not in claims


def test_every_token_has_its_own_jti_under_its_sign_in_keys_id(key_file: Path) -> None:
    """``<sid>.<12 hex>``: agno records it as the token reference of each
    decision row, and the prefix links the row to the sign-in key."""
    sid = uuid4()

    jtis = [
        jwt.decode(
            issuer.issue("bob", "member", sid),
            issuer.signing_keys()[0],
            algorithms=["HS256"],
            audience=issuer.audience(),
        )["jti"]
        for _ in range(3)
    ]

    assert all(re.fullmatch(f"{sid}\\.[0-9a-f]{{12}}", jti) for jti in jtis)
    assert len(set(jtis)) == 3
    assert all(len(jti) == 49 and jti[:36] == str(sid) for jti in jtis)


@pytest.mark.parametrize(
    ("role", "scopes"), [("admin", [ADMIN_SCOPE]), ("member", []), ("ops", [])]
)
def test_only_an_admin_token_carries_a_scope(
    key_file: Path, role: str, scopes: list[str]
) -> None:
    claims = jwt.decode(
        issuer.issue("devuser", role, uuid4()),
        issuer.signing_keys()[0],
        algorithms=["HS256"],
        audience=issuer.audience(),
    )

    assert (claims["role"], claims["scopes"]) == (role, scopes)


def test_audience_defaults_to_the_default_system(key_file: Path) -> None:
    assert issuer.audience() == "ixora:default"


def test_the_active_line_signs_and_an_older_line_still_verifies(key_file: Path) -> None:
    token = issuer.issue("admin", "admin", uuid4())

    with pytest.raises(jwt.InvalidSignatureError):
        jwt.decode(
            token,
            issuer.signing_keys()[1],
            algorithms=["HS256"],
            audience=issuer.audience(),
        )
    # After a rotation (a new first line), the old key still verifies.
    key_file.write_text(_line(3) + "\n" + _line(1) + "\n")
    old = issuer.signing_keys()[0]
    issuer.signing_keys.cache_clear()
    assert issuer.signing_keys()[1] == old
