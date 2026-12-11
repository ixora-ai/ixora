"""``/auth/service-accounts``: service accounts that hold a role.

A service account holds one role. The scopes agno decides its requests on, its
stored scopes, are ``meet(the role's scopes, its owner's role's scopes)``, kept
in sync as either role changes (:func:`auth.service_accounts.resync`). agno's
own mint (``POST /service-accounts``) is refused; agno's list and revoke stay.

- ``GET`` lists accounts as agno's own listing scopes them: an admin sees
  every account, anyone else their own, a service account none. Revoked
  accounts only with ``include_revoked``.
- ``POST`` mints an account for the caller, a person. The role must exist and
  the caller's role must hold every scope of it: a role it does not is one
  the role routes hide from the caller, so the answer is the same ``404
  role_not_found``. A role with privileged scopes (write, delete, service
  accounts, admin) needs ``allow_privileged`` (``400 privileged_scopes``). A member's account expires
  within :data:`MEMBER_SERVICE_ACCOUNT_DAYS` days, and a name stays with its
  first owner, revoked accounts included.
- ``PATCH`` sets the role of an active account (the caller's own, or anyone's
  for an admin), under the same checks against the account owner's role. An
  admin, who sees every role, gets ``403 role_exceeds_owner`` with the scopes
  the owner's role lacks.

The scheduler's own account, ``scheduler-worker``
(:func:`auth.service_accounts.scheduler_account`), lists with ``system`` set
and its role ``scheduler``; a mint of its name and a role set on it get
``403 system_service_account`` (the caller middleware refuses its revoke).

Each write runs in one transaction under the roles lock (:mod:`auth.roles`)
and reads the owner's role there. A mint also reads the caller's sign-in
there (:func:`auth.principals.check_session`): one disabled, removed or
given another role since the request authenticated, or signed out before
that read, gets ``401 session_revoked`` or ``session_stale``, so no account
outlives a revocation (disable, removal, reset) that commits while the mint
waits for the lock. The assignment also goes to agno's change trail
(``service_account.assigned``). ``allow_privileged`` is a check at mint
and role set, not a property of the account: a later edit of its role reaches
it either way.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import cache
from typing import Any
from uuid import uuid4

from agno.db.schemas.service_accounts import ServiceAccount
from agno.os.authz.audit import AuditEvent
from agno.os.middleware.user_scope import get_scoped_user_id
from agno.os.routers.service_accounts.schema import ServiceAccountResponse
from agno.os.service_accounts import (
    DEFAULT_EXPIRY_DAYS,
    generate_token,
    get_privileged_scopes,
    is_valid_service_account_name,
)
from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.errors import ApiError, ApiRoute
from auth import service_accounts as sa
from auth.audit import audit_sink, record
from auth.dependencies import current_principal, require_person
from auth.principals import Principal, check_session
from auth.roles import (
    SCHEDULER_ROLE,
    assigned_role,
    lock_roles,
    meet,
    missing,
    refuse_scheduler_role,
    role_exists,
    role_not_found,
    role_scopes,
    role_slug,
)
from auth.router import evict
from auth.scopes import ADMIN_SCOPE
from db.engine import get_engine

service_accounts_router = APIRouter(
    prefix="/auth/service-accounts", tags=["auth"], route_class=ApiRoute
)

# The longest a member's service account may live; members cannot mint one
# that never expires. agno's own default is 90 days.
MEMBER_SERVICE_ACCOUNT_DAYS = 90


class ServiceAccountView(ServiceAccountResponse):
    # None for an account minted before roles.
    role: str | None
    # The owner's role narrows the account below its role.
    clamped: bool
    # The scheduler's own account (scheduler-worker): no route changes it.
    system: bool = False


class CreatedServiceAccount(ServiceAccountView):
    # Shown once.
    token: str


class MintRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    role: str
    allow_privileged: bool = False
    expires_in_days: int = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=3650)
    never_expires: bool = False

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        if not is_valid_service_account_name(value):
            raise ValueError(
                "a lowercase slug: start with a letter or digit, then letters, "
                "digits, '_' or '-' (max 63 characters)"
            )
        return value

    @model_validator(mode="after")
    def _one_lifetime(self) -> MintRequest:
        if self.never_expires and "expires_in_days" in self.model_fields_set:
            raise ValueError("send expires_in_days or never_expires, not both")
        return self


class RoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str
    allow_privileged: bool = False


def _grant(
    tx: Connection,
    owner: str | None,
    role: str,
    allow_privileged: bool,
    *,
    reveal: bool,
) -> list[str]:
    """The scopes an account of ``owner`` holding ``role`` stores: the meet of
    the role's scopes and the owner's role's, read under the roles lock.
    Refuses a role that does not exist, one with scopes the owner's role does
    not hold, and a privileged one without ``allow_privileged``.

    Without ``reveal`` (a caller who is not an admin, so the owner is the
    caller), a role beyond the owner's is one the role routes hide from the
    caller, and the refusal is theirs: ``404 role_not_found``. The scheduler
    role is nobody's to give (``409 role_reserved``)."""
    if not role_exists(role):
        raise role_not_found(role)
    refuse_scheduler_role(role)
    wanted = role_scopes(role)
    ceiling = role_scopes(None if owner is None else assigned_role(tx, owner))
    if lacking := missing(ceiling, wanted):
        if not reveal:
            raise role_not_found(role)
        raise ApiError(
            403,
            "role_exceeds_owner",
            f"Role '{role}' grants scopes {owner}'s role does not: "
            f"{', '.join(lacking)}.",
            missing=lacking,
        )
    if (
        privileged := get_privileged_scopes(wanted, ADMIN_SCOPE)
    ) and not allow_privileged:
        raise ApiError(
            400,
            "privileged_scopes",
            f"Role '{role}' grants privileged scope(s): {', '.join(privileged)}. "
            "Pass allow_privileged (`--allow-privileged`).",
            scopes=privileged,
        )
    return meet(wanted, ceiling)


