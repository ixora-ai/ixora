"""The caller middleware: who each request acts for, and ixora's route policy.

It runs inside agno's ``AuthMiddleware``, which has already verified the
credential (an access JWT, a service-account ``agno_pat_`` token, or agno's
internal scheduler token) and enforced agno's own route scopes. This
middleware then:

- resolves the ixora :class:`~auth.principals.Principal`, with one indexed
  query: the JWT's sign-in key must still be usable and the role unchanged; a
  service account's owner must be enabled and still hold every scope the
  account carries; a scheduled run's owner must be active;
- applies ixora's route policy (:func:`auth.scopes.route_policy`): the scopes
  of ixora's own routes, and default-deny for anything no policy covers;
- guards ``POST /service-accounts``: only people mint, and a name stays with
  its first owner;
- stamps a non-admin's ``POST /learnings`` with the caller's ``user_id`` when
  the body names none, so the learning is theirs, never a shared row;
- sets ``request.state.principal`` and :data:`auth.context.current_principal`.

It never trusts ``request.state.authenticated`` alone, and any database error
refuses the request (``503 auth_unavailable``) rather than letting it through.

``IXORA_AUTH=none`` (local development): agno's middleware is not installed;
every request runs as the built-in ``local`` admin (the scheduler loopback as
``__scheduler__``), and the routes that issue or check credentials answer
``409 auth_disabled``. It serves only this machine: every request, WebSocket
upgrades included, needs a loopback ``Host`` (``localhost``, ``127.0.0.1``,
``[::1]``, any port), which defeats DNS rebinding, and, when it carries an
``Origin``, a loopback origin, which stops a web page on another origin from
posting to it (a form post is sent without a CORS preflight); else ``403
loopback_only``. The peer address is not checked: in a container, requests
from the host arrive from the bridge gateway, not from loopback. The published
port (``127.0.0.1`` in compose) keeps other machines out.

In token mode WebSocket upgrades are refused (close code 1008): agno checks a
WebSocket's credential once, at the start, and no ixora client uses one.
"""

from __future__ import annotations

import hmac
import json
import logging
import re
from collections.abc import MutableMapping
from dataclasses import replace
from typing import Any
from urllib.parse import unquote

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, SCHEDULE_OWNER_HEADER
from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from agno.os.auth import INTERNAL_SERVICE_SCOPES, build_insufficient_permissions_detail
from sqlalchemy.exc import SQLAlchemyError
from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.asgi import buffered, json_object
from app.cors import LOOPBACK_ORIGIN
from app.errors import ApiError
from auth.context import current_principal
from auth.principals import (
    LOCAL_PRINCIPAL,
    SCHEDULER_PRINCIPAL,
    Principal,
    get_principal_service,
)
from auth.scopes import (
    ADMIN_SCOPE,
    ROLE_SCOPES,
    Policy,
    holds,
    missing_scopes,
    route_policy,
)
from config import settings

logger = logging.getLogger(__name__)

# Routes that issue or check credentials; IXORA_AUTH=none has none to check.
_AUTH_ONLY = ("/auth/login", "/auth/token", "/auth/logout", "/auth/login-links")

# IXORA_AUTH=none: the Host names and the Origins it answers.
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")
_LOOPBACK_ORIGIN = re.compile(LOOPBACK_ORIGIN)


def _unauthorized(error_id: str, detail: str) -> ApiError:
    return ApiError(401, error_id, detail, headers={"WWW-Authenticate": "Bearer"})


def _unavailable() -> ApiError:
    return ApiError(
        503, "auth_unavailable", "Authentication is temporarily unavailable"
    )


def _internal(scope: Scope) -> bool:
    """Whether the request carries agno's internal (scheduler) token."""
    app = scope.get("app")
    internal = getattr(getattr(app, "state", None), "internal_service_token", None)
    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    token = token.strip()
    return (
        scheme.lower() == "bearer"
        and bool(token)
        and bool(internal)
        and hmac.compare_digest(token.encode(), str(internal).encode())
    )


def _host_name(host: str) -> str:
    """The name of a ``Host`` header value, without its port."""
    if host.startswith("["):
        return host[: host.find("]") + 1]
    return host.rsplit(":", 1)[0]


