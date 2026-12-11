"""ixora's own SQL against agno's service-account (and schedule) tables.

agno stores service accounts in ``ai.agno_service_accounts``: times are epoch
seconds, ``scopes`` is JSONB, and ``user_id`` holds the owner's principal name.
agno's own reads of that table swallow database errors (a missing row and a
failed query look the same), so the owner check, the mint, the listing and
the cascades on disable and reset read it here instead: every function raises
on a database error, which callers turn into a refusal (fail closed).

An account holds a role (``ixora.service_account_roles``, the role's name).
Its stored scopes are ``meet(account role, owner's role)``, kept in sync by
:func:`resync` on every role edit, owner role change and boot. agno refuses
scope updates through its own API, so the sync writes the column directly.
An account without a role row was minted before roles: it keeps its stored
scopes and never resyncs.

A table that does not exist yet (nothing minted, nothing scheduled) has no rows.

One account is the system's: ``scheduler-worker``, declared to agno as its
scheduler account (:func:`scheduler_account`) and created by agno at startup.
It has no owner and no row in ``ixora.service_account_roles``: agno decides
its requests on the live ``scheduler`` role. No route revokes, re-roles or
re-mints it.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any
from uuid import UUID

from agno.db.schemas.service_accounts import (
    SERVICE_ACCOUNT_PRINCIPAL_PREFIX,
    ServiceAccount,
)
from agno.os.authz import Role
from agno.os.authz import ServiceAccount as DeclaredAccount
from sqlalchemy import func, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine, Row

from app.errors import ApiError
from auth.roles import (
    SCHEDULER_ROLE,
    TEMPLATES,
    grouping,
    lock_roles,
    meet,
    role_name,
    role_scopes,
    role_slug,
)
from db.session import get_postgres_db
from db.tables import LOCAL_PRINCIPAL_ID, SCHEMA, service_account_roles

logger = logging.getLogger(__name__)

# The scheduler's own service account (agno's default name).
SCHEDULER_ACCOUNT = "scheduler-worker"


@cache
def scheduler_account() -> DeclaredAccount:
    """The scheduler's account as declared to agno
    (``Authorization(scheduler_service_account=...)``), holding the
    ``scheduler`` role. agno creates its row at startup with a fixed id and
    authorizes each scheduled request against the role as it is stored."""
    template = TEMPLATES[SCHEDULER_ROLE]
    return DeclaredAccount(
        SCHEDULER_ACCOUNT,
        Role(
            role_slug(SCHEDULER_ROLE),
            scopes=[*template.scopes],
            name=SCHEDULER_ROLE,
            description=template.description,
        ),
    )


def is_scheduler_account(account_id: object) -> bool:
    """Whether ``account_id`` is the id of the scheduler's account."""
    return account_id == scheduler_account()._id


def scheduler_account_refusal() -> ApiError:
    """``403 system_service_account``: no route mints, re-roles, rotates or
    revokes the scheduler's account."""
    return ApiError(
        403,
        "system_service_account",
        f"{SCHEDULER_ACCOUNT} is the scheduler's own service account: it "
        "cannot be minted, given another role, rotated or revoked.",
    )


@dataclass(frozen=True)
class Owner:
    """An unrevoked service account and the principal that owns it (all owner
    fields ``None`` when no principal has the account's ``user_id``).

    ``role`` is the owner's role (``None`` when they hold none),
    ``account_role`` the account's own (``None`` for an account minted before
    roles), and ``scopes`` the account's stored scopes.
    """

    id: str
    expires_at: int | None
    owner_id: UUID | None
    owner_name: str | None
    role: str | None
    disabled_at: datetime | None
    account_role: str | None
    scopes: list[str]

    def expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= time.time()


def _existing(conn: Connection, schema: str, table: str) -> str | None:
    """The quoted name of ``schema.table``, or ``None`` when it does not exist."""
    preparer = conn.dialect.identifier_preparer
    name = f"{preparer.quote_schema(schema)}.{preparer.quote(table)}"
    exists = conn.execute(
        text("SELECT to_regclass(:name) IS NOT NULL"), {"name": name}
    ).scalar_one()
    return name if exists else None


def _accounts_table(conn: Connection) -> str | None:
    db = get_postgres_db()
    return _existing(conn, db.db_schema, db.service_accounts_table_name)


