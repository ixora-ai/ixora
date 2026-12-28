"""The caller middleware: who each request acts for, and ixora's route policy.

It runs inside agno's ``AuthMiddleware``, which has already verified the
credential (an access JWT, a service-account ``agno_pat_`` token, the
scheduler token of the scheduler's own service account, or agno's internal
token, which agno's in-process callers send) and enforced agno's own route
scopes. This
middleware then:

- resolves the ixora :class:`~auth.principals.Principal`, with one indexed
  query: the JWT's sign-in key must still be usable, its user must hold a role
  (``403 no_role``), and that role must be the token's (``401
  session_stale``); a service account's owner must be enabled and hold a
  role, and the owner's role and the account's own role must still grant
  every scope the account stores (``401 service_account_exceeds_role``); a
  scheduled run's owner must be active and still hold the route's scopes
  (``403 schedule_owner_denied``), and those scopes, not the request's,
  decide ixora's route policy (agno's scheduler token leaves none on the
  request); a scheduled request with no owner may not run or continue a
  stored agent or team (``403 run_owner_required``);
- puts a person's role scopes on ``request.state.scopes`` (an admin's token
  scope stays as it is): a non-admin's access JWT carries no scopes, while
  agno's schedule and approval gates read them from there;
- puts the scopes the caller acts with on ``request.state.ixora_scopes``
  (:data:`auth.context.CALLER_SCOPES`): the ones above, except that a run
  agno's scheduler fires acts with its owner's scopes, not the scheduler
  token's; the run guard's per-member check of a team run reads them, and
  so does the check when agno starts a run, through
  :data:`auth.context.acting_scopes` (:func:`run_scopes` works them out
  again for a run with no request, such as one in agno's run queue);
- applies ixora's route policy (:func:`auth.scopes.route_policy`): the scopes
  of ixora's own routes, checked against those scopes (a listing of agents
  also admits a caller who may read only some, :data:`auth.scopes.LISTINGS`),
  and default-deny for anything no policy covers;
- asks ``agents:read`` on agno's file browser (``/filesystem``,
  :data:`auth.scopes.FILESYSTEM_PATHS`), where agno's own gate asks no scope
  (:data:`auth.scopes.AGNO_SCOPE_OVERRIDES`);
- refuses every write to agno's ``/authz`` role API (``403
  authz_read_only``): ixora's own routes change roles; agno's mint,
  ``POST /service-accounts`` (``403 service_account_mint_moved``): an account
  holds a role, minted through ``POST /auth/service-accounts``; and agno's
  revoke of the scheduler's own account, ``scheduler-worker``
  (``403 system_service_account``), in either auth mode; and agno's other
  writes to an account, which suspend it or give it named tokens
  (``403 service_account_write_refused``): ixora mints and revokes tokens;
- records each revoke agno accepts (``DELETE /service-accounts/{id}``) in the
  auth audit trail (:mod:`auth.audit`);
- writes one row of agno's decision trail for each authenticated request, when
  the response starts: allowed unless it is a 401 or 403, with the refusal's
  error id as the reason. agno's own gate has the row of a person's or a service
  account's request to an agno route that is not refused
  (:mod:`auth.decisions`);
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
loopback_only``. A request carrying agno's internal token is exempt: agno
sends Company Task runs to itself in-process, with the ASGI transport's
``Host``. The peer address is not checked: in a container, requests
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

from app.cors import LOOPBACK_ORIGIN
from app.errors import ApiError
from auth.context import CALLER_SCOPES, acting_scopes, client_ip, current_principal
from auth.decisions import (
    DECISION_SCOPES,
    RECORDED,
    bearer_token,
    record_decision,
    required_scopes,
)
from auth.principals import (
    LOCAL_PRINCIPAL,
    SCHEDULER_PRINCIPAL,
    Principal,
    get_principal_service,
)
from auth.roles import missing, no_role, role_scopes
from auth.scopes import ADMIN_SCOPE, Policy, missing_scopes, readable, route_policy
from auth.service_accounts import (
    Owner,
    is_scheduler_account,
    scheduler_account_refusal,
)
from config import settings

logger = logging.getLogger(__name__)

# Routes that issue or check credentials; IXORA_AUTH=none has none to check.
_AUTH_ONLY = ("/auth/login", "/auth/token", "/auth/logout", "/auth/login-links")
# ... and the route trees under these prefixes.
_AUTH_ONLY_TREES = ("/auth/users", "/auth/roles", "/auth/service-accounts")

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
    token = bearer_token(scope)
    return (
        token is not None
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


def _authz_write(method: str, path: str) -> bool:
    """A write to agno's ``/authz`` role API."""
    return (path == "/authz" or path.startswith("/authz/")) and method not in (
        "GET",
        "HEAD",
        "OPTIONS",
    )


