"""Roles: agno's role store, the shipped templates, and the rules around them.

agno's role store (``agno.os.authz``, in the main database) is the one record
of each person's role and of each role's scopes. A role edit applies on the
next request: agno reads the store fresh, and so does the caller middleware.

- **Slugs.** A role named ``member`` is stored as ``role:member``. agno keeps
  subjects and roles in one namespace, and the bootstrap principal is named
  ``admin``; a principal name never holds a colon, so the two cannot collide.
  The API and the CLI speak bare names.
- **Writes** go through :func:`role_store` only, inside an ixora transaction
  that took :data:`ROLES_LOCK_KEY` first and runs its guards before the store
  write, which comes last (``auth.principals``).
- **Reads** of a person's role join agno's grouping table in SQL
  (:func:`principal_role_slug`); ``local`` reads as admin and is never in the
  store.
- **Templates.** ``admin`` (``agent_os:admin``, locked), ``member`` (the
  default for invites) and ``scheduler`` (locked, held only by the
  scheduler's service account and never assigned, :func:`refuse_scheduler_role`)
  ship as :data:`TEMPLATES`. The boot creates each once
  and later adds only the scopes a newer template version adds
  (:func:`reconcile_templates`): scopes an admin removed stay removed.
- **Scopes** are allow-only. :data:`ADMIN_ONLY_SCOPES` belong to the admin role
  alone: each is admin-equivalent.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any

from agno.os.authz import Authorization
from agno.os.authz.authorization import ScopeInput
from agno.registry._reserved import MANAGER_RESOURCES
from sqlalchemy import Column, ColumnElement, MetaData, Table, Text, case, literal
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from app.errors import ApiError
from auth.audit import BOOT, audit_sink
from auth.scopes import ADMIN_ONLY_SCOPES, ADMIN_SCOPE, catalog_cells, holds
from db.session import get_postgres_db
from db.tables import LOCAL_PRINCIPAL_ID, principals, role_templates

logger = logging.getLogger(__name__)

ROLE_PREFIX = "role:"
ROLE_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")

# The pg_advisory_xact_lock every ixora transaction takes first when it writes
# a role or an assignment, runs the last-admin guard, revokes a person's
# credentials (disable, removal, a code's redemption) or mints a service
# account, or issues a reset code ("ixora.rl"). Taken first, before any row
# lock, so those transactions run one at a time and cannot deadlock.
ROLES_LOCK_KEY = 0x69786F72612E726C

# Resources a role may name one of (``agents:<id>:run``).
_PER_RESOURCE = ("agents", "teams", "workflows")


def role_slug(name: str) -> str:
    """The store's slug of role ``name``."""
    return f"{ROLE_PREFIX}{name}"


def role_name(slug: str | None) -> str | None:
    """The role name of ``slug``; ``None`` for no slug or an unprefixed one."""
    if slug is None or not slug.startswith(ROLE_PREFIX):
        return None
    return slug.removeprefix(ROLE_PREFIX)


@cache
def role_store() -> Authorization:
    """agno's role API on the main database, one per process. Its change trail
    goes to :func:`auth.audit.audit_sink`. ``trust_token_scopes`` matches the
    object AgentOS enforces with: agno's own last-admin guard stays off, and
    ixora's decides (``auth.principals``)."""
    return Authorization(
        db=get_postgres_db(), audit=audit_sink(), trust_token_scopes=True
    )


@cache
def grouping() -> Table:
    """agno's grouping table (who holds which role), for ixora's role reads.
    Outside ``ixora_metadata``: the schema sync never sees it."""
    db = get_postgres_db()
    return Table(
        db.authz_grouping_table_name,
        MetaData(schema=db.db_schema),
        Column("subject", Text, primary_key=True),
        Column("role", Text, primary_key=True),
    )


def principal_role_slug(principals: Table) -> ColumnElement[str]:
    """A principal's role slug, for a query that outer-joins :func:`grouping`
    on ``subject = principals.name``. ``local`` reads as admin."""
    return case(
        (principals.c.id == LOCAL_PRINCIPAL_ID, literal(role_slug("admin"))),
        else_=grouping().c.role,
    )