def created_at(conn: Connection, name: str) -> int | None:
    """When account ``name`` was first minted (epoch seconds), revoked rows
    included: a rotation mints a new row under the name, and its schedules
    must keep firing. A name stays with its first owner (:func:`held_by_other`)
    and removing that owner deletes every row, so a freed name starts over."""
    table = _accounts_table(conn)
    if table is None:
        return None
    return conn.execute(
        text(f"SELECT MIN(created_at) FROM {table} WHERE name = :name"),
        {"name": name},
    ).scalar_one()


def owner(conn: Connection, name: str) -> Owner | None:
    """The unrevoked account ``name`` with its owner and both roles, in one
    query. An owner with two role assignments raises (fail closed)."""
    table = _accounts_table(conn)
    if table is None:
        return None
    assignments = conn.dialect.identifier_preparer.format_table(grouping())
    row = conn.execute(
        text(
            "SELECT sa.id, sa.expires_at, p.id AS owner_id, p.name AS owner_name, "
            f"CASE WHEN p.id = '{LOCAL_PRINCIPAL_ID}' THEN '{role_slug('admin')}' "
            "ELSE g.role END AS owner_role, p.disabled_at, r.role AS account_role, "
            f"sa.scopes FROM {table} sa "
            f"LEFT JOIN {SCHEMA}.principals p ON p.name = sa.user_id "
            f"LEFT JOIN {assignments} g ON g.subject = p.name "
            f"LEFT JOIN {SCHEMA}.service_account_roles r ON r.account_id = sa.id "
            "WHERE sa.name = :name AND sa.revoked_at IS NULL"
        ),
        {"name": name},
    ).one_or_none()
    if row is None:
        return None
    return Owner(
        row.id,
        row.expires_at,
        row.owner_id,
        row.owner_name,
        role_name(row.owner_role),
        row.disabled_at,
        row.account_role,
        list(row.scopes or []),
    )


def held_by_other(conn: Connection, name: str, owner_name: str) -> bool:
    """Whether any account named ``name``, revoked ones included, belongs to
    someone other than ``owner_name``: a name stays with its first owner."""
    table = _accounts_table(conn)
    if table is None:
        return False
    return bool(
        conn.execute(
            text(
                f"SELECT EXISTS (SELECT 1 FROM {table} WHERE name = :name "
                "AND user_id IS DISTINCT FROM :owner)"
            ),
            {"name": name, "owner": owner_name},
        ).scalar_one()
    )


def active_counts(conn: Connection) -> dict[str, int]:
    """The number of unrevoked, unexpired accounts per owner name."""
    table = _accounts_table(conn)
    if table is None:
        return {}
    rows = conn.execute(
        text(
            f"SELECT user_id, count(*) FROM {table} WHERE user_id IS NOT NULL "
            "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > :now) "
            "GROUP BY user_id"
        ),
        {"now": int(time.time())},
    )
    return {owner_name: count for owner_name, count in rows}


def revoke_owned(conn: Connection, owner_name: str) -> list[tuple[str, str]]:
    """Revoke ``owner_name``'s unrevoked accounts; returns each revoked
    account's ``(name, token_hash)``.

    The caller evicts each hash from agno's verifier cache
    (``app.state.service_account_verifier.invalidate``).
    """
    table = _accounts_table(conn)
    if table is None:
        return []
    rows = conn.execute(
        text(
            f"UPDATE {table} SET revoked_at = :now "
            "WHERE user_id = :owner AND revoked_at IS NULL "
            "RETURNING name, token_hash"
        ),
        {"now": int(time.time()), "owner": owner_name},
    )
    return sorted((name, token_hash) for name, token_hash in rows)


def schedule_owners(conn: Connection, owner_name: str) -> list[str]:
    """The owners, among ``owner_name`` and each ``sa:<name>`` of an account
    they ever owned, that own at least one schedule."""
    db = get_postgres_db()
    schedules = _existing(conn, db.db_schema, db.schedules_table_name)
    if schedules is None:
        return []
    candidates = [owner_name]
    accounts = _accounts_table(conn)
    if accounts is not None:
        candidates += [
            f"{SERVICE_ACCOUNT_PRINCIPAL_PREFIX}{name}"
            for (name,) in conn.execute(
                text(f"SELECT DISTINCT name FROM {accounts} WHERE user_id = :owner"),
                {"owner": owner_name},
            )
        ]
    rows = conn.execute(
        text(
            f"SELECT DISTINCT user_id FROM {schedules} "
            "WHERE user_id = ANY(:owners) ORDER BY user_id"
        ),
        {"owners": candidates},
    )
    return [user_id for (user_id,) in rows]


