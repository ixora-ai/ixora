"""``/auth/roles``: the roles people and service accounts hold.

Roles live in agno's role store (:mod:`auth.roles`), and these routes are the
only way to change them: agno's ``/authz`` writes are refused.

Any caller lists the roles they may see: an admin sees every role; anyone else
sees the roles they may give their service accounts (``grantable``: the
caller's scopes hold every scope of the role) and their own (for a service
account, its owner's and its own). Holder counts are shown to admins only.

Only an admin, signed in as a person, creates, edits, deletes or resets a role
(``agent_os:admin`` in the route policy; a service account gets
``403 people_only``). Each write runs in one ixora transaction that takes the
roles lock first, runs the guards, resyncs the service accounts the change
reaches (with the scopes the store write is about to set), and writes the
store last. The response names the re-scoped accounts, which are evicted from
agno's verifier cache after commit.

Guards: the built-in names (``400 invalid_role_name``); allow-only scopes from
the catalog, never an admin-only one (``400 invalid_scope``,
``400 scope_reserved``); the locked roles, admin and scheduler
(``409 role_locked``); the default role (``409 role_default``); a role someone
holds (``409 role_in_use``); reset for the built-in roles only
(``409 role_not_builtin``).
"""

from __future__ import annotations

from typing import Any, Literal

from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from agno.os.authz.authorization import ScopeInput
from agno.os.service_accounts import get_privileged_scopes
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, model_validator

from app.errors import ApiError, ApiRoute
from auth import service_accounts as sa
from auth.dependencies import current_principal, require_person
from auth.principals import Principal, PrincipalService, get_principal_service
from auth.roles import (
    ROLE_NAME,
    SCHEDULER_ROLE,
    TEMPLATES,
    lock_roles,
    missing,
    ordered,
    record_template,
    role_exists,
    role_meta,
    role_name,
    role_not_found,
    role_scopes,
    role_slug,
    role_store,
    role_users,
    validate_scopes,
)
from auth.router import evict
from auth.scopes import ADMIN_SCOPE
from db.engine import get_engine

roles_router = APIRouter(prefix="/auth/roles", tags=["auth"], route_class=ApiRoute)

_PEOPLE_MANAGE_ROLES = "Only people manage roles"


class Role(BaseModel):
    name: str
    description: str | None
    builtin: bool
    # admin and scheduler: nobody edits or deletes them.
    locked: bool
    # The role an invite without a role gets.
    default: bool
    # A service account holding it needs allow_privileged.
    privileged: bool
    scopes: list[str]
    # Holders; null for a caller who is not an admin.
    users: int | None
    service_accounts: int | None
    # The caller may give it to their service accounts. Never the scheduler
    # role, which only the scheduler's own account holds.
    grantable: bool