def lock_roles(tx: Connection) -> None:
    """Take :data:`ROLES_LOCK_KEY` until ``tx`` ends."""
    tx.execute(select(func.pg_advisory_xact_lock(ROLES_LOCK_KEY)))


def assigned_role(conn: Connection, subject: str) -> str | None:
    """The role ``subject`` holds in the store now, read on ``conn``; ``None``
    for none. Inside the roles lock no role write is pending, so the read is
    current. Two assignments raise (fail closed)."""
    table = grouping()
    return role_name(
        conn.execute(
            select(table.c.role).where(table.c.subject == subject)
        ).scalar_one_or_none()
    )


def role_users(conn: Connection) -> dict[str, list[str]]:
    """The principals holding each role, by role name, names sorted."""
    table = grouping()
    rows = conn.execute(
        select(table.c.role, principals.c.name)
        .join(principals, principals.c.name == table.c.subject)
        .order_by(principals.c.name)
    )
    users: dict[str, list[str]] = {}
    for slug, name in rows:
        if (role := role_name(slug)) is not None:
            users.setdefault(role, []).append(name)
    return users


def role_meta() -> dict[str, dict[str, Any]]:
    """The roles that exist, by name: each ``role:`` slug with a metadata row
    in the store (its name, description and default flag), in one read. An
    assignment to a role that was never defined does not make one."""
    return {
        name: row
        for row in get_postgres_db().list_authz_role_meta()
        if (name := role_name(row["slug"])) is not None
    }


def ordered(names: Iterable[str]) -> list[str]:
    """The built-in roles in template order (``admin``, ``member``,
    ``scheduler``), then the other roles by name."""
    builtin = {name: i for i, name in enumerate(TEMPLATES)}
    return sorted(names, key=lambda name: (builtin.get(name, len(builtin)), name))


def role_scopes(name: str | None) -> list[str]:
    """Role ``name``'s scopes, sorted; ``[]`` for no role or a missing one."""
    if name is None:
        return []
    return sorted(role_store().get_role_scopes(role_slug(name)))


def role_exists(name: str) -> bool:
    return role_store().get_role(role_slug(name)) is not None


def role_not_found(name: str) -> ApiError:
    return ApiError(
        404,
        "role_not_found",
        f"No role '{name}'. List roles with `ixora roles list`.",
    )


def no_role(name: str) -> ApiError:
    """The refusal for person ``name``, who holds no role."""
    return ApiError(
        403,
        "no_role",
        f"{name} holds no role. An admin sets one: `ixora users role {name} <role>`.",
    )


def meet(a: Sequence[str], b: Sequence[str]) -> list[str]:
    """The scopes both ``a`` and ``b`` grant, each in its narrower form."""
    return sorted({s for s in a if holds(b, s)} | {s for s in b if holds(a, s)})


def missing(held: Sequence[str], wanted: Sequence[str]) -> list[str]:
    """The scopes of ``wanted`` that ``held`` does not grant.

    A wanted scope that ``held`` lists verbatim and that grants itself
    (:func:`_grants_itself`) is granted without asking agno, whose check
    parses every held scope again for each wanted one: 2 ms for the member
    role against itself, on every service-account request. agno's check only
    adds grants as held scopes are added, so a scope held verbatim is granted
    exactly when it grants itself. Every other scope goes through
    :func:`auth.scopes.holds`."""
    verbatim = set(held)
    return [
        s
        for s in wanted
        if not (s in verbatim and _grants_itself(s)) and not holds(held, s)
    ]


def _grants_itself(scope: str) -> bool:
    """Whether agno grants ``scope`` to a caller holding only ``scope``: the
    admin scope, or two or three parts, none empty. agno parses one part, or
    four or more, as an unknown scope that matches nothing; a scope with an
    empty part (``:agents:read``) is left to agno."""
    parts = scope.split(":")
    return scope == ADMIN_SCOPE or (len(parts) in (2, 3) and all(parts))