def _agno_mint(method: str, path: str) -> bool:
    """agno's own mint, ``POST /service-accounts``."""
    return method == "POST" and path.rstrip("/") == "/service-accounts"


def _agno_account_write(method: str, path: str) -> bool:
    """agno's writes below ``/service-accounts/{id}`` other than the revoke:
    suspend and resume, and issue, rotate and revoke a named token."""
    if method in ("GET", "HEAD", "OPTIONS") or not path.startswith(
        "/service-accounts/"
    ):
        return False
    account = path.rstrip("/").removeprefix("/service-accounts/")
    return method != "DELETE" or "/" in account


def _scheduler_account_revoke(method: str, path: str) -> bool:
    """agno's revoke, ``DELETE /service-accounts/{id}``, of the scheduler's
    own account."""
    return method == "DELETE" and is_scheduler_account(
        path.rstrip("/").removeprefix("/service-accounts/")
    )


def _disabled_in_none_mode(method: str, path: str) -> bool:
    return (
        (method == "DELETE" and path.startswith("/service-accounts"))
        or path in _AUTH_ONLY
        or any(path == tree or path.startswith(f"{tree}/") for tree in _AUTH_ONLY_TREES)
    )


def _within_roles(name: str, row: Owner, scopes: list[str]) -> None:
    """``401 service_account_exceeds_role`` unless the owner's role, and the
    account's own role when it holds one, grant every scope of ``scopes`` (the
    account's stored ones). An account minted before roles has only the first
    bound."""
    bounds = [role_scopes(row.role)]
    if row.account_role is not None:
        bounds.append(role_scopes(row.account_role))
    if any(missing(bound, scopes) for bound in bounds):
        raise _unauthorized(
            "service_account_exceeds_role",
            f"Service account {name!r} holds scopes its owner's role or its own "
            f"role no longer grants. Set its role again: `ixora sa role {name} "
            "<role>`.",
        )


# The paths that run or continue an agent, team or workflow, and a Company
# Task's run (a mount prefix may come first). agno's Company tick starts an
# accepted Task's run on that route with its internal token, naming the
# person who accepted the Task as the owner (none when nobody did).
_RUN_PATH = re.compile(r"/(agents|teams|workflows)/([^/]+)/runs(?:/[^/]+/continue)?/?$")
_TASK_RUN_PATH = re.compile(r"/company/tasks/[^/]+/runs/?$")


def _runs_stored(route: str) -> bool:
    """Whether ``route`` (``"METHOD /path"``) runs or continues a stored
    agent, team or workflow (not one a top-level code component with its id
    serves), or runs a Company Task, which always runs an agent or team."""
    method, _, path = route.partition(" ")
    if method != "POST":
        return False
    if _TASK_RUN_PATH.search(path):
        return True
    found = _RUN_PATH.search(path)
    if found is None:
        return False
    from db.session import get_postgres_db
    from runtime.agents import served_components

    kind, component_id = found.groups()
    if served_components(kind, component_id):
        return False
    stored = get_postgres_db().get_component(component_id)
    return stored is not None and stored.get("component_type") == kind[:-1]