def _view(
    row: dict[str, Any], role: str | None, scopes_of: Callable[[str], list[str]]
) -> ServiceAccountView:
    # agno's own ``role`` field names the managed role of a declared account;
    # the view reports the Ixora role instead.
    base = ServiceAccountResponse.from_dict(row).model_dump(exclude={"role"})
    if sa.is_scheduler_account(row["id"]):
        # It stores no scopes: agno decides its requests on the role itself.
        return ServiceAccountView(
            **base, role=SCHEDULER_ROLE, clamped=False, system=True
        )
    stored = list(row.get("scopes") or [])
    granted = [] if role is None else scopes_of(role)
    clamped = role is not None and bool(
        missing(stored, granted) or missing(granted, stored)
    )
    return ServiceAccountView(**base, role=role, clamped=clamped)


def _assigned(principal: Principal, name: str, before: str | None, after: str) -> None:
    """agno's change trail: ``principal`` gave account ``name`` role ``after``."""
    audit_sink().record(
        AuditEvent(
            action="service_account.assigned",
            actor=principal.name,
            target=f"sa:{name}",
            before=[] if before is None else [role_slug(before)],
            after=[role_slug(after)],
            timestamp=int(time.time()),
        )
    )


@service_accounts_router.get("", response_model=list[ServiceAccountView])
def list_service_accounts(
    request: Request,
    include_revoked: bool = Query(False, description="Also list revoked accounts."),
) -> list[ServiceAccountView]:
    """By owner, then name."""
    with get_engine().connect() as conn:
        rows = sa.listing(
            conn, owner=get_scoped_user_id(request), include_revoked=include_revoked
        )
    scopes_of = cache(role_scopes)
    return [_view(row, row["account_role"], scopes_of) for row in rows]


@service_accounts_router.post("", response_model=CreatedServiceAccount, status_code=201)
def mint(
    body: MintRequest,
    principal: Principal = Depends(current_principal),
) -> CreatedServiceAccount:
    """A new account of the caller's holding ``role``; its token is shown
    once."""
    require_person(principal, "Only people mint service accounts")
    if body.name == sa.SCHEDULER_ACCOUNT:
        raise sa.scheduler_account_refusal()
    if not principal.is_admin and (
        body.never_expires or body.expires_in_days > MEMBER_SERVICE_ACCOUNT_DAYS
    ):
        raise ApiError(
            403,
            "service_account_lifetime",
            "A member's service account expires within "
            f"{MEMBER_SERVICE_ACCOUNT_DAYS} days: set expires_in_days to "
            f"{MEMBER_SERVICE_ACCOUNT_DAYS} or less, without never_expires",
        )
    name = body.name
    now = int(time.time())
    token, token_hash, token_prefix = generate_token()
    with get_engine().begin() as tx:
        lock_roles(tx)
        check_session(tx, principal)
        if sa.held_by_other(tx, name, principal.name):
            raise ApiError(
                409,
                "service_account_name_taken",
                f"The name {name!r} belongs to another user's service account. "
                "Choose another name.",
            )
        exists = ApiError(
            409,
            "service_account_exists",
            f"An active service account named '{name}' exists. Rotate it with "
            f"`ixora sa rotate {name}`, or revoke it first.",
        )
        if sa.name_in_use(tx, name):
            raise exists
        account = ServiceAccount(
            id=str(uuid4()),
            name=name,
            token_hash=token_hash,
            token_prefix=token_prefix,
            scopes=_grant(
                tx,
                principal.name,
                body.role,
                body.allow_privileged,
                reveal=principal.is_admin,
            ),
            user_id=principal.name,
            created_at=now,
            expires_at=None
            if body.never_expires
            else now + body.expires_in_days * 86400,
            created_by=principal.name,
        )
        try:
            stored = sa.insert_account(tx, account, body.role)
        except IntegrityError:
            raise exists from None
        if not stored:
            raise ApiError(
                503, "auth_unavailable", "Authentication is temporarily unavailable"
            )
        record(
            tx,
            "service_account.mint",
            target=account.principal,
            credential_id=account.id,
        )
    _assigned(principal, name, None, body.role)
    view = _view(account.to_dict(), body.role, role_scopes)
    return CreatedServiceAccount(**view.model_dump(), token=token)


@service_accounts_router.patch("/{name}", response_model=ServiceAccountView)
def set_role(
    name: str,
    body: RoleRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ServiceAccountView:
    """Give the active account ``name`` (the caller's, or anyone's for an
    admin) role ``role``. An account minted before roles holds one from now
    on."""
    require_person(principal, "Only people set a service account's role")
    with get_engine().begin() as tx:
        lock_roles(tx)
        row = sa.active(tx, name, owner=None if principal.is_admin else principal.name)
        if row is None:
            raise ApiError(
                404,
                "service_account_not_found",
                f"No active service account '{name}' of yours. Run `ixora sa list`.",
            )
        if sa.is_scheduler_account(row["id"]):
            raise sa.scheduler_account_refusal()
        scopes = _grant(
            tx,
            row["user_id"],
            body.role,
            body.allow_privileged,
            reveal=principal.is_admin,
        )
        sa.set_account_role(tx, row["id"], body.role, scopes)
    evict(request, [(name, row["token_hash"])])
    if row["account_role"] != body.role:
        _assigned(principal, name, row["account_role"], body.role)
    return _view({**row, "scopes": scopes}, body.role, role_scopes)