def validate_scopes(scopes: Sequence[str]) -> list[str]:
    """``scopes`` deduplicated, sorted and in the store's spelling
    (``agents:*:run`` is ``agents:run``), or a 400.

    A scope is a cell of the scope matrix (:func:`auth.scopes.catalog_cells`),
    or ``<agents|teams|workflows>:<id>:<action>`` whose two-part form is one.
    No scope of :data:`ADMIN_ONLY_SCOPES`, and at least one scope.
    """
    cells = catalog_cells()
    valid: set[str] = set()
    unknown: list[str] = []
    reserved: list[str] = []
    for scope in scopes:
        if scope in ADMIN_ONLY_SCOPES:
            reserved.append(scope)
            continue
        parts = scope.split(":")
        if len(parts) == 3 and parts[0] in _PER_RESOURCE and parts[1] == "*":
            parts = [parts[0], parts[2]]
        if len(parts) == 2 and ":".join(parts) in cells:
            valid.add(":".join(parts))
        elif (
            len(parts) == 3
            and parts[0] in _PER_RESOURCE
            and parts[1]
            and not any(char.isspace() for char in parts[1])
            and f"{parts[0]}:{parts[2]}" in cells
        ):
            valid.add(scope)
        else:
            unknown.append(scope)
    if unknown:
        raise ApiError(
            400,
            "invalid_scope",
            f"Unknown scope(s): {', '.join(unknown)}. List the scopes with "
            "`ixora roles scopes`.",
        )
    if reserved:
        raise ApiError(
            400,
            "scope_reserved",
            f"{', '.join(reserved)} belong to the admin role only: agent_os:admin, "
            "users:write, users:delete, config:write, vault:write and vault:delete "
            "cannot be put in a role.",
        )
    if not valid:
        raise ApiError(400, "invalid_scope", "A role needs at least one scope.")
    return sorted(valid)


# ---------------------------------------------------------------------------
# Shipped templates
# ---------------------------------------------------------------------------

# The member role as shipped in template version 1. It covers agno's default
# service-account scopes, and holds no scope of ADMIN_ONLY_SCOPES.
MEMBER_V1: tuple[str, ...] = (
    "config:read",
    "agents:read",
    "agents:run",
    # Archive: the handler allows only the agent's owner or an admin.
    "agents:delete",
    "teams:read",
    "teams:run",
    "workflows:read",
    "workflows:run",
    "sessions:read",
    "sessions:write",
    "sessions:delete",
    "memories:read",
    "memories:write",
    "memories:delete",
    "schedules:read",
    "schedules:write",
    "schedules:delete",
    "approvals:read",
    "approvals:write",
    "traces:read",
    "components:read",
    "components:write",
    "components:delete",
    # agno's user isolation keeps each of these to the caller's own rows;
    # shared (unowned) knowledge and learnings stay admin-only to change.
    "knowledge:read",
    "knowledge:write",
    "knowledge:delete",
    "learnings:read",
    "learnings:write",
    "learnings:delete",
    "evals:read",
    "evals:write",
    "evals:delete",
    "metrics:read",
    "service_accounts:read",
    "service_accounts:write",
    "service_accounts:delete",
    "connections:read",
    "connections:write",
    "connections:delete",
    "connections:run",
    "skills:read",
    "skills:write",
    "skills:delete",
    "toolkits:read",
    "toolkits:write",
    "toolkits:delete",
)


# Template version 2: read-only Company OS. Company records are instance-wide
# (agno ignores user isolation for them), and tasks:write alone is enough to
# accept and start agent work, so in version 2 every write and delete stayed
# with admins and custom roles. ``goals`` was ``products`` until agno 3.3
# renamed the resource; here and in version 3 the name follows agno, the one
# edit of a shipped tuple: it is the same stored permission, and agno reads a
# stored ``products`` scope back as ``goals``.
MEMBER_V2: tuple[str, ...] = (
    "company:read",
    "goals:read",
    "sources:read",
    "routines:read",
    "projects:read",
    "tasks:read",
    "wiki:read",
    "decisions:read",
)


