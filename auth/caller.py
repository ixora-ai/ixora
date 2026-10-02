"""The caller middleware: who each request acts for, and ixora's route policy.

It runs inside agno's ``AuthMiddleware``, which has already verified the
credential (an access JWT, a service-account ``agno_pat_`` token, or agno's
internal scheduler token) and enforced agno's own route scopes. This
middleware then:

- resolves the ixora :class:`~auth.principals.Principal`, with one indexed
  query: the JWT's sign-in key must still be usable, its user must hold a role
  (``403 no_role``), and that role must be the token's (``401
  session_stale``); a service account's owner must be enabled, hold a role,
  and that role must still grant every scope the account carries; a scheduled
  run's owner must be active;
- puts a person's role scopes on ``request.state.scopes`` (an admin's token
  scope stays as it is): a non-admin's access JWT carries no scopes, while
  agno's schedule, mint and approval gates read them from there;
- applies ixora's route policy (:func:`auth.scopes.route_policy`): the scopes
  of ixora's own routes, checked against those scopes, and default-deny for
  anything no policy covers;
- refuses every write to agno's ``/authz`` role API (``403
  authz_read_only``): ixora's own routes change roles;
- guards ``POST /service-accounts``: only people mint, a name stays with its
  first owner, and a member's account expires within
  :data:`MEMBER_SERVICE_ACCOUNT_DAYS` days; records each mint and revoke that
  agno accepts in the auth audit trail (:mod:`auth.audit`);
- sets ``request.state.principal`` and :data:`auth.context.current_principal`,
  and :data:`auth.context.client_ip` for every request.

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
from auth.context import client_ip, current_principal
from auth.principals import (
    LOCAL_PRINCIPAL,
    SCHEDULER_PRINCIPAL,
    Principal,
    get_principal_service,
)
from auth.roles import missing, no_role, role_scopes
from auth.scopes import ADMIN_SCOPE, Policy, missing_scopes, route_policy
from config import settings

logger = logging.getLogger(__name__)

# Routes that issue or check credentials; IXORA_AUTH=none has none to check.
_AUTH_ONLY = ("/auth/login", "/auth/token", "/auth/logout", "/auth/login-links")

# The longest a member's service account may live; members cannot mint one
# that never expires. agno's own default is 90 days.
MEMBER_SERVICE_ACCOUNT_DAYS = 90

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


def _outlives_member_cap(payload: dict[str, Any]) -> bool:
    """Whether a mint body asks for an account that never expires, or lives
    longer than :data:`MEMBER_SERVICE_ACCOUNT_DAYS` days (read as leniently as
    agno's model reads it; agno refuses what does not parse)."""
    if payload.get("never_expires") not in (None, False):
        return True
    days = payload.get("expires_in_days")
    try:
        return days is not None and float(days) > MEMBER_SERVICE_ACCOUNT_DAYS
    except (TypeError, ValueError):
        return False


def _authz_write(method: str, path: str) -> bool:
    """A write to agno's ``/authz`` role API."""
    return (path == "/authz" or path.startswith("/authz/")) and method not in (
        "GET",
        "HEAD",
        "OPTIONS",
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
        client = scope.get("client")
        reset_ip = client_ip.set(client[0] if client else None)
        try:
            await self._http(scope, receive, send)
        finally:
            client_ip.reset(reset_ip)

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        method, path = scope["method"], get_route_path(scope)
        state: MutableMapping[str, Any] = scope.setdefault("state", {})
        try:
            if _authz_write(method, path):
                raise ApiError(
                    403,
                    "authz_read_only",
                    "agno's /authz API is read-only here. Change roles with "
                    "`ixora roles` and a person's role with `ixora users role`.",
                )
            if self._mode == "none":
                principal = self._none_mode(scope, state, method, path)
            else:
                policy = route_policy(method, path)
                if method == "OPTIONS" or policy.kind == "public":
                    await self.app(scope, receive, send)
                    return
                principal = await self._token_mode(scope, state, policy)
                if method == "POST" and path.rstrip("/") == "/service-accounts":
                    receive, name = await self._mint_guard(principal, receive)
                    send = self._audited(
                        send,
                        "service_account.mint",
                        target=None if name is None else f"sa:{name}",
                    )
                if method == "DELETE" and path.startswith("/service-accounts/"):
                    send = self._audited(
                        send,
                        "service_account.revoke",
                        credential_id=path.removeprefix("/service-accounts/"),
                    )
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
            principal, scopes = await run_in_threadpool(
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
    ) -> tuple[Principal, list[str]]:
        """The caller, and the scopes ixora's route policy checks: the token's,
        or for a person who is not an admin their role's, which also go on
        ``state["scopes"]`` for agno's gates downstream."""
        if state.get("user_id") == INTERNAL_SCHEDULER_USER_ID:
            return self._scheduled(headers.get(SCHEDULE_OWNER_HEADER)), scopes
        account = state.get("service_account_name")
        if account is not None:
            return (
                self._service_account(account, scopes, ADMIN_SCOPE in scopes),
                scopes,
            )
        claims = state.get("claims") or {}
        name, sid = str(claims.get("sub", "")), str(claims.get("sid", ""))
        found = self._principals.session(name, sid) if name and sid else None
        if found is None:
            raise _unauthorized(
                "session_revoked",
                "Your sign-in was revoked or has expired. Sign in again.",
            )
        principal_id, role = found
        if role is None:
            raise no_role(name)
        if claims.get("role") != role:
            raise _unauthorized(
                "session_stale",
                "Your role changed since this access token was issued. Exchange "
                "your sign-in key for a new one.",
            )
        if ADMIN_SCOPE not in scopes:
            scopes = role_scopes(role)
            state["scopes"] = scopes
        principal = Principal(
            principal_id, name, role, ADMIN_SCOPE in scopes, credential_id=sid
        )
        return principal, scopes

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
        role and never beyond it (the scopes are its stored ones)."""
        row = self._principals.service_account_owner(name)
        if row is None or row.expired():
            raise _unauthorized(
                "invalid_token", "Invalid or expired service account token"
            )
        if (
            row.owner_id is None
            or row.owner_name is None
            or row.disabled_at is not None
        ):
            raise _unauthorized(
                "service_account_owner_disabled",
                f"The owner of service account {name!r} is disabled",
            )
        if row.role is None:
            raise ApiError(
                403,
                "no_role",
                f"The owner of service account {name!r}, {row.owner_name}, holds no "
                f"role. An admin sets one: `ixora users role {row.owner_name} <role>`.",
            )
        if missing(role_scopes(row.role), scopes):
            raise _unauthorized(
                "service_account_exceeds_role",
                f"Service account {name!r} holds scopes its owner's role or its own "
                f"role no longer grants. Set its role again: `ixora sa role {name} "
                "<role>`.",
            )
        return Principal(
            row.owner_id,
            row.owner_name,
            row.role,
            is_admin,
            via=f"{SERVICE_ACCOUNT_PRINCIPAL_PREFIX}{name}",
            credential_id=row.id,
        )

    def _audited(
        self,
        send: Send,
        action: str,
        *,
        target: str | None = None,
        credential_id: str | None = None,
    ) -> Send:
        """``send``, recording ``action`` once agno has answered 2xx. The
        request has already happened: a failure to record is logged."""
        status = 0

        async def audited_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if (
                message["type"] == "http.response.body"
                and not message.get("more_body")
                and 200 <= status < 300
            ):
                try:
                    await run_in_threadpool(
                        self._principals.record_event,
                        action,
                        target=target,
                        credential_id=credential_id,
                    )
                except SQLAlchemyError:
                    logger.exception("Recording %s failed", action)

        return audited_send

    async def _mint_guard(
        self, principal: Principal, receive: Receive
    ) -> tuple[Receive, str | None]:
        """``POST /service-accounts``: only people mint, never a name that
        another user's account (revoked ones included) has held, and a member
        only an account that expires within :data:`MEMBER_SERVICE_ACCOUNT_DAYS`
        days. Returns the ``receive`` that replays the body to agno, and the
        account's name."""
        if principal.via is not None:
            raise ApiError(403, "people_only", "Only people mint service accounts")
        body, replay = await buffered(receive)
        payload = json_object(body) or {}
        if not principal.is_admin and _outlives_member_cap(payload):
            raise ApiError(
                403,
                "service_account_lifetime",
                "A member's service account expires within "
                f"{MEMBER_SERVICE_ACCOUNT_DAYS} days: set expires_in_days to "
                f"{MEMBER_SERVICE_ACCOUNT_DAYS} or less, without never_expires",
            )
        name = payload.get("name")
        if not isinstance(name, str):
            return replay, None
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
        return replay, name
