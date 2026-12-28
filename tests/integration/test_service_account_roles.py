"""Service accounts that hold a role: ixora's SQL against agno's real table.

The mint insert, the listing, the active-account lookup, the holders count,
and :func:`auth.service_accounts.resync`: which accounts it selects, the
pending state it takes, clamping and widening, the hashes it returns for
eviction, the operator's ``python -m auth invite``, accounts minted before
roles, an owner with two roles, and the boot resync that heals a sync a crash
interrupted.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.db.schemas.service_accounts import ServiceAccount
from agno.os.service_accounts import generate_token
from sqlalchemy import insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

import auth.service_accounts as sa
from auth.principals import PrincipalService
from auth.roles import MEMBER_V1, TEMPLATES, grouping, role_slug, role_store
from auth.scopes import ADMIN_SCOPE
from db.migrate import ensure_authz_tables
from db.session import get_postgres_db
from db.tables import service_account_roles

OPS = ["agents:read", "agents:run", "connections:read"]
# The member role as shipped: every template version.
MEMBER = TEMPLATES["member"].scopes


@pytest.fixture
def agno_db(bound_engine: Engine) -> Iterator[PostgresDb]:
    db = PostgresDb(db_engine=bound_engine)
    yield db
    with bound_engine.begin() as conn:
        conn.execute(
            text(f"DELETE FROM {db.db_schema}.{db.service_accounts_table_name}")
        )


@pytest.fixture
def people(bound_engine: Engine) -> PrincipalService:
    """bob and carol (members), root (an admin), and role ``ops``."""
    service = PrincipalService(bound_engine)
    for name, role in (("bob", "member"), ("carol", "member"), ("root", "admin")):
        service.recover(name, role, hours=1)
    role_store().set_role_scopes(role_slug("ops"), [*OPS], name="ops")
    return service


def _account(
    name: str,
    owner: str | None,
    scopes: list[str],
    *,
    expires_at: int | None = None,
) -> ServiceAccount:
    _, token_hash, prefix = generate_token()
    return ServiceAccount(
        id=str(uuid4()),
        name=name,
        token_hash=token_hash,
        token_prefix=prefix,
        scopes=scopes,
        user_id=owner,
        created_by=owner,
        expires_at=expires_at,
    )


def _mint(
    engine: Engine, name: str, owner: str | None, role: str, scopes: list[str]
) -> ServiceAccount:
    account = _account(name, owner, scopes)
    with engine.begin() as tx:
        assert sa.insert_account(tx, account, role)
    return account


def _legacy(db: PostgresDb, name: str, owner: str, scopes: list[str]) -> ServiceAccount:
    """An account minted before roles: no role row."""
    account = _account(name, owner, scopes)
    db.create_service_account(account.to_dict())
    return account


def _stored(db: PostgresDb, account: ServiceAccount) -> list[str]:
    row = db.get_service_account(account.id)
    assert row is not None
    return list(row["scopes"])


def _resync(engine: Engine, **kwargs: object) -> list[tuple[str, str]]:
    with engine.begin() as tx:
        return sa.resync(tx, **kwargs)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Mint, listing, lookups
# --------------------------------------------------------------------------


def test_an_inserted_account_holds_its_role(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    account = _mint(bound_engine, "ci", "bob", "ops", OPS)

    stored = agno_db.get_service_account(account.id)
    assert stored is not None
    assert (stored["name"], stored["user_id"], stored["scopes"]) == ("ci", "bob", OPS)
    owner = people.service_account_owner("ci")
    assert owner is not None and owner.account_role == "ops"


def test_the_boot_creates_the_table_the_mint_inserts_into(
    bound_engine: Engine, people: PrincipalService
) -> None:
    """agno creates it in its lifespan, which a mounted app never runs."""
    table = (
        f"{get_postgres_db().db_schema}.{get_postgres_db().service_accounts_table_name}"
    )
    with bound_engine.begin() as conn:
        # agno's named tokens refer to it, once a boot has migrated the database.
        conn.execute(text(f"DROP TABLE {table} CASCADE"))
    try:
        with bound_engine.connect() as conn:
            assert sa._accounts_table(conn) is None

        ensure_authz_tables(PostgresDb(db_engine=bound_engine))

        _mint(bound_engine, "ci", "bob", "ops", OPS)
    finally:
        ensure_authz_tables(PostgresDb(db_engine=bound_engine))
        with bound_engine.begin() as conn:
            conn.execute(text(f"DELETE FROM {table}"))


def test_a_second_active_account_of_one_name_is_refused(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    _mint(bound_engine, "ci", "bob", "ops", OPS)

    with pytest.raises(IntegrityError), bound_engine.begin() as tx:
        sa.insert_account(tx, _account("ci", "bob", OPS), "ops")
    with bound_engine.connect() as conn:
        assert sa.name_in_use(conn, "ci")
        assert not sa.name_in_use(conn, "other")


def test_without_agnos_table_nothing_is_stored(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing = SimpleNamespace(
        db_schema="ai", service_accounts_table_name="agno_service_accounts_none"
    )
    monkeypatch.setattr(sa, "get_postgres_db", lambda: missing)

    with bound_engine.begin() as tx:
        assert sa.insert_account(tx, _account("ci", "bob", OPS), "ops") is False
        assert sa.listing(tx, owner=None, include_revoked=True) == []
        assert sa.active(tx, "ci") is None
        assert sa.holders(tx) == {}
        assert sa.name_in_use(tx, "ci") is False
        assert sa.drop_roles(tx, "bob") == 0
        assert sa.resync(tx) == []


def test_the_listing_scopes_orders_and_carries_the_role(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    _mint(bound_engine, "zeta", "bob", "ops", OPS)
    _mint(bound_engine, "alpha", "carol", "member", list(MEMBER_V1))
    _legacy(agno_db, "beta", "bob", ["agents:run"])
    gone = _mint(bound_engine, "old", "bob", "ops", OPS)
    agno_db.update_service_account(gone.id, revoked_at=int(time.time()))

    with bound_engine.connect() as conn:
        everyone = sa.listing(conn, owner=None, include_revoked=False)
        bobs = sa.listing(conn, owner="bob", include_revoked=True)

    assert [(r["user_id"], r["name"], r["account_role"]) for r in everyone] == [
        ("bob", "beta", None),
        ("bob", "zeta", "ops"),
        ("carol", "alpha", "member"),
    ]
    assert [r["name"] for r in bobs] == ["beta", "old", "zeta"]


def test_active_is_unrevoked_unexpired_and_optionally_owned(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    _mint(bound_engine, "ci", "bob", "ops", OPS)
    expired = _account("old", "bob", OPS, expires_at=int(time.time()) - 1)
    agno_db.create_service_account(expired.to_dict())

    with bound_engine.begin() as tx:
        mine = sa.active(tx, "ci", owner="bob")
        theirs = sa.active(tx, "ci", owner="carol")
        anyones = sa.active(tx, "ci")
        stale = sa.active(tx, "old")

    assert mine is not None and mine["account_role"] == "ops"
    assert theirs is None
    assert anyones is not None and anyones["id"] == mine["id"]
    assert stale is None


def test_holders_count_unrevoked_accounts_expired_ones_included(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    _mint(bound_engine, "ci", "bob", "ops", OPS)
    expired = _account("old", "bob", OPS, expires_at=int(time.time()) - 1)
    with bound_engine.begin() as tx:
        sa.insert_account(tx, expired, "ops")
    revoked = _mint(bound_engine, "gone", "carol", "ops", OPS)
    agno_db.update_service_account(revoked.id, revoked_at=int(time.time()))
    _legacy(agno_db, "legacy", "bob", ["agents:run"])

    with bound_engine.connect() as conn:
        assert sa.holders(conn) == {"ops": ["ci", "old"]}


def test_drop_roles_takes_every_account_the_owner_ever_had(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    revoked = _mint(bound_engine, "old", "bob", "ops", OPS)
    agno_db.update_service_account(revoked.id, revoked_at=int(time.time()))
    _mint(bound_engine, "ci", "bob", "ops", OPS)
    keep = _mint(bound_engine, "carols", "carol", "ops", OPS)

    with bound_engine.begin() as tx:
        assert sa.drop_roles(tx, "bob") == 2
    with bound_engine.connect() as conn:
        rows = conn.execute(select(service_account_roles.c.account_id)).scalars()
        assert list(rows) == [keep.id]


def test_set_account_role_binds_a_legacy_account(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    legacy = _legacy(agno_db, "legacy", "bob", ["agents:run", "metrics:read"])

    with bound_engine.begin() as tx:
        sa.set_account_role(tx, legacy.id, "ops", OPS)
    with bound_engine.begin() as tx:
        sa.set_account_role(tx, legacy.id, "member", ["agents:read"])

    assert _stored(agno_db, legacy) == ["agents:read"]
    owner = people.service_account_owner("legacy")
    assert owner is not None and owner.account_role == "member"


# --------------------------------------------------------------------------
# Resync
# --------------------------------------------------------------------------


def test_resync_selects_by_role_and_by_owner(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    """Each account is out of sync (stores one scope); only the selected ones
    are written."""
    by_role = _mint(bound_engine, "by-role", "carol", "ops", ["agents:run"])
    by_owner_role = _mint(bound_engine, "admins", "root", "member", ["agents:run"])
    bobs = _mint(bound_engine, "bobs", "bob", "member", ["agents:run"])

    ops = _resync(bound_engine, roles={"ops"})
    admin_owned = _resync(bound_engine, roles={"admin"})
    owned = _resync(bound_engine, owner="bob")

    assert ops == [("by-role", by_role.token_hash)]
    assert admin_owned == [("admins", by_owner_role.token_hash)]
    assert owned == [("bobs", bobs.token_hash)]
    assert _stored(agno_db, by_role) == OPS  # meet(ops, member) = ops
    assert _stored(agno_db, by_owner_role) == MEMBER
    assert _stored(agno_db, bobs) == MEMBER
    # In sync now: nothing to write.
    assert _resync(bound_engine) == []


def test_resync_takes_the_pending_role_scopes(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    ci = _mint(bound_engine, "ci", "bob", "ops", OPS)

    changed = _resync(
        bound_engine, roles={"ops"}, pending_scopes=("ops", ["agents:read"])
    )

    assert changed == [("ci", ci.token_hash)]
    assert _stored(agno_db, ci) == ["agents:read"]
    # The store still holds the old scopes: a resync without the pending
    # state widens the account back.
    assert _resync(bound_engine) == [("ci", ci.token_hash)]
    assert _stored(agno_db, ci) == OPS


def test_resync_takes_the_pending_owner_role_to_clamp_and_widen(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    deployer = _mint(bound_engine, "deployer", "root", "admin", [ADMIN_SCOPE])

    clamped = _resync(bound_engine, owner="root", pending_owner_role="member")
    assert clamped == [("deployer", deployer.token_hash)]
    assert _stored(agno_db, deployer) == MEMBER

    widened = _resync(bound_engine, owner="root", pending_owner_role="admin")
    assert widened == [("deployer", deployer.token_hash)]
    assert _stored(agno_db, deployer) == [ADMIN_SCOPE]


def test_the_operator_invite_resyncs_an_existing_owners_accounts(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    """``python -m auth invite`` on an owner who has accounts: their stored
    scopes follow the new role, narrowed and widened back."""
    role_store().set_role_scopes(role_slug("viewer"), ["agents:read"], name="viewer")
    ci = _mint(bound_engine, "ci", "bob", "ops", OPS)

    people.recover("bob", "viewer", hours=1)
    assert _stored(agno_db, ci) == ["agents:read"]  # meet(ops, viewer)

    people.recover("bob", "member", hours=1)
    assert _stored(agno_db, ci) == OPS  # meet(ops, member)


def test_resync_keeps_a_per_resource_scope_the_owner_covers(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    role_store().set_role_scopes(
        role_slug("portal"), ["agents:order-status:run"], name="portal"
    )
    portal = _mint(bound_engine, "portal", "bob", "portal", ["agents:run"])

    _resync(bound_engine)

    assert _stored(agno_db, portal) == ["agents:order-status:run"]


def test_resync_skips_revoked_and_legacy_accounts(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    revoked = _mint(bound_engine, "old", "bob", "ops", ["agents:run"])
    agno_db.update_service_account(revoked.id, revoked_at=int(time.time()))
    legacy = _legacy(agno_db, "legacy", "bob", ["agents:run", "metrics:read"])

    assert _resync(bound_engine) == []
    assert _stored(agno_db, revoked) == ["agents:run"]
    assert _stored(agno_db, legacy) == ["agents:run", "metrics:read"]


def test_an_owner_with_no_role_leaves_the_account_no_scopes(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    ci = _mint(bound_engine, "ci", "bob", "ops", OPS)
    role_store().unassign("bob", role_slug("member"))

    assert _resync(bound_engine) == [("ci", ci.token_hash)]
    assert _stored(agno_db, ci) == []


def test_an_owner_with_two_roles_leaves_the_account_no_scopes(
    bound_engine: Engine,
    agno_db: PostgresDb,
    people: PrincipalService,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ci = _mint(bound_engine, "ci", "bob", "ops", OPS)
    with bound_engine.begin() as conn:
        conn.execute(insert(grouping()).values(subject="bob", role=role_slug("admin")))

    with caplog.at_level(logging.ERROR, logger="auth.service_accounts"):
        changed = _resync(bound_engine, roles={"admin"})

    assert changed == [("ci", ci.token_hash)]
    assert _stored(agno_db, ci) == []
    assert "'bob' holds two roles" in caplog.text


def test_the_boot_resync_heals_an_interrupted_sync(
    bound_engine: Engine, agno_db: PostgresDb, people: PrincipalService
) -> None:
    """A role edit whose resync never ran (the process stopped between the
    store write and the commit): the next boot stores the meet, once."""
    ci = _mint(bound_engine, "ci", "bob", "ops", OPS)
    role_store().set_role_scopes(role_slug("ops"), ["agents:read"])

    assert sa.resync_service_accounts(bound_engine) == ["ci"]
    assert sa.resync_service_accounts(bound_engine) == []
    assert _stored(agno_db, ci) == ["agents:read"]
