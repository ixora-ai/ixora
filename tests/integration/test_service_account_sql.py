"""ixora's SQL against agno's real service-account and schedule tables.

Rows are written through agno's own ``PostgresDb`` (the table is created by the
first mint, as in production), then read and revoked with ``auth.service_accounts``.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.db.schemas.scheduler import Schedule
from agno.db.schemas.service_accounts import ServiceAccount
from agno.os.service_accounts import generate_token
from sqlalchemy import insert, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import ProgrammingError

import auth.service_accounts as sa
from auth.principals import PrincipalService
from auth.roles import role_slug, role_store
from db.tables import service_account_roles


@pytest.fixture
def agno_db(bound_engine: Engine) -> Iterator[PostgresDb]:
    db = PostgresDb(db_engine=bound_engine)
    yield db
    with bound_engine.begin() as conn:
        for table in (db.service_accounts_table_name, db.schedules_table_name):
            if conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"),
                {"t": f"{db.db_schema}.{table}"},
            ).scalar_one():
                conn.execute(text(f"DELETE FROM {db.db_schema}.{table}"))


def mint(
    db: PostgresDb,
    name: str,
    owner: str | None,
    scopes: list[str] | None = None,
    *,
    expires_at: int | None = None,
) -> ServiceAccount:
    _, token_hash, prefix = generate_token()
    account = ServiceAccount(
        id=str(uuid4()),
        name=name,
        token_hash=token_hash,
        token_prefix=prefix,
        scopes=scopes or ["agents:run"],
        user_id=owner,
        created_by=owner,
        expires_at=expires_at,
    )
    db.create_service_account(account.to_dict())
    return account


def revoke(db: PostgresDb, account: ServiceAccount) -> None:
    db.update_service_account(account.id, revoked_at=int(time.time()))


def schedule(db: PostgresDb, owner: str) -> None:
    db.create_schedule(
        Schedule(
            id=str(uuid4()),
            name=f"nightly-{uuid4().hex[:6]}",
            cron_expr="0 2 * * *",
            endpoint="/agents/ibmi-sysadmin/runs",
            user_id=owner,
        ).to_dict()
    )


def test_absent_tables_have_no_rows(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = SimpleNamespace(
        db_schema="ai",
        service_accounts_table_name="agno_service_accounts_never_minted",
        schedules_table_name="agno_schedules_never_created",
    )
    monkeypatch.setattr(sa, "get_postgres_db", lambda: missing)

    with bound_engine.begin() as conn:
        assert sa.owner(conn, "ci") is None
        assert sa.held_by_other(conn, "ci", "bob") is False
        assert sa.unrevoked(conn, "bob") == []
        assert sa.active_counts(conn) == {}
        assert sa.revoke_owned(conn, "bob") == []
        assert sa.schedule_owners(conn, "bob") == []


def test_owner_joins_the_principal(bound_engine: Engine, agno_db: PostgresDb) -> None:
    PrincipalService(bound_engine).recover("bob", "member", hours=1)
    account = mint(
        agno_db,
        "ci-nightly",
        "bob",
        ["agents:read", "agents:run"],
        expires_at=int(time.time()) + 60,
    )
    mint(agno_db, "orphan", "nobody")

    with bound_engine.connect() as conn:
        row = sa.owner(conn, "ci-nightly")
        orphan = sa.owner(conn, "orphan")

    assert row is not None
    # The owner's role from agno's role store, and the account's stored scopes.
    assert (row.id, row.owner_name, row.role, row.disabled_at) == (
        account.id,
        "bob",
        "member",
        None,
    )
    assert (row.account_role, row.scopes) == (None, ["agents:read", "agents:run"])
    assert row.owner_id is not None
    assert not row.expired()
    assert orphan is not None
    assert (orphan.owner_id, orphan.owner_name, orphan.role) == (None, None, None)


def test_owner_reads_the_account_role_and_an_owner_with_none(
    bound_engine: Engine, agno_db: PostgresDb
) -> None:
    PrincipalService(bound_engine).recover("bob", "member", hours=1)
    account = mint(agno_db, "ci", "bob")
    with bound_engine.begin() as conn:
        conn.execute(
            insert(service_account_roles).values(account_id=account.id, role="member")
        )
    role_store().unassign("bob", role_slug("member"))

    with bound_engine.connect() as conn:
        row = sa.owner(conn, "ci")

    assert row is not None
    assert (row.owner_name, row.role, row.account_role) == ("bob", None, "member")


def test_a_revoked_row_is_no_owner_but_still_holds_the_name(
    bound_engine: Engine, agno_db: PostgresDb
) -> None:
    revoke(agno_db, mint(agno_db, "ci", "bob"))

    with bound_engine.connect() as conn:
        assert sa.owner(conn, "ci") is None
        assert sa.held_by_other(conn, "ci", "carol") is True
        assert sa.held_by_other(conn, "ci", "bob") is False
        assert sa.held_by_other(conn, "fresh", "carol") is False


def test_revoke_owned_returns_what_it_revoked(
    bound_engine: Engine, agno_db: PostgresDb
) -> None:
    keep = mint(agno_db, "reader", "bob", ["agents:read"])
    wide = mint(agno_db, "writer", "bob", ["agents:write"])
    carol = mint(agno_db, "carols", "carol")
    before = int(time.time())

    with bound_engine.begin() as conn:
        assert [a.name for a in sa.unrevoked(conn, "bob")] == ["reader", "writer"]
        assert sa.active_counts(conn) == {"bob": 2, "carol": 1}
        some = sa.revoke_owned(conn, "bob", ids=[wide.id])
        none = sa.revoke_owned(conn, "bob", ids=[])
    with bound_engine.begin() as conn:
        rest = sa.revoke_owned(conn, "bob")
        again = sa.revoke_owned(conn, "bob")

    assert some == [("writer", wide.token_hash)]
    assert none == []
    assert rest == [("reader", keep.token_hash)]
    assert again == []
    stored = agno_db.get_service_account(wide.id)
    assert stored is not None and stored["revoked_at"] >= before  # epoch seconds
    assert agno_db.get_service_account(carol.id)["revoked_at"] is None  # type: ignore[index]


def test_expired_accounts_are_not_counted(
    bound_engine: Engine, agno_db: PostgresDb
) -> None:
    mint(agno_db, "old", "bob", expires_at=int(time.time()) - 1)

    with bound_engine.connect() as conn:
        row = sa.owner(conn, "old")
        assert row is not None and row.expired()
        assert sa.active_counts(conn) == {}
        assert [a.name for a in sa.unrevoked(conn, "bob")] == ["old"]


def test_schedule_owners_cover_the_person_and_their_accounts(
    bound_engine: Engine, agno_db: PostgresDb
) -> None:
    revoke(agno_db, mint(agno_db, "ci-nightly", "bob"))
    mint(agno_db, "idle", "bob")
    schedule(agno_db, "bob")
    schedule(agno_db, "sa:ci-nightly")
    schedule(agno_db, "carol")

    with bound_engine.connect() as conn:
        assert sa.schedule_owners(conn, "bob") == ["bob", "sa:ci-nightly"]
        assert sa.schedule_owners(conn, "dave") == []


def test_a_database_error_raises(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A table that exists but does not answer the query must raise, never
    read as 'no rows'."""
    with bound_engine.begin() as conn:
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS ixora_sa_broken"))
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS ixora_sa_broken.agno_service_accounts "
                "(id text)"
            )
        )
    broken = SimpleNamespace(
        db_schema="ixora_sa_broken",
        service_accounts_table_name="agno_service_accounts",
        schedules_table_name="agno_schedules",
    )
    monkeypatch.setattr(sa, "get_postgres_db", lambda: broken)
    try:
        for call in (
            lambda c: sa.owner(c, "ci"),
            lambda c: sa.held_by_other(c, "ci", "bob"),
            lambda c: sa.revoke_owned(c, "bob"),
        ):
            with pytest.raises(ProgrammingError), bound_engine.connect() as conn:
                call(conn)
    finally:
        with bound_engine.begin() as conn:
            conn.execute(text("DROP SCHEMA ixora_sa_broken CASCADE"))
