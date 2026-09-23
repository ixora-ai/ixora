"""Request authentication.

``IXORA_AUTH=token`` (default): every request except liveness probes and the API
docs, WebSocket handshakes included, needs ``Authorization: Bearer ixp_…``. The
token's principal is the caller.

``IXORA_AUTH=none`` (local development only): every request runs as the
built-in ``local`` admin, and ``user_id`` is left to the client.

agno's scheduler fires a schedule by calling this server's own run endpoint over
loopback with the internal service token agno stamps on the app at startup. That
call runs as the synthetic ``__scheduler__`` principal and is attributed to the
schedule's owner (``X-Schedule-Owner``), who must still be an active principal.
Under ``none`` it runs as ``__scheduler__`` too, with ``user_id`` left to agno:
a scheduled run is never a person's run (it uses bindings only).

For agno, the middleware sets ``request.state.authenticated``, ``user_id`` (the
principal's name, which owns sessions and memories), ``scopes``, and
``admin_scope``. For ixora it sets ``request.state.principal`` and
:data:`auth.context.current_principal`.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import unquote
from uuid import UUID

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, SCHEDULE_OWNER_HEADER
from agno.os.auth import INTERNAL_SERVICE_SCOPES
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.status import WS_1008_POLICY_VIOLATION
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocketClose

from app.errors import ApiError
from auth.context import current_principal
from auth.principals import LOCAL_PRINCIPAL, Principal, get_principal_service
from auth.rate_limit import RateLimiter
from config import settings

logger = logging.getLogger(__name__)

# agno treats a caller holding this scope as an admin (it reads the scope's name
# from request.state.admin_scope).
ADMIN_SCOPE = "admin"
MEMBER_SCOPES = ["agents:run", "teams:run", "workflows:run"]

# The scheduler loopback's caller; no database row.
SCHEDULER_PRINCIPAL = Principal(
    id=UUID(int=0), name=INTERNAL_SCHEDULER_USER_ID, role="member"
)

LIVENESS_PATHS = ("/health", "/healthz")
EXEMPT_PATHS = frozenset(
    {*LIVENESS_PATHS, "/openapi.json", "/docs", "/redoc", "/favicon.ico"}
)
EXEMPT_PREFIXES = ("/docs/", "/redoc/")


@dataclass(frozen=True)
class _Caller:
    principal: Principal
    scopes: list[str]
    user_id: str | None


@dataclass(frozen=True)
class _Refusal:
    status: int
    error_id: str
    detail: str
    headers: dict[str, str] = field(default_factory=dict)


def _exempt(scope: Scope, exempt_paths: frozenset[str]) -> bool:
    path = scope["path"].rstrip("/")
    return (
        scope.get("method") == "OPTIONS"
        or path in exempt_paths
        or path.startswith(EXEMPT_PREFIXES)
    )


def _unauthorized(error_id: str, detail: str) -> _Refusal:
    return _Refusal(401, error_id, detail, {"WWW-Authenticate": "Bearer"})


def _bearer(headers: Headers) -> str | None:
    """The bearer token of the request, if it carries one."""
    scheme, _, token = headers.get("authorization", "").partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


def _internal(scope: Scope, token: str | None) -> bool:
    """Whether ``token`` is the internal service token agno's scheduler sends."""
    app = scope.get("app")
    internal = getattr(getattr(app, "state", None), "internal_service_token", None)
    return (
        token is not None
        and bool(internal)
        and hmac.compare_digest(token.encode(), str(internal).encode())
    )


