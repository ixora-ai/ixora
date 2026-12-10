"""``/auth`` routes: signing in and out, who am I, the scope catalog, and users.

Public (no credential; rate limited per client IP by ``AUTH_RATE_LIMIT``):
``POST /auth/login``, ``POST /auth/token``, ``POST /auth/logout``. Failed
password sign-ins lock out a name from one client IP, never from every IP,
and at most :data:`PASSWORD_CHECKS` password checks (PBKDF2) run at once,
shared out between client IPs (:func:`_password_check`); redeeming a code
with a password takes one too. Any caller:
``GET /auth/me``, ``GET /auth/scopes``, ``POST /auth/login-links`` (people
only). ``/auth/users*`` need ``users:read`` / ``users:write`` /
``users:delete``, which only admins hold; the caller middleware enforces them
(:mod:`auth.scopes`), and every user write refuses a service account
(``403 people_only``). Roles and service accounts have their own routers
(:mod:`auth.roles_router`, :mod:`auth.sa_router`).

Refusals are ``{"detail", "error_id", …}``; the ids are listed in
``auth/README.md``.
"""

from __future__ import annotations

import asyncio
import logging
import unicodedata
from collections import Counter
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from threading import Lock
from typing import Literal
from uuid import UUID

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ApiRoute
from auth import issuer
from auth.control_plane import (
    Connection,
    ControlPlaneStore,
    get_control_plane_store,
)
from auth.decisions import bearer_token
from auth.dependencies import current_principal, require_person
from auth.principals import (
    UNSET,
    Binding,
    Client,
    KeyKind,
    Principal,
    PrincipalService,
    Purpose,
    SignedIn,
    Status,
    User,
    get_principal_service,
    normalize_email,
    validate_principal_name,
)
from auth.rate_limit import RateLimiter
from auth.scopes import catalog
from connections.service import get_connections_service
from skills.loader import clear_cache as clear_skills_cache

logger = logging.getLogger(__name__)

auth_router = APIRouter(prefix="/auth", tags=["auth"], route_class=ApiRoute)

# Per client IP on the public routes (AUTH_RATE_LIMIT), and failed password
# sign-ins per user name and client IP: a flood of wrong passwords from one
# address cannot lock the name out for everyone else. In memory: abuse
# prevention, not a guarantee.
_client_limiter = RateLimiter()
_password_failures = RateLimiter(max_requests=10, window_seconds=15 * 60)


@dataclass(eq=False)
class _Turn:
    """A sign-in's claim on a password check slot; ``wake`` is thread-safe."""

    ip: str
    wake: Callable[[], object]
    admitted: bool = False


# Password checks (600,000 PBKDF2 rounds each) running at once. A sign-in that
# finds none free waits for one on the event loop, never in a worker thread of
# the pool every sync route shares, and gets 429 after _PASSWORD_CHECK_WAIT
# seconds, or at once when _PASSWORD_CHECK_QUEUE sign-ins already wait. A
# freed slot goes to the waiting sign-in whose client IP runs the fewest
# checks, the oldest first: fewer addresses than slots cannot keep the slots
# from anyone else, and people who share one address (a NAT, a proxy, Docker
# Desktop, rootless Podman) still use every slot while nobody else waits.
# 15 s lets a burst of about 4 + 60 / (seconds per check) sign-ins through,
# as many as the old thread-bound gate did; the queue cap is about what that
# serves at 0.11 s a check, and keeps each freed slot's search short.
PASSWORD_CHECKS = 4
_PASSWORD_CHECK_WAIT = 15.0
_PASSWORD_CHECK_QUEUE = 512
_checks_lock = Lock()
_checks_in_flight: Counter[str] = Counter()  # per client IP; no zero counts
_checks_waiting: list[_Turn] = []  # the oldest first; only while all are busy


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limited(request: Request) -> None:
    allowed, headers = _client_limiter.check(f"ip:{_client_ip(request)}")
    if not allowed:
        raise ApiError(429, "rate_limited", "Rate limit exceeded", headers=headers)


def _admit(turn: _Turn) -> None:
    """Give ``turn`` a free slot. The caller holds ``_checks_lock``."""
    _checks_in_flight[turn.ip] += 1
    turn.admitted = True