def holders(conn: Connection) -> dict[str, list[str]]:
    """The accounts holding each role, by role name, names sorted: unrevoked
    accounts (expired ones included) whose role row names it."""
    table = _accounts_table(conn)
    if table is None:
        return {}
    rows = conn.execute(
        text(
            f"SELECT r.role, sa.name FROM {SCHEMA}.service_account_roles r "
            f"JOIN {table} sa ON sa.id = r.account_id "
            "WHERE sa.revoked_at IS NULL ORDER BY sa.name"
        )
    )
    accounts: dict[str, list[str]] = {}
    for role, name in rows:
        accounts.setdefault(role, []).append(name)
    return accounts


def listing(
    conn: Connection, *, owner: str | None, include_revoked: bool
) -> list[dict[str, Any]]:
    """Accounts (``owner``'s only, when given; revoked ones only with
    ``include_revoked``), by owner then name, each row with its
    ``account_role`` (``None`` for an account minted before roles)."""
    table = _accounts_table(conn)
    if table is None:
        return []
    where = [
        *([] if include_revoked else ["sa.revoked_at IS NULL"]),
        *([] if owner is None else ["sa.user_id = :owner"]),
    ]
    clause = f"WHERE {' AND '.join(where)} " if where else ""
    rows = conn.execute(
        text(
            f"SELECT sa.*, r.role AS account_role FROM {table} sa "
            f"LEFT JOIN {SCHEMA}.service_account_roles r ON r.account_id = sa.id "
            f"{clause}ORDER BY sa.user_id, sa.name, sa.created_at"
        ),
        {"owner": owner},
    )
    return [dict(row._mapping) for row in rows]


def active(
    conn: Connection, name: str, *, owner: str | None = None
) -> dict[str, Any] | None:
    """The unrevoked, unexpired account ``name`` (only ``owner``'s, when
    given) with its ``account_role``, the account row locked."""
    table = _accounts_table(conn)
    if table is None:
        return None
    only = "" if owner is None else " AND sa.user_id = :owner"
    row = conn.execute(
        text(
            f"SELECT sa.*, r.role AS account_role FROM {table} sa "
            f"LEFT JOIN {SCHEMA}.service_account_roles r ON r.account_id = sa.id "
            "WHERE sa.name = :name AND sa.revoked_at IS NULL "
            f"AND (sa.expires_at IS NULL OR sa.expires_at > :now){only} "
            "FOR UPDATE OF sa"
        ),
        {"name": name, "owner": owner, "now": int(time.time())},
    ).one_or_none()
    return None if row is None else dict(row._mapping)


def name_in_use(conn: Connection, name: str) -> bool:
    """Whether an unrevoked account (expired ones included) is named ``name``."""
    table = _accounts_table(conn)
    if table is None:
        return False
    return bool(
        conn.execute(
            text(
                f"SELECT EXISTS (SELECT 1 FROM {table} "
                "WHERE name = :name AND revoked_at IS NULL)"
            ),
            {"name": name},
        ).scalar_one()
    )


def insert_account(conn: Connection, account: ServiceAccount, role: str) -> bool:
    """Store ``account`` holding ``role``; ``False`` when agno's table does
    not exist yet. A name already active raises ``IntegrityError``."""
    table = _accounts_table(conn)
    if table is None:
        return False
    conn.execute(
        text(
            f"INSERT INTO {table} (id, name, user_id, token_hash, token_prefix, "
            "scopes, created_at, expires_at, created_by) VALUES (:id, :name, "
            ":user_id, :token_hash, :token_prefix, CAST(:scopes AS jsonb), "
            ":created_at, :expires_at, :created_by)"
        ),
        {**account.to_dict(), "scopes": json.dumps(account.scopes)},
    )
    conn.execute(insert(service_account_roles).values(account_id=account.id, role=role))
    return True