def _acting(principals: Any, name: str) -> tuple[Principal, list[str]] | None:
    """The active principal agno's user id ``name`` names (a person, or
    ``sa:<account>`` acting for its owner) and the scopes it acts with: a
    person's role scopes, an account's stored scopes within its roles
    (``401 service_account_exceeds_role`` otherwise). None when it is not
    active."""
    if name.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
        account = name.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
        row = principals.service_account_owner(account)
        if (
            row is None
            or row.expired()
            or row.owner_id is None
            or row.owner_name is None
            or row.role is None
            or row.disabled_at is not None
        ):
            return None
        _within_roles(account, row, row.scopes)
        return Principal(row.owner_id, row.owner_name, row.role, False), row.scopes
    person = principals.get(name)
    return None if person is None else (person, role_scopes(person.role))


def run_scopes() -> list[str] | None:
    """The scopes the caller of the current run acts with, else None.

    In a request, the ones this middleware put on it
    (:data:`auth.context.acting_scopes`). Outside one (agno's durable queue
    worker runs every background run, schedule fire and Company Task, and
    an MCP tool may run on a task of its own), the scopes of the identity
    agno's run authority names, worked out now as this middleware works them
    out for a request: a scheduled run's or Task's saved authority names the
    person or account it acts for. None, so a check on them refuses, for a
    chat interface's run, an authority that names nobody, a principal that
    is no longer active, or a database error. ``IXORA_AUTH=none``: the
    admin scope, as every request there is the local admin's."""
    from agno.run.authorization import current_authorization

    from auth.context import interface_origin

    found = acting_scopes.get()
    if found is not None:
        return list(found)
    if settings.auth.mode == "none":
        return [ADMIN_SCOPE]
    if interface_origin() is not None:
        return None
    authority = current_authorization()
    name = getattr(getattr(authority, "context", None), "principal_id", None)
    if not isinstance(name, str) or not name or name == INTERNAL_SCHEDULER_USER_ID:
        return None
    try:
        acting = _acting(get_principal_service(), name)
    except (ApiError, SQLAlchemyError):
        logger.warning("No scopes for a run of %r", name, exc_info=True)
        return None
    return None if acting is None else list(acting[1])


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
        policy = route_policy(method, path)
        recording = (
            self._mode == "token" and method != "OPTIONS" and policy.kind != "public"
        )
        if recording:
            send = self._decided(scope, send, policy)
        try:
            if _authz_write(method, path):
                raise ApiError(
                    403,
                    "authz_read_only",
                    "agno's /authz API is read-only here. Change roles with "
                    "`ixora roles` and a person's role with `ixora users role`.",
                )
            if _scheduler_account_revoke(method, path):
                raise scheduler_account_refusal()
            if _agno_mint(method, path):
                raise ApiError(
                    403,
                    "service_account_mint_moved",
                    "Mint service accounts with a role: POST /auth/service-accounts "
                    "(`ixora sa create <name> --role <role>`).",
                )
            if _agno_account_write(method, path):
                raise ApiError(
                    403,
                    "service_account_write_refused",
                    "A service account here has one token and is not suspended or "
                    "given others. Revoke it with `ixora sa revoke <name>` and mint "
                    "a new one with `ixora sa create <name> --role <role>`.",
                )
            if self._mode == "none":
                principal = self._none_mode(scope, state, method, path)
            else:
                if method == "OPTIONS" or policy.kind == "public":
                    await self.app(scope, receive, send)
                    return
                principal = await self._token_mode(scope, state, policy)
                if method == "DELETE" and path.startswith("/service-accounts/"):
                    send = self._audited(
                        send,
                        "service_account.revoke",
                        credential_id=path.removeprefix("/service-accounts/"),
                    )
        except ApiError as refusal:
            logger.warning(
                "auth_refused error_id=%s method=%s path=%r",
                refusal.error_id,
                method,
                path,
            )
            state["error_id"] = refusal.error_id
            await refusal.response()(scope, receive, send)
            return

        state["principal"] = principal
        reset = current_principal.set(principal)
        # An ownerless internal request acts for nobody, so a run it starts
        # holds no scope for the per-member check (its token's scopes stay
        # on the request for agno's gate). Without sign-in it is the local
        # admin's, as every request there is.
        acting = (
            []
            if principal is SCHEDULER_PRINCIPAL and self._mode != "none"
            else list(state[CALLER_SCOPES])
        )
        reset_scopes = acting_scopes.set(acting)
        try:
            await self.app(scope, receive, send)
        except Exception:
            # Answered by an outer middleware, so no response start passed
            # through here: the gate passed.
            if recording:
                await self._decide(scope, policy, None)
            raise
        finally:
            acting_scopes.reset(reset_scopes)
            current_principal.reset(reset)

    def _decided(self, scope: Scope, send: Send, policy: Policy) -> Send:
        """``send``, writing the request's decision row as the response
        starts."""

        async def decided_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                await self._decide(scope, policy, message["status"])
            await send(message)

        return decided_send

    @staticmethod
    async def _decide(scope: Scope, policy: Policy, status: int | None) -> None:
        """The request's decision row (:mod:`auth.decisions`): allowed unless
        ``status`` is 401 or 403 (``None``: no response started, the gate
        passed). None for a request that is not authenticated, one already
        recorded, or an allowed request of a person or a service account to an
        agno route, whose row agno's gate wrote."""
        state = scope["state"]
        if state.get(RECORDED) or not state.get("authenticated"):
            return
        denied = status in (401, 403)
        by_agno = (
            state.get("claims") is not None
            or state.get("service_account_name") is not None
        )
        if not denied and policy.kind == "agno" and by_agno:
            return
        await record_decision(
            scope,
            allowed=not denied,
            required=required_scopes(policy),
            reason=state.get("error_id") if denied else None,
        )

    async def _websocket(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Refuse a WebSocket upgrade in token mode, or in none mode one not
        made on this machine; pass any other on (agno authenticates nothing
        there in none mode)."""
        if self._mode == "none" and _loopback_only(scope) is None:
            await self.app(scope, receive, send)
            return
        # %r: the path is percent-decoded, so a raw one could forge log lines.
        logger.warning("auth_refused websocket path=%r", get_route_path(scope))
        await receive()  # websocket.connect
        await send({"type": "websocket.close", "code": 1008})

    @staticmethod
    def _none_mode(
        scope: Scope, state: MutableMapping[str, Any], method: str, path: str
    ) -> Principal:
        # agno's own in-process requests (a Company Task's run, the automation
        # tick) carry its internal token and the Host of an ASGI transport;
        # the token is proof enough that this process sent them.
        scheduled = _internal(scope)
        if not scheduled and (refusal := _loopback_only(scope)) is not None:
            raise refusal
        if _disabled_in_none_mode(method, path):
            raise ApiError(
                409,
                "auth_disabled",
                "IXORA_AUTH=none: this instance has no sign-in; every request "
                "runs as the local admin",
            )
        state["authenticated"] = True
        state["scopes"] = list(INTERNAL_SERVICE_SCOPES) if scheduled else [ADMIN_SCOPE]
        state["admin_scope"] = ADMIN_SCOPE
        state[CALLER_SCOPES] = list(state["scopes"])
        return SCHEDULER_PRINCIPAL if scheduled else LOCAL_PRINCIPAL

    async def _token_mode(
        self, scope: Scope, state: MutableMapping[str, Any], policy: Policy
    ) -> Principal:
        if not state.get("authenticated"):
            raise _unauthorized("authentication_required", "Authentication required")
        scopes: list[str] = list(state.get("scopes") or [])
        method, path = scope["method"], get_route_path(scope)
        try:
            principal, scopes = await run_in_threadpool(
                self._resolve,
                state,
                scopes,
                Headers(scope=scope),
                policy,
                f"{method} {path}",
            )
        except SQLAlchemyError:
            logger.exception("Resolving the caller failed")
            raise _unavailable() from None
        state[CALLER_SCOPES] = list(scopes)

        if (
            policy.kind == "ixora"
            and missing_scopes(scopes, policy.scopes, path)
            and not (policy.listing and readable(scopes, policy.listing))
        ):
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
        self,
        state: MutableMapping[str, Any],
        scopes: list[str],
        headers: Headers,
        policy: Policy,
        route: str,
    ) -> tuple[Principal, list[str]]:
        """The caller, and the scopes ixora's route policy checks: the token's,
        or for a person who is not an admin their role's, which also go on
        ``state["scopes"]`` for agno's gates downstream. A schedule owner's
        go on the decision row only (``DECISION_SCOPES``)."""
        if state.get("user_id") == INTERNAL_SCHEDULER_USER_ID:
            owner, owner_scopes = self._scheduled(
                headers.get(SCHEDULE_OWNER_HEADER), policy, route
            )
            if owner_scopes is not None:
                state[DECISION_SCOPES] = owner_scopes
                return owner, owner_scopes
            # agno's scheduler token leaves no scopes on the request (its
            # account's role decided agno's gate); its internal token leaves
            # the internal set.
            return owner, scopes or list(INTERNAL_SERVICE_SCOPES)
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

    def _scheduled(
        self, raw_owner: str | None, policy: Policy, route: str
    ) -> tuple[Principal, list[str] | None]:
        """agno's scheduler firing a schedule: the owner (``X-Schedule-Owner``)
        must still be active and hold the route's scopes (a person through
        their role, an account through its stored scopes, within its roles),
        and those scopes are the ones returned, for ixora's route policy; an
        unowned schedule runs as ``__scheduler__``, with no scopes of its
        own (``None``), and may not run or continue a stored agent, team or
        workflow (``403 run_owner_required``). agno re-checks only an owner
        who holds a stored role, on a schedule that saved no authority; this
        is the check for service-account owners, ixora's routes and the
        owner's active state. ``route`` is ``"METHOD /path"``."""
        if raw_owner is None:
            if _runs_stored(route):
                raise ApiError(
                    403,
                    "run_owner_required",
                    "This run has no owner: a schedule or task must belong to a "
                    "user or service account to run an agent, team or workflow.",
                )
            return SCHEDULER_PRINCIPAL, None
        owner = unquote(raw_owner)
        via = INTERNAL_SCHEDULER_USER_ID
        acting = _acting(self._principals, owner)
        if acting is None:
            raise _unauthorized(
                "schedule_owner_inactive", f"Schedule owner {owner!r} is not active"
            )
        person, owner_scopes = acting
        if policy.kind in ("ixora", "agno") and (
            lacking := missing_scopes(
                owner_scopes, policy.scopes, route.partition(" ")[2]
            )
        ):
            raise ApiError(
                403,
                "schedule_owner_denied",
                f"Schedule owner {owner!r} no longer holds {', '.join(lacking)} "
                f"for {route}.",
            )
        return replace(person, is_admin=False, via=via), list(owner_scopes)

    def _service_account(
        self, name: str, scopes: list[str], is_admin: bool
    ) -> Principal:
        """A service-account token: it acts for its owner, within the owner's
        role and its own, never beyond them (the scopes are its stored ones)."""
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
        _within_roles(name, row, scopes)
        return Principal(
            row.owner_id,
            row.owner_name,
            row.role,
            is_admin,
            via=f"{SERVICE_ACCOUNT_PRINCIPAL_PREFIX}{name}",
            credential_id=row.id,
        )

    def _audited(self, send: Send, action: str, *, credential_id: str) -> Send:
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
                        credential_id=credential_id,
                    )
                except SQLAlchemyError:
                    logger.exception("Recording %s failed", action)

        return audited_send