def _free(ip: str) -> None:
    """Hand a slot of ``ip``'s on to a waiting sign-in, or free it. The next
    sign-in is chosen while ``ip`` still counts the slot: otherwise four
    addresses that each run one check and have one more waiting would keep
    every slot. The caller holds ``_checks_lock``."""
    if _checks_waiting:
        turn = min(_checks_waiting, key=lambda t: _checks_in_flight[t.ip])
        _checks_waiting.remove(turn)
        _admit(turn)
        turn.wake()
    _checks_in_flight[ip] -= 1
    if not _checks_in_flight[ip]:
        del _checks_in_flight[ip]


def _busy() -> ApiError:
    return ApiError(
        429,
        "rate_limited",
        "Too many sign-ins at once. Try again in a moment.",
        headers={"Retry-After": "1"},
    )


@asynccontextmanager
async def _password_check(ip: str) -> AsyncIterator[None]:
    """One of the :data:`PASSWORD_CHECKS` slots, waited for on the event loop;
    429 when none comes within :data:`_PASSWORD_CHECK_WAIT` seconds, or when
    the queue is full."""
    woken = asyncio.Event()
    turn = _Turn(
        ip, partial(asyncio.get_running_loop().call_soon_threadsafe, woken.set)
    )
    with _checks_lock:
        if _checks_in_flight.total() < PASSWORD_CHECKS:
            _admit(turn)
        elif len(_checks_waiting) < _PASSWORD_CHECK_QUEUE:
            _checks_waiting.append(turn)
        else:
            raise _busy()
    try:
        if not turn.admitted:
            with anyio.move_on_after(_PASSWORD_CHECK_WAIT):
                await woken.wait()
            with _checks_lock:
                if not turn.admitted:
                    _checks_waiting.remove(turn)
                    raise _busy()
        yield
    finally:
        with _checks_lock:
            if turn.admitted:
                _free(ip)
            elif turn in _checks_waiting:  # cancelled while it waited
                _checks_waiting.remove(turn)


# --------------------------------------------------------------------------
# Payloads
# --------------------------------------------------------------------------


class UserRef(BaseModel):
    name: str
    role: str


class LoginRequest(BaseModel):
    """Either ``name`` + ``password``, or ``code`` (+ ``password`` for an invite
    or reset code)."""

    model_config = ConfigDict(extra="forbid")

    # A name no user can have is refused here, before the password check, the
    # audit row and the lockout limiter. The length check runs first, so the
    # refusal never echoes an oversized name.
    name: str | None = Field(default=None, max_length=64)
    password: SecretStr | None = None
    code: SecretStr | None = None
    client: Client = "cli"
    # Shown in the user's sign-in keys; defaults to the client kind.
    label: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str | None) -> str | None:
        return None if value is None else validate_principal_name(value)

    # A control character (NUL above all) fails the key's insert after the
    # password hash, rolling back the code's redemption: refused up front.
    @field_validator("label")
    @classmethod
    def _printable_label(cls, value: str | None) -> str | None:
        if value is not None and any(unicodedata.category(c) == "Cc" for c in value):
            raise ValueError("label must not contain control characters")
        return value

    @model_validator(mode="after")
    def _one_way_in(self) -> LoginRequest:
        if (self.name is None) == (self.code is None):
            raise ValueError("send either name and password, or code")
        if self.name is not None and self.password is None:
            raise ValueError("password is required with name")
        return self