def set_account_role(
    conn: Connection, account_id: str, role: str, scopes: list[str]
) -> None:
    """Give the existing account ``account_id`` role ``role`` and store
    ``scopes`` for it."""
    table = _accounts_table(conn)
    conn.execute(
        text(f"UPDATE {table} SET scopes = CAST(:scopes AS jsonb) WHERE id = :id"),
        {"scopes": json.dumps(scopes), "id": account_id},
    )
    values = {"role": role, "updated_at": func.now()}
    conn.execute(
        insert(service_account_roles)
        .values(account_id=account_id, **values)
        .on_conflict_do_update(
            index_elements=[service_account_roles.c.account_id], set_=values
        )
    )


def drop_roles(conn: Connection, owner_name: str) -> int:
    """Delete the role rows of every account ``owner_name`` ever owned;
    returns how many."""
    table = _accounts_table(conn)
    if table is None:
        return 0
    return conn.execute(
        text(
            f"DELETE FROM {SCHEMA}.service_account_roles WHERE account_id IN "
            f"(SELECT id FROM {table} WHERE user_id = :owner)"
        ),
        {"owner": owner_name},
    ).rowcount


def resync(
    tx: Connection,
    *,
    roles: Collection[str] | None = None,
    owner: str | None = None,
    pending_scopes: tuple[str, list[str]] | None = None,
    pending_owner_role: str | None = None,
) -> list[tuple[str, str]]:
    """Store ``meet(account role, owner's role)`` for each unrevoked account
    that holds a role; returns ``(name, token_hash)`` of each account whose
    stored scopes changed, for the caller to evict from agno's verifier cache
    after commit.

    With neither ``roles`` nor ``owner``, every such account; else those whose
    own role or owner's role is in ``roles``, and those ``owner`` owns. It
    runs in the caller's transaction, under the roles lock and before the
    store write, so it takes that write's outcome: ``pending_scopes`` is
    ``(role, its scopes after the write)``, and ``pending_owner_role`` the
    role ``owner`` holds after it. An account whose owner holds two roles
    (only a direct database edit makes one) gets no scopes.
    """
    table = _accounts_table(tx)
    if table is None:
        return []
    assignments = tx.dialect.identifier_preparer.format_table(grouping())
    rows = tx.execute(
        text(
            "SELECT sa.id, sa.name, sa.token_hash, sa.scopes, sa.user_id, "
            "r.role AS account_role, g.role AS owner_slug "
            f"FROM {table} sa "
            f"JOIN {SCHEMA}.service_account_roles r ON r.account_id = sa.id "
            f"LEFT JOIN {assignments} g ON g.subject = sa.user_id "
            "WHERE sa.revoked_at IS NULL FOR UPDATE OF sa"
        )
    ).all()
    accounts: dict[str, list[Row[Any]]] = {}
    for row in rows:
        accounts.setdefault(row.id, []).append(row)

    granted: dict[str, list[str]] = {}

    def scopes_of(role: str | None) -> list[str]:
        if role is None:
            return []
        if pending_scopes is not None and role == pending_scopes[0]:
            return pending_scopes[1]
        if role not in granted:
            granted[role] = role_scopes(role)
        return granted[role]

    changed: list[tuple[str, str]] = []
    for group in accounts.values():
        row = group[0]
        mine = owner is not None and row.user_id == owner
        owner_roles: set[str | None] = (
            {pending_owner_role}
            if mine and pending_owner_role is not None
            else {role_name(r.owner_slug) for r in group}
        )
        if (roles is not None or owner is not None) and not (
            mine
            or (roles is not None and ({row.account_role} | owner_roles) & set(roles))
        ):
            continue
        if len(owner_roles) > 1:
            logger.error(
                "Service account %r: its owner %r holds two roles; it keeps no scopes",
                row.name,
                row.user_id,
            )
            scopes: list[str] = []
        else:
            [owner_role] = owner_roles
            scopes = meet(scopes_of(row.account_role), scopes_of(owner_role))
        if sorted(set(row.scopes or [])) != scopes:
            tx.execute(
                text(
                    f"UPDATE {table} SET scopes = CAST(:scopes AS jsonb) WHERE id = :id"
                ),
                {"scopes": json.dumps(scopes), "id": row.id},
            )
            changed.append((row.name, row.token_hash))
    return sorted(changed)


def resync_service_accounts(engine: Engine) -> list[str]:
    """:func:`resync` every account that holds a role, at boot: heals a sync a
    crash interrupted and applies template additions. Returns the names of
    the accounts that changed."""
    with engine.begin() as tx:
        lock_roles(tx)
        changed = resync(tx)
    return [name for name, _ in changed]