# Template version 3: members write Company records. app.company_access lets a
# member change only the records they own (an admin changes any), so the
# writes and deletes with an owner to check are safe to grant. company:write
# and decisions:write stay out: those records have no owner.
MEMBER_V3: tuple[str, ...] = (
    "goals:write",
    "goals:delete",
    "projects:write",
    "projects:delete",
    "tasks:write",
    "tasks:delete",
    "routines:write",
    "routines:delete",
    "sources:write",
    "sources:delete",
    "wiki:write",
)


# Template version 4: agno's built-in components (Ixora Assistant, Platform
# Builder, Mini Agent). Since agno 3.3 a scope for a whole type
# (``agents:run``) no longer reaches a built-in, so each is named: members
# keep chatting with Ixora Assistant, and their Routines and Tasks keep
# running on Mini Agent. The ids are agno's (``MANAGER_RESOURCES``);
# tests/unit/test_auth_roles.py pins the scopes they give.
MEMBER_V4: tuple[str, ...] = tuple(
    f"{resource.replace('/', ':')}:{action}"
    for resource in MANAGER_RESOURCES.values()
    for action in ("read", "run")
)


# Template version 5: Studio building. registry:read is what os.agno.com
# Studio's builder and Platform Builder's list tools (agno.tools.studio) need
# to list the registry's tools, models and knowledge bases; GET /registry
# shows class paths, model ids and provider names, never a URL or a key.
# metrics:write only refreshes the metrics members already read. The agents,
# teams and workflows write and delete scopes stay out: agno 3.3 serves no
# route they guard except ixora's PATCH /teams/{id}/model (teams:write),
# which swaps a shared team's model for every caller, an admin action.
MEMBER_V5: tuple[str, ...] = (
    "registry:read",
    "metrics:write",
)


# The scheduler role, version 1: agno's SCHEDULER scopes (``agno.os.authz``)
# plus read and run on Ixora Assistant, so a schedule on it keeps firing as it
# did when the scheduler used agno's internal token. agno refuses a schedule on
# Platform Builder ("Schedule Super Agent instead"), so the role does not name it.
# Only the scheduler's own service account holds it (auth.service_accounts);
# each firing is still limited to what the schedule's owner holds.
SCHEDULER_V1: tuple[str, ...] = (
    "agents:read",
    "agents:run",
    "teams:read",
    "teams:run",
    "workflows:read",
    "workflows:run",
    "agents:miniagent:read",
    "agents:miniagent:run",
    "teams:superagent:read",
    "teams:superagent:run",
    "schedules:read",
    "schedules:run",
    "goals:read",
    "projects:read",
    "projects:write",
    "tasks:read",
    "tasks:write",
    "wiki:read",
)

# The role of the scheduler's account. Nobody can be given it.
SCHEDULER_ROLE = "scheduler"


@dataclass(frozen=True)
class Template:
    """A shipped role. ``added[i]`` holds the scopes template version ``i + 1``
    added: to ship a scope, append a tuple; never edit an earlier one."""

    name: str
    description: str
    added: tuple[tuple[str, ...], ...]
    default: bool = False
    locked: bool = False

    @property
    def version(self) -> int:
        return len(self.added)

    @property
    def scopes(self) -> list[str]:
        return sorted({scope for added in self.added for scope in added})

    def additions(self, version: int, held: Sequence[str]) -> list[str]:
        """The scopes the versions after ``version`` add to a role that holds
        ``held``. A scope that names one component (``teams:superagent:run``)
        is added only while the role holds the scope for the whole type
        (``teams:run``): it gives back what that scope reached before agno
        3.3, and an admin who removed ``teams:run`` removed that reach too."""
        return sorted(
            scope
            for scope in {s for added in self.added[version:] for s in added}
            if scope.count(":") != 2 or holds(held, ":".join(scope.split(":")[::2]))
        )


TEMPLATES: dict[str, Template] = {
    "admin": Template(
        "admin",
        "Administers the instance: every scope.",
        ((ADMIN_SCOPE,),),
        locked=True,
    ),
    "member": Template(
        "member",
        "Builds and runs agents on their own connections.",
        (MEMBER_V1, MEMBER_V2, MEMBER_V3, MEMBER_V4, MEMBER_V5),
        default=True,
    ),
    SCHEDULER_ROLE: Template(
        SCHEDULER_ROLE,
        "Runs schedules and Routines for their owners. Held only by the "
        "scheduler's service account, scheduler-worker.",
        (SCHEDULER_V1,),
        locked=True,
    ),
}