class AccessToken(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = issuer.ACCESS_TTL_SECONDS
    user: UserRef


class SignInResponse(AccessToken):
    sign_in_key: str
    sign_in_key_id: UUID
    sign_in_key_expires_at: datetime | None


class ServiceAccountRef(BaseModel):
    id: str
    name: str
    expires_at: datetime | None
    # The account's own role; None for an account minted before roles.
    role: str | None


class SignInKeyRef(BaseModel):
    id: UUID
    kind: KeyKind
    label: str
    prefix: str
    expires_at: datetime | None


class Me(BaseModel):
    # agno's user_id: the name, ``sa:<name>``, or ``__scheduler__``.
    user_id: str
    # The person: the account's owner for a service account.
    name: str
    kind: Literal["user", "service_account", "scheduler"]
    # The person's role; a service account's owner's.
    role: str
    scopes: list[str]
    service_account: ServiceAccountRef | None
    sign_in_key: SignInKeyRef | None
    default_connection: str | None
    # A person's os.agno.com account (by email), if set.
    email: str | None = None


class ScopeCell(BaseModel):
    scope: str
    privileged: bool
    # Belongs to the admin role only: no role may name it.
    reserved: bool
    held: bool


class ScopeRow(BaseModel):
    resource: str
    actions: dict[str, ScopeCell]


class ScopeCatalog(BaseModel):
    resources: list[ScopeRow]


class LoginLink(BaseModel):
    code: str
    expires_at: datetime


class InviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Default: made from the email (``name_from_email``).
    name: str | None = None
    # Any existing role; default: the store's default role.
    role: str | None = None
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    # The os.agno.com account (by email) the user signs in as.
    email: str | None = None

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str | None) -> str | None:
        return None if value is None else validate_principal_name(value)

    @model_validator(mode="after")
    def _name_or_email(self) -> InviteRequest:
        if self.name is None and self.email is None:
            raise ValueError("Give name, email, or both.")
        return self

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str | None) -> str | None:
        return None if value is None else normalize_email(value)


class ControlPlaneConnect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The AgentOS id in os.agno.com (Settings → AgentOS → General).
    os_id: str = Field(min_length=1, max_length=200)
    # The PEM RSA public key os.agno.com shows for the OS (Security).
    public_key: str = Field(min_length=1, max_length=10_000)
    join_mode: Literal["invite", "auto"] = "invite"


class ControlPlaneStatus(BaseModel):
    connected: bool
    os_id: str | None = None
    fingerprint: str | None = None
    join_mode: Literal["invite", "auto"] | None = None
    connected_by: str | None = None
    connected_at: datetime | None = None


class ControlPlaneDisconnected(BaseModel):
    revoked_sign_in_keys: int


class Invited(BaseModel):
    name: str
    role: str
    status: Literal["invited"] = "invited"
    code: str
    expires_at: datetime


class UserEdit(BaseModel):
    """At least one field. ``email: null`` clears the email."""

    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    # The os.agno.com account (by email) the user signs in as.
    email: str | None = None
    # Whether an admin may sign in through os.agno.com.
    allow_control_plane: bool | None = None

    @model_validator(mode="after")
    def _some_field(self) -> UserEdit:
        if not self.model_fields_set:
            raise ValueError("Give role, email or allow_control_plane.")
        if "role" in self.model_fields_set and self.role is None:
            raise ValueError("role cannot be null.")
        return self


class RoleChanged(BaseModel):
    user: User
    # Service accounts whose stored scopes changed with the new role.
    resynced_service_accounts: list[str]


class DisabledUser(BaseModel):
    user: User
    revoked_sign_in_keys: int
    revoked_service_accounts: list[str]
    bindings: list[Binding]
    connections: list[str]
    schedule_owners: list[str]


class RemovedUser(BaseModel):
    name: str
    role: str | None
    status: Status
    # True: nothing was changed; the rest is what a removal would delete.
    dry_run: bool
    connections: list[str]
    service_accounts: list[str]
    toolkits: list[str]
    agents: list[str]
    # Bindings deleted: on the user's connections, and on their agents.
    bindings: list[Binding]
    # Instance toolkits the user added, now recorded as the caller's.
    reassigned_toolkits: list[str]
    # Other people's schedules aimed at the user's agents, now disabled.
    disabled_schedules: int
    # Rows deleted per table (``schema.table``).
    rows: dict[str, int]
    # Other users' ixora/v3 agents whose sources went with the user's secrets
    # or managed connections; each needs an apply with its secrets again.
    sources_forgotten: list[str] = []


class UserOnly(BaseModel):
    user: User


class ResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Default: 72 for a user who is still invited, 24 for an active one.
    expires_in_hours: int | None = Field(default=None, ge=1, le=720)


class CodeIssued(BaseModel):
    name: str
    purpose: Purpose
    code: str
    expires_at: datetime


def _signed_in(signed: SignedIn) -> SignInResponse:
    return SignInResponse(
        access_token=issuer.issue(signed.name, signed.role, signed.key_id),
        user=UserRef(name=signed.name, role=signed.role),
        sign_in_key=signed.key,
        sign_in_key_id=signed.key_id,
        sign_in_key_expires_at=signed.key_expires_at,
    )


