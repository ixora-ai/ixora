"""Access JWTs: what ixora signs and agno's ``AuthMiddleware`` verifies.

An access JWT is HS256 and lasts 15 minutes. Its claims are ``sub`` (the
principal's name), ``scopes`` (the role's bundle at issue time), ``role``,
``sid`` (the sign-in key it was exchanged for), ``aud``, ``iat`` and ``exp``.

The signing keys come from the vault keyring, so there is no new secret: each
keyring line gives one key through HKDF (:meth:`vault.keyring.Keyring.derive`).
The active line's key signs; every line's key verifies, so a vault key rotation
keeps unexpired JWTs valid until the old line is removed.
"""

from __future__ import annotations

import base64
import time
from functools import cache
from typing import Any
from uuid import UUID

import jwt

from auth.principals import Role
from auth.scopes import ROLE_SCOPES
from config import settings
from vault.keyring import Keyring

ALGORITHM = "HS256"
ACCESS_TTL_SECONDS = 900
_INFO = b"ixora-jwt-hs256-v1"


@cache
def signing_keys() -> list[str]:
    """The HS256 keys, active first: base64url (unpadded) of each derived key.

    Read once per process: the key file changes only with a restart.
    """
    keyring = Keyring.load(settings.vault.key_file)
    return [
        base64.urlsafe_b64encode(key).rstrip(b"=").decode()
        for key in keyring.derive(_INFO)
    ]


def audience() -> str:
    """The ``aud`` every access JWT carries and agno requires."""
    return f"ixora:{settings.system.system_id or 'default'}"


def verify(token: str) -> dict[str, Any] | None:
    """The claims of an access JWT ixora signed for this audience, or ``None``.

    For a route outside every AgentOS app (``app.multi_main``'s own), which
    agno's ``AuthMiddleware`` does not cover.
    """
    for key in signing_keys():
        try:
            claims: dict[str, Any] = jwt.decode(
                token, key, algorithms=[ALGORITHM], audience=audience()
            )
        except jwt.InvalidTokenError:
            continue
        return claims
    return None


def issue(name: str, role: Role, sid: UUID) -> str:
    """An access JWT for principal ``name`` holding ``role``'s scopes."""
    now = int(time.time())
    claims = {
        "sub": name,
        "scopes": ROLE_SCOPES[role],
        "role": role,
        "sid": str(sid),
        "aud": audience(),
        "iat": now,
        "exp": now + ACCESS_TTL_SECONDS,
    }
    return jwt.encode(claims, signing_keys()[0], algorithm=ALGORITHM)