def refuse_scheduler_role(role: str) -> None:
    """``409 role_reserved`` for the scheduler role: only the scheduler's own
    service account holds it, so no person and no minted account is given
    it."""
    if role == SCHEDULER_ROLE:
        raise ApiError(
            409,
            "role_reserved",
            f"The {SCHEDULER_ROLE} role belongs to the scheduler's own service "
            "account and cannot be given to a user or another service account.",
        )


def reconcile_templates(engine: Engine) -> None:
    """Bring the shipped roles into agno's role store, at boot.

    A template never applied creates its role (unless a role of that name
    already holds scopes: a boot that stopped between the two writes). A
    ``scheduler`` role that already holds other scopes than the template's
    was made by an admin before the name was reserved, and stops the boot
    with an error that names its holders. One
    applied at an earlier version adds only the scopes its later versions add
    (:meth:`Template.additions`), to a role that still exists: an admin's
    removals stick, and a deleted role stays deleted.
    ``ixora.role_templates`` records each version applied.
    Each role it changes logs one line at INFO.
    """
    store = role_store()
    with engine.begin() as tx:
        lock_roles(tx)
        applied: dict[str, int] = {
            row.role: row.version
            for row in tx.execute(
                select(role_templates.c.role, role_templates.c.version)
            )
        }
        for template in TEMPLATES.values():
            version = applied.get(template.name)
            if version == template.version:
                continue
            slug = role_slug(template.name)
            current = store.get_role_scopes(slug)
            if version is None:
                if (
                    template.name == SCHEDULER_ROLE
                    and current
                    and set(current) != set(template.scopes)
                ):
                    raise _scheduler_role_taken(tx, current)
                if not current:
                    grants: list[ScopeInput] = [*template.scopes]
                    store.set_role_scopes(
                        slug,
                        grants,
                        actor=BOOT,
                        name=template.name,
                        description=template.description,
                        is_default=True if template.default else None,
                    )
                    _log_applied(template, template.scopes)
            elif store.get_role(slug) is not None:
                new = set(template.additions(version, current))
                if missing(current, sorted(new)):
                    widened: list[ScopeInput] = [*sorted(set(current) | new)]
                    store.set_role_scopes(slug, widened, actor=BOOT)
                    _log_applied(template, sorted(new - set(current)))
            record_template(tx, template)


def _scheduler_role_taken(tx: Connection, current: Sequence[str]) -> RuntimeError:
    """The boot error for a ``scheduler`` role an admin made before this
    release reserved the name: its scopes differ from the template's, so the
    boot does not adopt it as the scheduler's role."""
    from auth.service_accounts import holders  # it imports this module

    users = role_users(tx).get(SCHEDULER_ROLE, [])
    accounts = holders(tx).get(SCHEDULER_ROLE, [])
    held = ", ".join(
        [f"user {name}" for name in users]
        + [f"service account {name}" for name in accounts]
    )
    return RuntimeError(
        f"A role named '{SCHEDULER_ROLE}' already exists with scopes "
        f"({', '.join(sorted(current))}) that differ from the built-in "
        f"{SCHEDULER_ROLE} role this release creates. It is held by "
        f"{held or 'no one'}. Start the previous release, move the holders to "
        f"another role, delete the role (`ixora roles delete {SCHEDULER_ROLE}`), "
        "then upgrade again."
    )


def _log_applied(template: Template, added: Sequence[str]) -> None:
    logger.info(
        "Role %s: applied template version %d, added %s",
        template.name,
        template.version,
        ", ".join(added),
    )


def record_template(tx: Connection, template: Template) -> None:
    """Record ``template``'s version as the one applied
    (``ixora.role_templates``)."""
    values = {"version": template.version, "applied_at": func.now()}
    tx.execute(
        insert(role_templates)
        .values(role=template.name, **values)
        .on_conflict_do_update(index_elements=[role_templates.c.role], set_=values)
    )
