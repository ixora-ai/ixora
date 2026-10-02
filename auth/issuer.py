"""Access JWTs: what ixora signs and agno's ``AuthMiddleware`` verifies.

An access JWT is HS256 and lasts 15 minutes. Its claims are ``sub`` (the
principal's name), ``scopes``, ``role`` (the role's name at issue time),
``sid`` (the sign-in key it was exchanged for), ``jti``, ``aud``, ``iat`` and
``exp``.

``scopes`` is ``["agent_os:admin"]`` for an admin and empty for everyone else.
agno decides a non-admin's requests from their role in agno's role store, and
the caller middleware reads the same role's scopes (:mod:`auth.caller`), so a
role edit applies without a new token. agno ORs a token's scopes with the role,
which is why a non-admin token carries none. agno's admin detection reads the
token scope, so an admin's does.

The signing keys come from the vault keyring, so there is no new secret: each
keyring line gives one key through HKDF (:meth:`vault.keyring.Keyring.derive`).
The active line's key signs; every line's key verifies, so a vault key rotation
keeps unexpired JWTs valid until the old line is removed.

``jti`` is ``<sid>.<12 hex>``: agno records it as the token reference of each
row of its decision trail (:mod:`auth.audit`). Its first 36 characters are the
sign-in key's id, which ``ixora.auth_audit.credential_id`` records at sign-in,
so every token from one sign-in key shares that prefix.
"""

from __future__ import annotations

import base64
import secrets
import time
from functools import cache
from typing import Any
from uuid import UUID

import jwt

from auth.scopes import ADMIN_SCOPE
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


def issue(name: str, role: str, sid: UUID) -> str:
    """An access JWT for principal ``name``, who holds role ``role``."""
    now = int(time.time())
    claims = {
        "sub": name,
        "scopes": [ADMIN_SCOPE] if role == "admin" else [],
        "role": role,
        "sid": str(sid),
        "jti": f"{sid}.{secrets.token_hex(6)}",
        "aud": audience(),
        "iat": now,
        "exp": now + ACCESS_TTL_SECONDS,
    }
    return jwt.encode(claims, signing_keys()[0], algorithm=ALGORITHM)
