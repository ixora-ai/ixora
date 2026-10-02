"""ixora's own SQL against agno's service-account (and schedule) tables.

agno stores service accounts in ``ai.agno_service_accounts``: times are epoch
seconds, ``scopes`` is JSONB, and ``user_id`` holds the owner's principal name.
agno's own reads of that table swallow database errors (a missing row and a
failed query look the same), so the owner check, the mint guard and the
cascades on disable and reset read it here instead: every function raises on a
database error, which callers turn into a refusal (fail closed).

A table that does not exist yet (nothing minted, nothing scheduled) has no rows.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from sqlalchemy import text
from sqlalchemy.engine import Connection

from auth.roles import grouping, role_name, role_slug
from db.session import get_postgres_db
from db.tables import LOCAL_PRINCIPAL_ID, SCHEMA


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


@dataclass(frozen=True)
class Account:
    """An unrevoked service account."""

    id: str
    name: str
    scopes: list[str]
    expires_at: int | None

    def active(self) -> bool:
        return self.expires_at is None or self.expires_at > time.time()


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


def unrevoked(conn: Connection, owner_name: str) -> list[Account]:
    """``owner_name``'s unrevoked accounts, expired ones included, by name."""
    table = _accounts_table(conn)
    if table is None:
        return []
    rows = conn.execute(
        text(
            f"SELECT id, name, scopes, expires_at FROM {table} "
            "WHERE user_id = :owner AND revoked_at IS NULL ORDER BY name"
        ),
        {"owner": owner_name},
    )
    return [Account(*row) for row in rows]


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


def revoke_owned(
    conn: Connection, owner_name: str, *, ids: Sequence[str] | None = None
) -> list[tuple[str, str]]:
    """Revoke ``owner_name``'s unrevoked accounts (only those in ``ids`` when
    given); returns each revoked account's ``(name, token_hash)``.

    The caller evicts each hash from agno's verifier cache
    (``app.state.service_account_verifier.invalidate``).
    """
    table = _accounts_table(conn)
    if table is None or (ids is not None and not ids):
        return []
    only = "" if ids is None else " AND id = ANY(:ids)"
    rows = conn.execute(
        text(
            f"UPDATE {table} SET revoked_at = :now "
            f"WHERE user_id = :owner AND revoked_at IS NULL{only} "
            "RETURNING name, token_hash"
        ),
        {"now": int(time.time()), "owner": owner_name, "ids": list(ids or [])},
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