class IxoraAuthMiddleware:
    """Authenticate each HTTP request and WebSocket handshake (see module docs).

    ``mount_paths`` are the prefixes ``app.multi_main`` mounts AgentOS
    instances under: each instance's own liveness path (``/full/health``) is
    exempt too. Nothing else that ends in ``/health`` is.
    """

    def __init__(self, app: ASGIApp, *, mount_paths: Iterable[str] = ()) -> None:
        self.app = app
        self._exempt_paths = EXEMPT_PATHS | {
            f"{mount.rstrip('/')}{path}"
            for mount in mount_paths
            for path in LIVENESS_PATHS
        }
        self._mode = settings.auth.mode
        self._principals = get_principal_service()
        self._rate_limiter = RateLimiter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if self._mode == "none":
            caller: _Caller | _Refusal = (
                _Caller(SCHEDULER_PRINCIPAL, list(INTERNAL_SERVICE_SCOPES), None)
                if _internal(scope, _bearer(Headers(scope=scope)))
                else _Caller(LOCAL_PRINCIPAL, [ADMIN_SCOPE], None)
            )
        elif _exempt(scope, self._exempt_paths):
            await self.app(scope, receive, send)
            return
        else:
            caller = await self._authenticate(scope)

        if isinstance(caller, _Refusal):
            await self._refuse(scope, receive, send, caller)
            return
        state = scope.setdefault("state", {})
        state["authenticated"] = True
        state["principal"] = caller.principal
        state["scopes"] = caller.scopes
        state["admin_scope"] = ADMIN_SCOPE
        if caller.user_id is not None:
            state["user_id"] = caller.user_id
        reset = current_principal.set(caller.principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(reset)

    async def _authenticate(self, scope: Scope) -> _Caller | _Refusal:
        headers = Headers(scope=scope)
        token = _bearer(headers)
        if token is None:
            return _unauthorized(
                "authentication_required",
                "Authorization: Bearer <access token> required",
            )

        client = scope.get("client")
        ip = client[0] if client else "unknown"
        where = f"path={scope['path']} ip={ip}"
        if refusal := self._rate_limited(f"ip:{ip}", where):
            return refusal

        if _internal(scope, token):
            return await self._scheduler(headers, where)

        principal = await run_in_threadpool(self._principals.authenticate, token)
        if principal is None:
            logger.warning("auth_failure reason=invalid_token %s", where)
            return _unauthorized(
                "invalid_token", "Invalid, expired, or revoked access token"
            )
        if refusal := self._rate_limited(f"token:{principal.token_id}", where):
            return refusal
        scopes = [ADMIN_SCOPE] if principal.is_admin else list(MEMBER_SCOPES)
        return _Caller(principal, scopes, principal.name)

    async def _scheduler(self, headers: Headers, where: str) -> _Caller | _Refusal:
        """The scheduler loopback: attributed to the schedule's owner, if any."""
        raw = headers.get(SCHEDULE_OWNER_HEADER)
        if raw is None:  # an unowned schedule; agno keeps its run unattributed
            owner = INTERNAL_SCHEDULER_USER_ID
        else:
            owner = unquote(raw)
            if await run_in_threadpool(self._principals.get, owner) is None:
                logger.warning("auth_failure reason=schedule_owner %s", where)
                return _unauthorized(
                    "invalid_token",
                    f"Schedule owner {owner!r} is not an active principal",
                )
        return _Caller(SCHEDULER_PRINCIPAL, list(INTERNAL_SERVICE_SCOPES), owner)

    def _rate_limited(self, bucket: str, where: str) -> _Refusal | None:
        allowed, headers = self._rate_limiter.check(bucket)
        if allowed:
            return None
        logger.warning("Rate limit exceeded: %s", where)
        return _Refusal(429, "rate_limited", "Rate limit exceeded", headers)

    @staticmethod
    async def _refuse(
        scope: Scope, receive: Receive, send: Send, refusal: _Refusal
    ) -> None:
        if scope["type"] == "websocket":
            # Closing before accept makes the server answer the handshake 403.
            await WebSocketClose(WS_1008_POLICY_VIOLATION, refusal.detail)(
                scope, receive, send
            )
            return
        response = ApiError(
            refusal.status, refusal.error_id, refusal.detail, headers=refusal.headers
        ).response()
        await response(scope, receive, send)
