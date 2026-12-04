"""Sign-in from agno's control plane (os.agno.com) as an Ixora user.

os.agno.com signs each person in (GitHub, Google) and mints them an RS256 JWT
for one AgentOS: ``sub`` is their email, ``aud`` the AgentOS id, ``iss``
``agent-os-api``. agno's ``AuthMiddleware`` here verifies only the HS256
access JWTs ixora issues (:mod:`auth.issuer`), so :class:`ControlPlaneExchange`,
just outside it, swaps the token:

- An admin connects the instance once (``PUT /auth/control-plane``, ``ixora
  control-plane connect``): the AgentOS id, its public key and the join mode,
  stored in ``ixora.control_plane``. Each os.agno.com request reads the row, so
  connecting and disconnecting apply without a restart.
- A bearer whose JWT header says ``RS256`` is verified against that key: RS256
  only, ``aud`` the AgentOS id, ``iss`` :data:`ISSUER`, and ``exp``, ``sub``,
  ``aud`` and ``iss`` required. With no connection, or a token that fails,
  ``401 invalid_token``.
- ``sub`` is an email. The user whose ``email`` it is signs in: the middleware
  puts an ixora access JWT for them, on their ``control_plane`` sign-in key, in
  place of the bearer, and every layer inside (agno's gates, the caller
  middleware, sessions, runs, approvals) sees that user with their Ixora role.
  os.agno.com's own roles and scopes count for nothing.
- No user has the email: ``403 not_invited``, or in ``auto`` join mode a new
  user holding the default role. An admin signs in only when allowed
  (:meth:`PrincipalService.control_plane_sign_in`).

The email is the whole link, so an os.agno.com account is only as safe as
os.agno.com keeps its email (``docs/auth/security-model.md``).

Every other request passes untouched: ixora's HS256 JWTs, service-account
tokens, and anything else agno then judges. WebSocket upgrades stay refused in
token mode (``auth/caller.py``).
"""

from __future__ import annotations

import base64
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import jwt
from agno.os.middleware.jwt import AuthMiddleware
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_public_key,
)
from fastapi import FastAPI
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.errors import ApiError
from auth import issuer
from auth.audit import record
from auth.principals import (
    revoke_control_plane_keys,
    get_principal_service,
)
from config import settings
from db.engine import get_engine
from db.tables import control_plane, principals

logger = logging.getLogger(__name__)

ALGORITHM = "RS256"
# os.agno.com's ``iss`` on the tokens it mints for an AgentOS.
ISSUER = "agent-os-api"

JoinMode = Literal["invite", "auto"]


@dataclass(frozen=True)
class Connection:
    os_id: str
    public_key: str
    join_mode: JoinMode
    connected_by: str | None
    connected_at: datetime

    @property
    def fingerprint(self) -> str:
        """``SHA256:<base64>`` of the key's DER, as ``ssh-keygen`` shows."""
        return fingerprint(self.public_key)


def fingerprint(pem: str) -> str:
    der = load_pem_public_key(pem.encode()).public_bytes(
        Encoding.DER, PublicFormat.SubjectPublicKeyInfo
    )
    digest = base64.b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")
    return f"SHA256:{digest}"


def normalize_public_key(pem: str) -> str:
    """The PEM, re-encoded; ``ValueError`` unless it is an RSA public key.
    Accepts the one-line form os.agno.com shows."""
    text = pem.strip().replace("\\n", "\n")
    try:
        key = load_pem_public_key(text.encode())
    except ValueError:
        key = None
    if not isinstance(key, RSAPublicKey):
        raise ValueError(
            "The public key must be an RSA public key in PEM form "
            "(-----BEGIN PUBLIC KEY-----…), as os.agno.com shows it."
        )
    return key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