def evict(request: Request, revoked: list[tuple[str, str]]) -> list[str]:
    """Drop service accounts that were revoked or re-scoped from agno's
    verifier cache on this app, so their tokens fail (or change) now rather
    than when the cache entry ages out."""
    verifier = getattr(request.app.state, "service_account_verifier", None)
    if verifier is not None:
        for _, token_hash in revoked:
            verifier.invalidate(token_hash)
    return [name for name, _ in revoked]


# --------------------------------------------------------------------------
# Signing in and out (public)
# --------------------------------------------------------------------------


@auth_router.post(
    "/login", response_model=SignInResponse, dependencies=[Depends(_rate_limited)]
)
async def login(
    body: LoginRequest,
    request: Request,
    service: PrincipalService = Depends(get_principal_service),
) -> SignInResponse:
    """Sign in with a password or a one-time code; returns a sign-in key (shown
    once) and a first access token. A reset code revokes the user's service
    accounts: they are evicted from agno's verifier cache here.

    Async so that a sign-in waiting for a password check holds no worker
    thread; the check, and a code's redemption, run in one."""
    label = body.label or body.client
    password = None if body.password is None else body.password.get_secret_value()
    if body.code is not None:
        # An invite or reset code hashes the new password: one of the slots.
        checked = (
            nullcontext() if password is None else _password_check(_client_ip(request))
        )
        async with checked:
            signed = await run_in_threadpool(
                service.redeem,
                body.code.get_secret_value(),
                password,
                client=body.client,
                label=label,
            )
        evict(request, signed.revoked)
        return _signed_in(signed)
    name = body.name or ""
    lockout = f"{name}@{_client_ip(request)}"
    if _password_failures.full(lockout):
        raise ApiError(
            429,
            "rate_limited",
            f"Too many failed sign-ins for {name!r}. Try again in 15 minutes.",
        )
    try:
        async with _password_check(_client_ip(request)):
            signed = await run_in_threadpool(
                service.login, name, password or "", client=body.client, label=label
            )
    except ApiError as exc:
        if exc.error_id == "invalid_credentials":
            _password_failures.check(lockout)
        raise
    return _signed_in(signed)


@auth_router.post(
    "/token", response_model=AccessToken, dependencies=[Depends(_rate_limited)]
)
def token(
    request: Request, service: PrincipalService = Depends(get_principal_service)
) -> AccessToken:
    """Exchange a sign-in key (``Authorization: Bearer ixp_…``) for a 15-minute
    access token carrying the user's current role."""
    key = bearer_token(request.scope)
    holder = None if key is None else service.exchange(key)
    if holder is None:
        raise ApiError(
            401,
            "invalid_credentials",
            "The sign-in key is invalid, revoked, or expired. Sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return AccessToken(
        access_token=issuer.issue(holder.name, holder.role, holder.key_id),
        user=UserRef(name=holder.name, role=holder.role),
    )


@auth_router.post("/logout", status_code=204, dependencies=[Depends(_rate_limited)])
def logout(
    request: Request, service: PrincipalService = Depends(get_principal_service)
) -> Response:
    """Revoke the sign-in key sent as the bearer. Idempotent."""
    key = bearer_token(request.scope)
    if key is not None:
        service.logout(key)
    return Response(status_code=204)


# --------------------------------------------------------------------------
# Any caller
# --------------------------------------------------------------------------


