"""Sign-in from agno's control plane (os.agno.com) as an Ixora user.

The control plane mints each person an RS256 JWT for an AgentOS. agno's
``AuthMiddleware`` here verifies only the HS256 access JWTs ixora issues
(:mod:`auth.issuer`), so a control-plane token would be refused before ixora
saw it. :class:`ControlPlaneExchange` sits just outside agno's middleware and
swaps the token:

- A bearer whose JWT header says ``RS256`` is verified against
  ``IXORA_CONTROL_PLANE_PUBLIC_KEY``: RS256 only, ``aud`` must be
  ``IXORA_CONTROL_PLANE_AUDIENCE``, and ``exp``, ``sub`` and ``aud`` are
  required. A token that fails is ``401 invalid_token``.
- Its ``sub`` names a control-plane account. A linked account
  (``ixora users link``) signs in as its Ixora user: the middleware puts an
  ixora access JWT for that user, on their ``control_plane`` sign-in key, in
  place of the bearer, and every layer inside (agno's gates, the caller
  middleware, sessions, runs, approvals) sees that user and their Ixora role.
  The control plane's own roles and scopes count for nothing.
- An account with no link is ``403 not_linked``, recorded as a pending access
  request that an admin approves (``ixora users requests``).

Every other request passes untouched: ixora's HS256 JWTs, service-account
tokens, and anything else agno then judges. With neither setting, the
middleware is not installed and an RS256 token is refused by agno as before.
"""

from __future__ import annotations

import logging
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

from agno.os.middleware.jwt import AuthMiddleware
from app.errors import ApiError
from auth import issuer
from auth.principals import AccessRequest, get_principal_service
from config import settings

logger = logging.getLogger(__name__)

ALGORITHM = "RS256"


def check_settings() -> None:
    """Stop the boot on a half-set or unusable control-plane configuration:
    both settings or neither, token mode, and an RSA public key."""
    auth = settings.auth
    if not auth.control_plane:
        return
    if not (auth.control_plane_public_key and auth.control_plane_audience):
        raise RuntimeError(
            "Control-plane sign-in needs both IXORA_CONTROL_PLANE_PUBLIC_KEY and "
            "IXORA_CONTROL_PLANE_AUDIENCE, or neither."
        )
    if auth.mode != "token":
        raise RuntimeError("Control-plane sign-in needs IXORA_AUTH=token.")
    try:
        key = load_pem_public_key(auth.control_plane_public_key.encode())
    except ValueError as exc:
        raise RuntimeError(
            "IXORA_CONTROL_PLANE_PUBLIC_KEY is not a PEM public key."
        ) from exc
    if not isinstance(key, RSAPublicKey):
        raise RuntimeError("IXORA_CONTROL_PLANE_PUBLIC_KEY must be an RSA public key.")


def verify(token: str) -> dict[str, Any]:
    """The claims of a control-plane token, or ``jwt.InvalidTokenError``."""
    key = settings.auth.control_plane_public_key
    if key is None:  # installed only when set (install_control_plane)
        raise jwt.InvalidTokenError("control-plane sign-in is off")
    return jwt.decode(
        token,
        key,
        algorithms=[ALGORITHM],
        audience=settings.auth.control_plane_audience,
        options={"require": ["exp", "sub", "aud"]},
    )


def _rs256_bearer(scope: Scope) -> str | None:
    """The request's bearer token when its JWT header names RS256."""
    value = Headers(scope=scope).get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        return None
    return token if header.get("alg") == ALGORITHM else None


def _display(claims: dict[str, Any]) -> str | None:
    for claim in ("name", "email"):
        value = claims.get(claim)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


class ControlPlaneExchange:
    """Swap a control-plane token for an ixora access JWT (see module docs)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._principals = get_principal_service()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (token := _rs256_bearer(scope)) is None:
            await self.app(scope, receive, send)
            return
        try:
            access = await self._exchange(token)
        except ApiError as refusal:
            logger.warning(
                "auth_refused error_id=%s control_plane path=%r",
                refusal.error_id,
                scope.get("path"),
            )
            await refusal.response()(scope, receive, send)
            return
        # One state dict for every layer, inside and outside this one.
        scope.setdefault("state", {})
        headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"authorization"]
        headers.append((b"authorization", f"Bearer {access}".encode()))
        await self.app({**scope, "headers": headers}, receive, send)

    async def _exchange(self, token: str) -> str:
        try:
            claims = verify(token)
        except jwt.InvalidTokenError as exc:
            raise ApiError(
                401,
                "invalid_token",
                f"Invalid os.agno.com token: {exc}",
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        subject = str(claims["sub"])
        try:
            found = await run_in_threadpool(
                self._principals.control_plane_sign_in, subject, _display(claims)
            )
        except SQLAlchemyError:
            logger.exception("Control-plane sign-in failed")
            raise ApiError(
                503, "auth_unavailable", "Authentication is temporarily unavailable"
            ) from None
        if isinstance(found, AccessRequest):
            raise ApiError(
                403,
                "not_linked",
                f"Your os.agno.com account ({subject}) is not linked to an Ixora "
                f"user on this instance. An Ixora admin approves access request "
                f"{found.id}: `ixora users invite <name> --request {found.id}` "
                f"for a new user, or `ixora users link <name> {found.id}`.",
            )
        return issuer.issue(found.name, found.role, found.key_id)


def install_control_plane(app: FastAPI) -> None:
    """Put :class:`ControlPlaneExchange` just outside agno's auth middleware,
    when control-plane sign-in is on. Stops the boot when there is not exactly
    one agno auth middleware."""
    if not settings.auth.control_plane:
        return
    stack = app.user_middleware
    auth = [
        i
        for i, m in enumerate(stack)
        if isinstance(m.cls, type) and issubclass(m.cls, AuthMiddleware)
    ]
    if len(auth) != 1:
        raise RuntimeError(
            "auth.control_plane: expected one agno auth middleware; found the "
            f"middleware {[getattr(m.cls, '__name__', m.cls) for m in stack]}"
        )
    stack.insert(auth[0], Middleware(ControlPlaneExchange))
    app.middleware_stack = None