class ControlPlaneStore:
    """The one ``ixora.control_plane`` row."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self) -> Connection | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                select(
                    control_plane.c.os_id,
                    control_plane.c.public_key,
                    control_plane.c.join_mode,
                    principals.c.name.label("connected_by"),
                    control_plane.c.connected_at,
                ).outerjoin(principals, principals.c.id == control_plane.c.connected_by)
            ).one_or_none()
        return None if row is None else Connection(*row)

    def connect(
        self,
        os_id: str,
        public_key: str,
        join_mode: JoinMode,
        *,
        actor_id: UUID | None,
    ) -> Connection:
        """Store the connection, replacing any. A changed key or AgentOS id
        revokes every ``control_plane`` sign-in key: tokens of the old key or
        OS stop at their next request."""
        if settings.auth.mode != "token":
            raise ApiError(
                409, "auth_disabled", "os.agno.com sign-in needs IXORA_AUTH=token."
            )
        os_id = os_id.strip()
        if not os_id:
            raise ApiError(422, "invalid_request", "os_id is empty.")
        try:
            pem = normalize_public_key(public_key)
        except ValueError as exc:
            raise ApiError(422, "invalid_public_key", str(exc)) from None
        with self._engine.begin() as tx:
            before = tx.execute(
                select(
                    control_plane.c.os_id, control_plane.c.public_key
                ).with_for_update()
            ).one_or_none()
            values = {
                "os_id": os_id,
                "public_key": pem,
                "join_mode": join_mode,
                "connected_by": actor_id,
                "connected_at": func.now(),
            }
            tx.execute(
                insert(control_plane)
                .values(id=True, **values)
                .on_conflict_do_update(index_elements=[control_plane.c.id], set_=values)
            )
            revoked = 0
            if before is not None and (before.os_id, before.public_key) != (os_id, pem):
                revoked = revoke_control_plane_keys(tx, None)
            record(
                tx,
                "control_plane.connect",
                detail={
                    "os_id": os_id,
                    "fingerprint": fingerprint(pem),
                    "join_mode": join_mode,
                    "revoked_sign_in_keys": revoked,
                },
            )
        logger.info("Connected to os.agno.com AgentOS %s (%s)", os_id, join_mode)
        connection = self.get()
        assert connection is not None
        return connection

    def disconnect(self) -> int:
        """Remove the connection and revoke every ``control_plane`` sign-in
        key; returns how many. Emails stay, so a reconnect needs no edits."""
        with self._engine.begin() as tx:
            gone = tx.execute(delete(control_plane).returning(control_plane.c.os_id))
            os_id = gone.scalar_one_or_none()
            if os_id is None:
                raise ApiError(
                    404,
                    "not_connected",
                    "This instance is not connected to os.agno.com.",
                )
            revoked = revoke_control_plane_keys(tx, None)
            record(
                tx,
                "control_plane.disconnect",
                detail={"os_id": os_id, "revoked_sign_in_keys": revoked},
            )
        logger.info("Disconnected from os.agno.com AgentOS %s", os_id)
        return revoked


def get_control_plane_store() -> ControlPlaneStore:
    return ControlPlaneStore(get_engine())


def verify(token: str, connection: Connection) -> dict[str, Any]:
    """The claims of an os.agno.com token, or ``jwt.InvalidTokenError``."""
    return jwt.decode(
        token,
        connection.public_key,
        algorithms=[ALGORITHM],
        audience=connection.os_id,
        issuer=ISSUER,
        options={"require": ["exp", "sub", "aud", "iss"]},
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


class ControlPlaneExchange:
    """Swap an os.agno.com token for an ixora access JWT (see module docs)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._principals = get_principal_service()
        self._store = get_control_plane_store()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (token := _rs256_bearer(scope)) is None:
            await self.app(scope, receive, send)
            return
        try:
            access = await run_in_threadpool(self._exchange, token)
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

    def _exchange(self, token: str) -> str:
        try:
            connection = self._store.get()
            if connection is None:
                raise ApiError(
                    401,
                    "invalid_token",
                    "This instance is not connected to os.agno.com. An Ixora admin "
                    "connects it: `ixora control-plane connect`.",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            try:
                claims = verify(token, connection)
            except jwt.InvalidTokenError as exc:
                hint = (
                    " If os.agno.com made a new key for this OS, re-run "
                    "`ixora control-plane connect`."
                    if isinstance(exc, jwt.InvalidSignatureError)
                    else ""
                )
                raise ApiError(
                    401,
                    "invalid_token",
                    f"Invalid os.agno.com token: {exc}.{hint}",
                    headers={"WWW-Authenticate": "Bearer"},
                ) from None
            try:
                holder = self._principals.control_plane_sign_in(
                    str(claims["sub"]), join=connection.join_mode == "auto"
                )
            except ValueError:
                raise ApiError(
                    401,
                    "invalid_token",
                    "The os.agno.com token's sub is not an email.",
                    headers={"WWW-Authenticate": "Bearer"},
                ) from None
        except SQLAlchemyError:
            logger.exception("os.agno.com sign-in failed")
            raise ApiError(
                503, "auth_unavailable", "Authentication is temporarily unavailable"
            ) from None
        return issuer.issue(holder.name, holder.role, holder.key_id)


def install_control_plane(app: FastAPI) -> None:
    """Put :class:`ControlPlaneExchange` just outside agno's auth middleware,
    in token mode. Stops the boot when there is not exactly one agno auth
    middleware."""
    if settings.auth.mode != "token":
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