@auth_router.get("/me", response_model=Me)
def me(
    request: Request,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> Me:
    via = principal.via or ""
    account_name = via.removeprefix("sa:") if via.startswith("sa:") else None
    kind: Literal["user", "service_account", "scheduler"] = (
        "service_account"
        if account_name is not None
        else "scheduler"
        if principal.via
        else "user"
    )
    account = None
    if account_name is not None:
        row = service.service_account_owner(account_name)
        expires = None if row is None else row.expires_at
        account = ServiceAccountRef(
            id=principal.credential_id or "",
            name=account_name,
            expires_at=None
            if expires is None
            else datetime.fromtimestamp(expires, UTC),
            role=None if row is None else row.account_role,
        )
    key = None
    if kind == "user" and principal.credential_id is not None:
        info = service.sign_in_key(UUID(principal.credential_id))
        if info is not None:
            key = SignInKeyRef(
                id=info.id,
                kind=info.kind,
                label=info.label,
                prefix=info.prefix,
                expires_at=info.expires_at,
            )
    default = get_connections_service().default(principal)
    return Me(
        user_id=getattr(request.state, "user_id", None) or principal.name,
        name=principal.name,
        kind=kind,
        role=principal.role,
        scopes=list(getattr(request.state, "scopes", None) or []),
        service_account=account,
        sign_in_key=key,
        default_connection=None if default is None else default.name,
        email=service.email_of(principal.name) if key is not None else None,
    )


@auth_router.get("/scopes", response_model=ScopeCatalog)
def scopes(request: Request) -> ScopeCatalog:
    """The scope matrix, with the scopes the caller holds (a person's role's,
    an admin's ``agent_os:admin``, an account's stored ones) and those only
    the admin role holds."""
    rows = catalog(list(getattr(request.state, "scopes", None) or []))
    return ScopeCatalog.model_validate({"resources": rows})


@auth_router.post("/login-links", response_model=LoginLink, status_code=201)
def login_link(
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> LoginLink:
    """A single-use browser sign-in code, valid for 60 seconds (``ixora ui``)."""
    require_person(principal, "Only people sign in to the UI")
    issued = service.login_link(principal)
    return LoginLink(code=issued.code, expires_at=issued.expires_at)


# --------------------------------------------------------------------------
# Users (users:read / users:write; writes by people only)
# --------------------------------------------------------------------------

_PEOPLE_MANAGE_USERS = "Only people manage users"


@auth_router.get("/users", response_model=list[User])
def list_users(
    service: PrincipalService = Depends(get_principal_service),
) -> list[User]:
    return service.list_users()


@auth_router.post("/users", response_model=Invited, status_code=201)
def invite(
    body: InviteRequest,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> Invited:
    """Create an invited user holding an existing role (default: the default
    role); their one-time code is shown once."""
    require_person(principal, _PEOPLE_MANAGE_USERS)
    issued = service.invite(
        body.name,
        body.role,
        hours=body.expires_in_hours,
        created_by=principal.id,
        email=body.email,
    )
    assert issued.role is not None  # an invite always assigns one
    return Invited(
        name=issued.name,
        role=issued.role,
        code=issued.code,
        expires_at=issued.expires_at,
    )


@auth_router.patch("/users/{name}", response_model=RoleChanged)
def edit_user(
    name: str,
    body: UserEdit,
    request: Request,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> RoleChanged:
    """Change ``name``'s role, email or os.agno.com allowance. A new role
    resyncs their service accounts (and evicts them from agno's verifier
    cache), never revokes them. A changed or cleared email revokes their
    os.agno.com sign-in."""
    require_person(principal, _PEOPLE_MANAGE_USERS)
    fields = body.model_fields_set
    user = None
    if fields & {"email", "allow_control_plane"}:
        user = service.edit(
            name,
            email=body.email if "email" in fields else UNSET,
            control_plane_allowed=body.allow_control_plane,
        )
    resynced: list[str] = []
    if body.role is not None:
        change = service.set_role(name, body.role)
        user, resynced = change.user, evict(request, change.resynced)
    assert user is not None
    return RoleChanged(user=user, resynced_service_accounts=resynced)


@auth_router.post("/users/{name}:disable", response_model=DisabledUser)
def disable(
    name: str,
    request: Request,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> DisabledUser:
    require_person(principal, _PEOPLE_MANAGE_USERS)
    done = service.disable(name)
    # Committed: a failure to drop their connections' cached targets and pools
    # is logged, not answered (nothing runs on them while they are disabled).
    try:
        connections = get_connections_service()
        for connection_id, version in done.pools:
            connections.retire(connection_id, version)
    except Exception:
        logger.exception("Disabled %s, but retiring their connections failed", name)
    if done.toolbox_agents:
        from toolbox.service import get_supervisor

        for agent_id in done.toolbox_agents:
            try:
                get_supervisor().stop(agent_id)
            except Exception:
                logger.exception("Disabled %s, but stopping %s failed", name, agent_id)
    return DisabledUser(
        user=done.user,
        revoked_sign_in_keys=done.revoked_sign_in_keys,
        revoked_service_accounts=evict(request, done.revoked),
        bindings=done.bindings,
        connections=done.connections,
        schedule_owners=done.schedule_owners,
    )


# --------------------------------------------------------------------------
# os.agno.com (agent_os:admin; writes by people only)
# --------------------------------------------------------------------------


def _status(connection: Connection | None) -> ControlPlaneStatus:
    if connection is None:
        return ControlPlaneStatus(connected=False)
    return ControlPlaneStatus(
        connected=True,
        os_id=connection.os_id,
        fingerprint=connection.fingerprint,
        join_mode=connection.join_mode,
        connected_by=connection.connected_by,
        connected_at=connection.connected_at,
    )


@auth_router.get("/control-plane", response_model=ControlPlaneStatus)
def control_plane_status(
    store: ControlPlaneStore = Depends(get_control_plane_store),
) -> ControlPlaneStatus:
    return _status(store.get())


@auth_router.put("/control-plane", response_model=ControlPlaneStatus)
def control_plane_connect(
    body: ControlPlaneConnect,
    principal: Principal = Depends(current_principal),
    store: ControlPlaneStore = Depends(get_control_plane_store),
) -> ControlPlaneStatus:
    """Connect os.agno.com: its tokens for AgentOS ``os_id``, signed with
    ``public_key``, sign people in by email. Applies at the next request."""
    require_person(principal, "Only people connect os.agno.com")
    return _status(
        store.connect(
            body.os_id, body.public_key, body.join_mode, actor_id=principal.id
        )
    )


@auth_router.delete("/control-plane", response_model=ControlPlaneDisconnected)
def control_plane_disconnect(
    principal: Principal = Depends(current_principal),
    store: ControlPlaneStore = Depends(get_control_plane_store),
) -> ControlPlaneDisconnected:
    require_person(principal, "Only people disconnect os.agno.com")
    return ControlPlaneDisconnected(revoked_sign_in_keys=store.disconnect())


@auth_router.post("/users/{name}:enable", response_model=UserOnly)
def enable(
    name: str,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> UserOnly:
    require_person(principal, _PEOPLE_MANAGE_USERS)
    return UserOnly(user=service.enable(name))


@auth_router.post("/users/{name}:reset", response_model=CodeIssued, status_code=201)
def reset(
    name: str,
    body: ResetRequest | None = None,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> CodeIssued:
    """A new invite code (never activated) or reset code; earlier unused codes
    stop working."""
    require_person(principal, _PEOPLE_MANAGE_USERS)
    issued = service.reset(
        name,
        hours=None if body is None else body.expires_in_hours,
        created_by=principal.id,
    )
    return CodeIssued(
        name=issued.name,
        purpose=issued.purpose,
        code=issued.code,
        expires_at=issued.expires_at,
    )


@auth_router.delete("/users/{name}", response_model=RemovedUser)
def remove(
    name: str,
    request: Request,
    dry_run: bool = Query(False, description="Report what would be removed."),
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> RemovedUser:
    """Remove the user and everything stored for them, for good: sign-in keys,
    codes, service accounts, connections and their secrets, bindings on them,
    personal toolkits, stored agents, sessions, memories, learnings, traces,
    schedules. Instance toolkits they added become the caller's. The name is
    free for a new invite."""
    require_person(principal, _PEOPLE_MANAGE_USERS)
    done = service.remove(name, principal, dry_run=dry_run)
    if not done.dry_run:
        # The removal has committed, and nothing here outlives it (every
        # request re-reads the rows): a failure is logged, not answered.
        try:
            evict(request, [("", token_hash) for token_hash in done.token_hashes])
            connections = get_connections_service()
            for connection_id, version in done.pools:
                connections.retire(connection_id, version)
            clear_skills_cache()
        except Exception:
            logger.exception("Removed %s, but evicting its cached state failed", name)
    return RemovedUser(
        name=done.name,
        role=done.role,
        status=done.status,
        dry_run=done.dry_run,
        connections=done.connections,
        service_accounts=done.service_accounts,
        toolkits=done.toolkits,
        agents=done.agents,
        bindings=done.bindings,
        reassigned_toolkits=done.reassigned_toolkits,
        disabled_schedules=done.disabled_schedules,
        rows=done.rows,
        sources_forgotten=done.sources_forgotten,
    )