def _loopback_only(scope: Scope) -> ApiError | None:
    """IXORA_AUTH=none: the refusal of a request not made on this machine, by
    its ``Host`` and ``Origin`` (see module docs)."""
    headers = Headers(scope=scope)
    origin = headers.get("origin")
    if _host_name(headers.get("host", "").lower()) in _LOOPBACK_HOSTS and (
        origin is None or _LOOPBACK_ORIGIN.fullmatch(origin.lower())
    ):
        return None
    return ApiError(
        403,
        "loopback_only",
        "IXORA_AUTH=none serves only this machine: the Host must be localhost, "
        "127.0.0.1 or [::1], and the Origin a page on one of them",
    )


def _disabled_in_none_mode(method: str, path: str) -> bool:
    return (
        (method in ("POST", "DELETE") and path.startswith("/service-accounts"))
        or path in _AUTH_ONLY
        or path == "/auth/users"
        or path.startswith("/auth/users/")
    )


class CallerMiddleware:
    """Resolve the caller and apply ixora's route policy (see module docs)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._mode = settings.auth.mode
        self._principals = get_principal_service()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await self._websocket(scope, receive, send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method, path = scope["method"], get_route_path(scope)
        state: MutableMapping[str, Any] = scope.setdefault("state", {})
        try:
            if self._mode == "none":
                principal = self._none_mode(scope, state, method, path)
            else:
                policy = route_policy(method, path)
                if method == "OPTIONS" or policy.kind == "public":
                    await self.app(scope, receive, send)
                    return
                principal = await self._token_mode(scope, state, policy)
                if method == "POST" and path.rstrip("/") == "/service-accounts":
                    receive = await self._mint_guard(principal, receive)
                if (
                    method == "POST"
                    and path.rstrip("/") == "/learnings"
                    and not principal.is_admin
                ):
                    receive = await self._own_learning(scope, state, receive)
        except ApiError as refusal:
            logger.warning(
                "auth_refused error_id=%s method=%s path=%s",
                refusal.error_id,
                method,
                path,
            )
            await refusal.response()(scope, receive, send)
            return

        state["principal"] = principal
        reset = current_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(reset)

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse a WebSocket upgrade in token mode, or in none mode one not
        made on this machine; pass any other on (agno authenticates nothing
        there in none mode)."""
        if self._mode == "none" and _loopback_only(scope) is None:
            await self.app(scope, receive, send)
            return
        logger.warning("auth_refused websocket path=%s", get_route_path(scope))
        await receive()  # websocket.connect
        await send({"type": "websocket.close", "code": 1008})

    @staticmethod
    def _none_mode(
        scope: Scope, state: MutableMapping[str, Any], method: str, path: str
    ) -> Principal:
        if (refusal := _loopback_only(scope)) is not None:
            raise refusal
        if _disabled_in_none_mode(method, path):
            raise ApiError(
                409,
                "auth_disabled",
                "IXORA_AUTH=none: this instance has no sign-in; every request "
                "runs as the local admin",
            )
        scheduled = _internal(scope)
        state["authenticated"] = True
        state["scopes"] = list(INTERNAL_SERVICE_SCOPES) if scheduled else [ADMIN_SCOPE]
        state["admin_scope"] = ADMIN_SCOPE
        return SCHEDULER_PRINCIPAL if scheduled else LOCAL_PRINCIPAL

    async def _token_mode(
        self, scope: Scope, state: MutableMapping[str, Any], policy: Policy
    ) -> Principal:
        if not state.get("authenticated"):
            raise _unauthorized("authentication_required", "Authentication required")
        scopes: list[str] = list(state.get("scopes") or [])
        try:
            principal = await run_in_threadpool(
                self._resolve, state, scopes, Headers(scope=scope)
            )
        except SQLAlchemyError:
            logger.exception("Resolving the caller failed")
            raise _unavailable() from None

        method, path = scope["method"], get_route_path(scope)
        if policy.kind == "ixora" and missing_scopes(scopes, policy.scopes, path):
            raise ApiError(
                403,
                "insufficient_scope",
                build_insufficient_permissions_detail(list(policy.scopes)),
            )
        if policy.kind == "unmapped" and not principal.is_admin:
            raise ApiError(
                403,
                "route_unmapped",
                f"{method} {path} has no access policy; only admins may call it",
            )
        return principal

    def _resolve(
        self, state: MutableMapping[str, Any], scopes: list[str], headers: Headers
    ) -> Principal:
        is_admin = ADMIN_SCOPE in scopes
        if state.get("user_id") == INTERNAL_SCHEDULER_USER_ID:
            return self._scheduled(headers.get(SCHEDULE_OWNER_HEADER))
        account = state.get("service_account_name")
        if account is not None:
            return self._service_account(account, scopes, is_admin)
        claims = state.get("claims") or {}
        name, sid = str(claims.get("sub", "")), str(claims.get("sid", ""))
        found = self._principals.session(name, sid) if name and sid else None
        if found is None:
            raise _unauthorized(
                "session_revoked",
                "Your sign-in was revoked or has expired. Sign in again.",
            )
        principal_id, current_role = found
        if claims.get("role") != current_role:
            raise _unauthorized(
                "session_stale",
                "Your role changed since this access token was issued. Exchange "
                "your sign-in key for a new one.",
            )
        return Principal(principal_id, name, current_role, is_admin, credential_id=sid)

    def _scheduled(self, raw_owner: str | None) -> Principal:
        """agno's scheduler firing a schedule: the owner (``X-Schedule-Owner``)
        must still be active; an unowned schedule runs as ``__scheduler__``."""
        if raw_owner is None:
            return SCHEDULER_PRINCIPAL
        owner = unquote(raw_owner)
        via = INTERNAL_SCHEDULER_USER_ID
        person: Principal | None = None
        if owner.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
            row = self._principals.service_account_owner(
                owner.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
            )
            if (
                row is not None
                and not row.expired()
                and row.owner_id is not None
                and row.owner_name is not None
                and row.role is not None
                and row.disabled_at is None
            ):
                person = Principal(row.owner_id, row.owner_name, row.role, False)
        else:
            person = self._principals.get(owner)
        if person is None:
            raise _unauthorized(
                "schedule_owner_inactive", f"Schedule owner {owner!r} is not active"
            )
        return replace(person, is_admin=False, via=via)

    def _service_account(
        self, name: str, scopes: list[str], is_admin: bool
    ) -> Principal:
        """A service-account token: it acts for its owner, within the owner's
        role and never beyond it."""
        row = self._principals.service_account_owner(name)
        if row is None or row.expired():
            raise _unauthorized(
                "invalid_token", "Invalid or expired service account token"
            )
        if (
            row.owner_id is None
            or row.owner_name is None
            or row.role is None
            or row.disabled_at is not None
        ):
            raise _unauthorized(
                "service_account_owner_disabled",
                f"The owner of service account {name!r} is disabled",
            )
        if not all(holds(ROLE_SCOPES[row.role], s) for s in scopes):
            raise _unauthorized(
                "service_account_exceeds_owner",
                f"Service account {name!r} holds scopes its owner's role no longer "
                "grants. Mint a new one.",
            )
        return Principal(
            row.owner_id,
            row.owner_name,
            row.role,
            is_admin,
            via=f"{SERVICE_ACCOUNT_PRINCIPAL_PREFIX}{name}",
            credential_id=row.id,
        )

    @staticmethod
    async def _own_learning(
        scope: Scope, state: MutableMapping[str, Any], receive: Receive
    ) -> Receive:
        """``POST /learnings`` by a non-admin: a body with no ``user_id`` gets
        the caller's (agno's ``user_id``: the name, or ``sa:<name>``). agno
        creates a learning without one as shared, which every agent reads and
        only admins change; agno itself refuses another user's id. Returns the
        ``receive`` that hands agno the stamped body."""
        body, replay = await buffered(receive)
        payload = json_object(body)
        if payload is None or payload.get("user_id") is not None:
            return replay
        payload["user_id"] = state["user_id"]
        stamped = json.dumps(payload).encode()
        scope["headers"] = [
            (key, value) for key, value in scope["headers"] if key != b"content-length"
        ] + [(b"content-length", str(len(stamped)).encode())]
        sent = False

        async def stamped_receive() -> Message:
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": stamped, "more_body": False}

        return stamped_receive

    async def _mint_guard(self, principal: Principal, receive: Receive) -> Receive:
        """``POST /service-accounts``: only people mint, and never a name that
        another user's account (revoked ones included) has held. Returns the
        ``receive`` that replays the body to agno."""
        if principal.via is not None:
            raise ApiError(403, "people_only", "Only people mint service accounts")
        body, replay = await buffered(receive)
        name = (json_object(body) or {}).get("name")
        if isinstance(name, str):
            try:
                taken = await run_in_threadpool(
                    self._principals.service_account_name_taken, name, principal.name
                )
            except SQLAlchemyError:
                logger.exception("The service-account name check failed")
                raise _unavailable() from None
            if taken:
                raise ApiError(
                    409,
                    "service_account_name_taken",
                    f"The name {name!r} belongs to another user's service account. "
                    "Choose another name.",
                )
        return replay