class CreateRole(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    scopes: list[str]
    description: str | None = None


class UpdateRole(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scopes: list[str] | None = None
    # Absent or null: unchanged; "": cleared.
    description: str | None = None
    # Only true: the role that was the default stops being it.
    default: Literal[True] | None = None

    @model_validator(mode="after")
    def _a_change(self) -> UpdateRole:
        if self.scopes is None and self.description is None and self.default is None:
            raise ValueError("send scopes, description or default")
        return self


class RoleChanged(BaseModel):
    role: Role
    # Service accounts whose stored scopes changed with the role.
    resynced_service_accounts: list[str]


def _locked(name: str) -> ApiError | None:
    if (template := TEMPLATES.get(name)) is not None and template.locked:
        return ApiError(
            409,
            "role_locked",
            f"The {name} role is built in and locked: it cannot be edited or "
            "deleted.",
        )
    return None


def _holders() -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """The principals and the service accounts holding each role."""
    with get_engine().connect() as conn:
        return role_users(conn), sa.holders(conn)


def _own_roles(principal: Principal, service: PrincipalService) -> set[str]:
    """The caller's role, and for a service account its own role too."""
    own = {principal.role}
    via = principal.via or ""
    if via.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
        row = service.service_account_owner(
            via.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
        )
        if row is not None and row.account_role is not None:
            own.add(row.account_role)
    return own


def _view(
    name: str,
    meta: dict[str, Any],
    *,
    held: list[str],
    default: str | None,
    holders: tuple[dict[str, list[str]], dict[str, list[str]]] | None,
) -> Role:
    scopes = role_scopes(name)
    template = TEMPLATES.get(name)
    return Role(
        name=name,
        description=meta.get("description") or None,
        builtin=template is not None,
        locked=template is not None and template.locked,
        default=name == default,
        privileged=bool(get_privileged_scopes(scopes, ADMIN_SCOPE)),
        scopes=scopes,
        users=None if holders is None else len(holders[0].get(name, [])),
        service_accounts=None if holders is None else len(holders[1].get(name, [])),
        grantable=name != SCHEDULER_ROLE and not missing(held, scopes),
    )


def _held(request: Request) -> list[str]:
    return list(getattr(request.state, "scopes", None) or [])


def _role(request: Request, name: str) -> Role:
    """Role ``name`` as an admin sees it, after a write."""
    return _view(
        name,
        role_meta()[name],
        held=_held(request),
        default=role_name(role_store().default_role()),
        holders=_holders(),
    )


@roles_router.get("", response_model=list[Role])
def list_roles(
    request: Request,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> list[Role]:
    """The built-in roles (``admin``, ``member``, ``scheduler``), then the
    other roles by name: every role for an admin, else the roles the caller
    may grant and their own."""
    meta = role_meta()
    default = role_name(role_store().default_role())
    holders = _holders() if principal.is_admin else None
    own = _own_roles(principal, service)
    views = [
        _view(name, meta[name], held=_held(request), default=default, holders=holders)
        for name in ordered(meta)
    ]
    return [
        view
        for view in views
        if principal.is_admin or view.grantable or view.name in own
    ]


@roles_router.get("/{name}", response_model=Role)
def get_role(
    name: str,
    request: Request,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> Role:
    """One role; ``404 role_not_found`` also for a role the caller may not
    see."""
    meta = role_meta()
    if name not in meta:
        raise role_not_found(name)
    view = _view(
        name,
        meta[name],
        held=_held(request),
        default=role_name(role_store().default_role()),
        holders=_holders() if principal.is_admin else None,
    )
    if not (
        principal.is_admin or view.grantable or name in _own_roles(principal, service)
    ):
        raise role_not_found(name)
    return view


@roles_router.post("", response_model=Role, status_code=201)
def create_role(
    body: CreateRole,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> Role:
    require_person(principal, _PEOPLE_MANAGE_ROLES)
    name = body.name
    if not ROLE_NAME.fullmatch(name) or name in TEMPLATES:
        raise ApiError(
            400,
            "invalid_role_name",
            f"Invalid role name '{name}': 1-32 characters of a-z, 0-9, '_' and '-', "
            "starting with a letter. admin, member and scheduler are built in; "
            "restore a deleted member with `ixora roles reset member`.",
        )
    grants: list[ScopeInput] = [*validate_scopes(body.scopes)]
    with get_engine().begin() as tx:
        lock_roles(tx)
        if role_exists(name):
            raise ApiError(
                409,
                "role_exists",
                f"Role '{name}' exists. Change it with `ixora roles edit {name}`.",
            )
        role_store().set_role_scopes(
            role_slug(name),
            grants,
            actor=principal.name,
            name=name,
            description=body.description or None,
        )
    return _role(request, name)


@roles_router.patch("/{name}", response_model=RoleChanged)
def update_role(
    name: str,
    body: UpdateRole,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> RoleChanged:
    """Replace the role's scopes, set its description, or make it the default.
    A scopes edit resyncs the accounts holding the role (or whose owner does),
    also when the scopes are unchanged: a retry heals a sync that failed."""
    require_person(principal, _PEOPLE_MANAGE_ROLES)
    if (refusal := _locked(name)) is not None:
        raise refusal
    scopes = None if body.scopes is None else validate_scopes(body.scopes)
    slug = role_slug(name)
    store = role_store()
    resynced: list[tuple[str, str]] = []
    with get_engine().begin() as tx:
        lock_roles(tx)
        if not role_exists(name):
            raise role_not_found(name)
        if scopes is not None:
            resynced = sa.resync(tx, roles={name}, pending_scopes=(name, scopes))
        description = body.description
        if description is not None and description == (
            (store.get_role(slug) or {}).get("description") or ""
        ):
            description = None
        is_default = True if body.default and store.default_role() != slug else None
        if scopes is not None and scopes != role_scopes(name):
            grants: list[ScopeInput] = [*scopes]
            store.set_role_scopes(slug, grants, actor=principal.name)
        if description is not None or is_default:
            store.set_role_meta(
                slug,
                description=description,
                is_default=is_default,
                actor=principal.name,
            )
    return RoleChanged(
        role=_role(request, name), resynced_service_accounts=evict(request, resynced)
    )


@roles_router.delete("/{name}", status_code=204)
def delete_role(
    name: str, principal: Principal = Depends(current_principal)
) -> Response:
    require_person(principal, _PEOPLE_MANAGE_ROLES)
    if (refusal := _locked(name)) is not None:
        raise refusal
    slug = role_slug(name)
    store = role_store()
    with get_engine().begin() as tx:
        lock_roles(tx)
        if not role_exists(name):
            raise role_not_found(name)
        if store.default_role() == slug:
            raise ApiError(
                409,
                "role_default",
                f"'{name}' is the default role for invites. Make another role the "
                "default first: `ixora roles edit <role> --default`.",
            )
        # agno's delete would drop the holders' assignments without a word.
        users = role_users(tx).get(name, [])
        accounts = sa.holders(tx).get(name, [])
        if users or accounts:
            raise ApiError(
                409,
                "role_in_use",
                f"Role '{name}' is held by {len(users)} user(s) and {len(accounts)} "
                "service account(s). Move them to another role, or revoke the "
                "accounts (`ixora sa revoke <name>`; an expired account can only "
                "be revoked), first.",
                users=users,
                service_accounts=accounts,
            )
        store.remove_role(slug, actor=principal.name)
    return Response(status_code=204)


@roles_router.post("/{name}:reset", response_model=RoleChanged)
def reset_role(
    name: str,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> RoleChanged:
    """Restore a built-in role to its shipped template (scopes and
    description), re-creating it if it was deleted, and resync the accounts it
    reaches."""
    require_person(principal, _PEOPLE_MANAGE_ROLES)
    template = TEMPLATES.get(name)
    if template is None:
        raise ApiError(
            409,
            "role_not_builtin",
            "Only the built-in roles admin, member and scheduler can be reset.",
        )
    store = role_store()
    with get_engine().begin() as tx:
        lock_roles(tx)
        existed = role_exists(name)
        resynced = sa.resync(tx, roles={name}, pending_scopes=(name, template.scopes))
        record_template(tx, template)
        grants: list[ScopeInput] = [*template.scopes]
        store.set_role_scopes(
            role_slug(name),
            grants,
            actor=principal.name,
            name=template.name,
            description=template.description,
            is_default=True
            if not existed and template.default and store.default_role() is None
            else None,
        )
    return RoleChanged(
        role=_role(request, name), resynced_service_accounts=evict(request, resynced)
    )
