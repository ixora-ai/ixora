"""Principals, sign-in keys, one-time codes and the users routes, on Postgres.

The service: invites and their redemption, passwords, resets, login links, key
exchange and logout, the users list, role changes (in agno's role store) and
their guards, the disable cascade (against agno's real service-account and
schedule tables), the bootstrap key, and the operator's ``python -m auth
invite``. Then the whole stack end to end: the ``/auth`` routes, agno's
service-account routes and agno's learnings router behind agno's
AuthMiddleware (with ixora's roles) and ixora's caller middleware.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.db.postgres import PostgresDb
from agno.db.schemas.scheduler import Schedule
from agno.session.agent import AgentSession
from fastapi.testclient import TestClient
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import MultipleResultsFound

import auth.__main__ as auth_cli
import auth.principals as principals_module
import auth.service_accounts as sa_module
import config
from app.errors import ApiError
from auth.bootstrap import bootstrap_auth
from auth.principals import (
    LOCAL_PRINCIPAL,
    Principal,
    PrincipalService,
    generate_token,
    hash_token,
)
from auth.roles import grouping, role_slug, role_store
from db.tables import (
    agent_bindings,
    agent_sources,
    auth_audit,
    connections,
    one_time_codes,
    principals,
    sign_in_keys,
    vault_secrets,
)

PASSWORD = "correct horse battery"


@pytest.fixture
def service(bound_engine: Engine) -> PrincipalService:
    return PrincipalService(bound_engine)


@pytest.fixture
def agno_db(bound_engine: Engine) -> Iterator[PostgresDb]:
    db = PostgresDb(db_engine=bound_engine)
    yield db
    with bound_engine.begin() as conn:
        for table in (
            db.service_accounts_table_name,
            db.schedules_table_name,
            db.learnings_table_name,
        ):
            name = f"{db.db_schema}.{table}"
            if conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}
            ).scalar_one():
                conn.execute(text(f"DELETE FROM {name}"))


def _active(service: PrincipalService, name: str, role: str = "member") -> str:
    """``name`` invited and signed in with a password; returns the sign-in key."""
    code = service.recover(name, role, hours=1).code
    return service.redeem(code, PASSWORD, client="cli", label="laptop").key


def _signed_in(service: PrincipalService, key: str) -> Principal:
    """The person sign-in key ``key`` belongs to, as a request sees them."""
    holder = service.exchange(key)
    assert holder is not None
    person = service.get(holder.name)
    assert person is not None
    return Principal(
        person.id, person.name, person.role, person.is_admin, None, str(holder.key_id)
    )


def _audit(engine: Engine) -> list[tuple[str | None, str, str | None]]:
    """(actor, action, target) of every auth audit row, in order."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                auth_audit.c.actor, auth_audit.c.action, auth_audit.c.target
            ).order_by(auth_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


def _refusal(call: Callable[[], Any]) -> tuple[int, str]:
    with pytest.raises(ApiError) as exc:
        call()
    return exc.value.status_code, exc.value.error_id


def _count(engine: Engine, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return conn.execute(
            select(func.count()).select_from(table).where(*where)
        ).scalar_one()


def _role_of(engine: Engine, name: str) -> list[str]:
    """``name``'s assignments in agno's role store."""
    table = grouping()
    with engine.connect() as conn:
        return list(conn.scalars(select(table.c.role).where(table.c.subject == name)))


def _changes(engine: Engine, action: str) -> list[tuple[str | None, str, str]]:
    """(actor, target, after) of agno's change-trail rows for ``action``."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT actor, target, after FROM ai.agno_authz_audit "
                "WHERE action = :action ORDER BY created_at, event_id"
            ),
            {"action": action},
        ).all()
    return [tuple(row) for row in rows]


def _expire_codes(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(one_time_codes).values(
                expires_at=datetime.now(UTC) - timedelta(seconds=1)
            )
        )


def _mint(db: PostgresDb, name: str, owner: str, scopes: list[str]) -> str:
    from agno.db.schemas.service_accounts import ServiceAccount
    from agno.os.service_accounts import generate_token as agno_token

    token, token_hash, prefix = agno_token()
    db.create_service_account(
        ServiceAccount(
            id=str(uuid4()),
            name=name,
            token_hash=token_hash,
            token_prefix=prefix,
            scopes=scopes,
            user_id=owner,
            created_by=owner,
        ).to_dict()
    )
    return token_hash


# --------------------------------------------------------------------------
# Invites, passwords, codes
# --------------------------------------------------------------------------


def test_an_invite_is_redeemed_once_with_a_password(
    service: PrincipalService, bound_engine: Engine
) -> None:
    invited = service.invite("bob", "member", hours=72, created_by=None)
    assert invited.code.startswith("ixc_") and invited.purpose == "invite"
    assert service.list_users()[-1].status == "invited"

    # Without a password the code is refused and stays usable.
    status, error_id = _refusal(
        lambda: service.redeem(invited.code, None, client="cli", label="x")
    )
    assert (status, error_id) == (400, "password_required")
    assert _refusal(
        lambda: service.redeem(invited.code, "short", client="cli", label="x")
    ) == (400, "weak_password")

    signed = service.redeem(invited.code, PASSWORD, client="cli", label="bob-thinkpad")

    assert (signed.name, signed.role) == ("bob", "member")
    assert signed.key.startswith("ixp_")
    assert signed.key_expires_at is not None
    assert (
        timedelta(days=89)
        < signed.key_expires_at - datetime.now(UTC)
        <= timedelta(days=90)
    )
    [bob] = [u for u in service.list_users() if u.name == "bob"]
    assert bob.status == "active" and bob.activated_at is not None
    assert _refusal(
        lambda: service.redeem(invited.code, PASSWORD, client="cli", label="x")
    ) == (400, "invalid_code")
    # Only hashes are stored.
    with bound_engine.connect() as conn:
        dump = (
            conn.execute(
                text(
                    "SELECT string_agg(k::text, ' ') FROM ixora.sign_in_keys k "
                    "UNION ALL SELECT string_agg(c::text, ' ') FROM ixora.one_time_codes c"
                )
            )
            .scalars()
            .all()
        )
    assert signed.key not in " ".join(dump) and invited.code not in " ".join(dump)


def test_invite_refusals(service: PrincipalService) -> None:
    service.invite("bob", "member", hours=1, created_by=None)

    assert _refusal(
        lambda: service.invite("bob", "admin", hours=1, created_by=None)
    ) == (
        409,
        "user_exists",
    )
    with pytest.raises(ValueError):
        service.invite("local", "member", hours=1, created_by=None)


def test_expired_and_malformed_codes_are_invalid(
    service: PrincipalService, bound_engine: Engine
) -> None:
    code = service.invite("bob", "member", hours=1, created_by=None).code
    _expire_codes(bound_engine)

    for candidate in (code, generate_token("ixc_"), "ixc_typo", generate_token("ixp_")):
        assert _refusal(
            lambda c=candidate: service.redeem(c, PASSWORD, client="cli", label="x")
        ) == (400, "invalid_code")


def test_password_login(service: PrincipalService) -> None:
    _active(service, "bob")
    service.invite("carol", "member", hours=1, created_by=None)

    signed = service.login("bob", PASSWORD, client="browser", label="browser")

    assert signed.key_expires_at is not None
    assert signed.key_expires_at - datetime.now(UTC) <= timedelta(days=7)
    for name, password in [
        ("bob", "wrong password!"),
        ("nobody", PASSWORD),
        ("carol", PASSWORD),
    ]:
        assert _refusal(
            lambda n=name, p=password: service.login(n, p, client="cli", label="x")
        ) == (401, "invalid_credentials")


def test_sign_ins_are_audited(service: PrincipalService, bound_engine: Engine) -> None:
    _active(service, "bob")
    _refusal(lambda: service.login("bob", "wrong password!", client="cli", label="x"))
    service.login("bob", PASSWORD, client="cli", label="x")

    assert _audit(bound_engine) == [
        ("container-exec", "invite.issue", "bob"),
        ("bob", "invite.redeem", "bob"),
        (None, "sign_in.failed", "bob"),
        ("bob", "sign_in", "bob"),
    ]


def test_owner_since_is_when_the_person_or_account_was_created(
    service: PrincipalService, agno_db: PostgresDb, bound_engine: Engine
) -> None:
    """The creation time a schedule is checked against (F29): a person's row,
    or the account's own first mint (not its owner's), in whole seconds."""
    _active(service, "bob")
    with bound_engine.connect() as conn:
        created = conn.execute(
            select(principals.c.created_at).where(principals.c.name == "bob")
        ).scalar_one()
    _mint(agno_db, "ci", "bob", ["agents:run"])

    assert service.owner_since("bob") == int(created.timestamp())
    minted = service.owner_since("sa:ci")
    assert minted is not None and abs(minted - time.time()) < 60
    assert service.owner_since("nobody") is None
    assert service.owner_since("sa:nobody") is None


async def test_a_rotated_accounts_schedule_still_fires(
    service: PrincipalService,
    agno_db: PostgresDb,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rotating an account (revoke, then mint the same name) keeps its older
    schedules firing, and re-enabling a person keeps theirs (F29)."""
    from agno.db.schemas.service_accounts import ServiceAccount
    from agno.scheduler.executor import ScheduleExecutor

    import app._schedule_owner  # noqa: F401  (the patch)

    _active(service, "bob")
    first = int(time.time()) - 600
    table = f"{agno_db.db_schema}.{agno_db.service_accounts_table_name}"
    for i, minted in enumerate((first, first + 300)):  # mint, then rotate
        if i:
            with bound_engine.begin() as conn:
                conn.execute(
                    text(f"UPDATE {table} SET revoked_at = :t WHERE name = 'ci'"),
                    {"t": minted},
                )
        agno_db.create_service_account(
            ServiceAccount(
                id=str(uuid4()),
                name="ci",
                token_hash=f"hash-{i}",
                token_prefix="agno_pat_x",
                scopes=["agents:run"],
                user_id="bob",
                created_by="bob",
                created_at=minted,
            ).to_dict()
        )
    bob_since = service.owner_since("bob")
    service.disable("bob")
    service.enable("bob")

    assert service.owner_since("sa:ci") == first
    assert service.owner_since("bob") == bob_since

    monkeypatch.setattr(principals_module, "get_principal_service", lambda: service)
    runner = ScheduleExecutor("http://127.0.0.1:1", "internal")
    fired: list[str | None] = []

    async def request(*args: Any) -> dict[str, Any]:
        fired.append(args[2])
        return {"status": "success"}

    monkeypatch.setattr(runner, "_simple_request", request)
    for owner, created in (("sa:ci", first + 60), ("bob", bob_since or 0)):
        await runner._call_endpoint(
            Schedule(
                id=f"s-{owner}",
                name="s",
                cron_expr="* * * * *",
                endpoint="/connections",
                method="POST",
                user_id=owner,
                created_at=created,
            )
        )
    assert fired == ["http://127.0.0.1:1/connections"] * 2


def test_a_reset_replaces_the_password_and_every_sign_in_key(
    service: PrincipalService, agno_db: PostgresDb
) -> None:
    old_key = _active(service, "bob")
    ci = _mint(agno_db, "ci", "bob", ["agents:run"])
    first = service.reset("bob", hours=None, created_by=None)
    second = service.reset("bob", hours=2, created_by=None)
    assert first.purpose == second.purpose == "reset"
    assert second.expires_at - datetime.now(UTC) <= timedelta(hours=2)

    # Issuing the second voided the first.
    assert _refusal(
        lambda: service.redeem(first.code, "a new password!", client="cli", label="x")
    ) == (400, "invalid_code")
    signed = service.redeem(second.code, "a new password!", client="cli", label="x")

    assert signed.revoked == [("ci", ci)]  # and its service accounts
    assert service.service_account_owner("ci") is None
    assert service.exchange(old_key) is None
    assert _refusal(lambda: service.login("bob", PASSWORD, client="cli", label="x"))[
        1
    ] == ("invalid_credentials")
    service.login("bob", "a new password!", client="cli", label="x")


def test_a_reset_before_activation_is_an_invite(service: PrincipalService) -> None:
    service.invite("bob", "member", hours=1, created_by=None)

    again = service.reset("bob", hours=None, created_by=None)

    assert again.purpose == "invite"
    assert (
        timedelta(hours=71)
        < again.expires_at - datetime.now(UTC)
        <= timedelta(hours=72)
    )
    assert _refusal(lambda: service.reset("nobody", hours=None, created_by=None)) == (
        404,
        "user_not_found",
    )


def test_a_login_link_needs_no_password_and_lasts_a_minute(
    service: PrincipalService, bound_engine: Engine
) -> None:
    bob = _signed_in(service, _active(service, "bob"))

    link = service.login_link(bob)
    assert link.expires_at - datetime.now(UTC) <= timedelta(seconds=60)
    signed = service.redeem(link.code, None, client="browser", label="browser")
    assert signed.name == "bob"

    stale = service.login_link(bob)
    _expire_codes(bound_engine)
    assert _refusal(
        lambda: service.redeem(stale.code, None, client="browser", label="x")
    ) == (400, "invalid_code")


def test_a_login_links_key_never_outlives_its_parent(
    service: PrincipalService, bound_engine: Engine
) -> None:
    parent = _active(service, "bob")
    bob = _signed_in(service, parent)
    soon = datetime.now(UTC) + timedelta(hours=1)
    with bound_engine.begin() as conn:
        conn.execute(
            update(sign_in_keys)
            .where(sign_in_keys.c.id == UUID(bob.credential_id))
            .values(expires_at=soon)
        )

    child = service.redeem(
        service.login_link(bob).code, None, client="browser", label="browser"
    )
    assert child.key_expires_at == soon  # not the browser key's 7 days
    # A link from the child hangs off the same parent: one level deep.
    grandchild = service.redeem(
        service.login_link(_signed_in(service, child.key)).code,
        None,
        client="browser",
        label="browser",
    )
    unused = service.login_link(bob)

    service.logout(parent)

    assert service.exchange(child.key) is None
    assert service.exchange(grandchild.key) is None
    assert service.session("bob", str(child.key_id)) is None
    assert _refusal(
        lambda: service.redeem(unused.code, None, client="browser", label="x")
    ) == (400, "invalid_code")


def test_exchange_logout_and_session(
    service: PrincipalService, bound_engine: Engine
) -> None:
    key = _active(service, "bob")

    holder = service.exchange(key)
    assert holder is not None and (holder.name, holder.role) == ("bob", "member")
    first = _last_used(bound_engine, holder.key_id)
    service.exchange(key)
    assert _last_used(bound_engine, holder.key_id) == first  # at most every 5 min
    assert service.session("bob", str(holder.key_id)) is not None
    assert service.session("carol", str(holder.key_id)) is None
    assert service.session("bob", "not-a-uuid") is None

    service.logout(key)
    service.logout(key)
    service.logout("ixp_unknown")

    assert service.exchange(key) is None
    assert service.session("bob", str(holder.key_id)) is None
    assert _audit(bound_engine)[-1] == (None, "token.refused", "bob")


def _last_used(engine: Engine, key_id: UUID) -> datetime:
    with engine.connect() as conn:
        return conn.execute(
            select(sign_in_keys.c.last_used_at).where(sign_in_keys.c.id == key_id)
        ).scalar_one()


# --------------------------------------------------------------------------
# Users: list, role, disable, enable
# --------------------------------------------------------------------------


def test_the_users_list(service: PrincipalService, agno_db: PostgresDb) -> None:
    service.ensure_local_principal()
    _active(service, "admin", "admin")  # signing in counts as the key's use
    admin_id = service.get("admin").id  # type: ignore[union-attr]
    service.invite("bob", "member", hours=1, created_by=admin_id)
    _mint(agno_db, "deploy", "admin", ["agents:run"])

    users = {u.name: u for u in service.list_users()}

    assert set(users) == {"admin", "bob"}  # never the local principal
    assert (users["admin"].status, users["admin"].service_accounts) == ("active", 1)
    assert users["admin"].last_sign_in_at is not None
    assert (users["bob"].status, users["bob"].invited_by) == ("invited", "admin")


def test_a_role_change_writes_the_store_and_revokes_nothing(
    service: PrincipalService, agno_db: PostgresDb, bound_engine: Engine
) -> None:
    _active(service, "admin", "admin")
    _active(service, "carol", "admin")
    _mint(agno_db, "deploy-bot", "carol", ["agents:write"])

    change = service.set_role("carol", "member", actor="admin")

    assert (change.user.name, change.user.role, change.resynced) == (
        "carol",
        "member",
        [],
    )
    assert _role_of(bound_engine, "carol") == [role_slug("member")]
    assert service.service_account_owner("deploy-bot") is not None  # not revoked
    assert ("admin", "carol", '["role:member"]') in _changes(
        bound_engine, "user.assigned"
    )
    assert _refusal(lambda: service.set_role("carol", "ops")) == (404, "role_not_found")
    assert _refusal(lambda: service.set_role("nobody", "member")) == (
        404,
        "user_not_found",
    )
    assert _refusal(lambda: service.set_role("admin", "member")) == (409, "last_admin")
    assert service.set_role("carol", "admin").user.role == "admin"


def test_disable_cascades(
    service: PrincipalService, bound_engine: Engine, agno_db: PostgresDb
) -> None:
    _active(service, "admin", "admin")
    bob_key = _active(service, "bob")
    service.login("bob", PASSWORD, client="browser", label="browser")
    pending = service.reset("bob", hours=1, created_by=None)
    token_hash = _mint(agno_db, "ci-nightly", "bob", ["agents:run"])
    bob = service.get("bob")
    assert bob is not None
    connection_id = _connection(bound_engine, bob.id, "prod-ro")
    _connection(bound_engine, bob.id, "dev")
    with bound_engine.begin() as conn:
        conn.execute(
            insert(agent_bindings).values(
                agent_id="ibmi-sysadmin", slot="default", connection_id=connection_id
            )
        )
    for owner in ("bob", "sa:ci-nightly", "carol"):
        agno_db.create_schedule(
            Schedule(
                id=str(uuid4()),
                name=f"s-{owner}",
                cron_expr="0 2 * * *",
                endpoint="/agents/ibmi-sysadmin/runs",
                user_id=owner,
            ).to_dict()
        )

    done = service.disable("bob")

    assert done.user.status == "disabled"
    assert done.revoked_sign_in_keys == 2
    assert done.revoked == [("ci-nightly", token_hash)]
    assert [(b.agent_id, b.slot, b.connection) for b in done.bindings] == [
        ("ibmi-sysadmin", "default", "prod-ro")
    ]
    assert done.connections == ["dev", "prod-ro"]
    assert done.schedule_owners == ["bob", "sa:ci-nightly"]
    assert service.exchange(bob_key) is None
    assert service.get("bob") is None
    assert _refusal(
        lambda: service.redeem(pending.code, "a new password!", client="cli", label="x")
    ) == (400, "invalid_code")
    assert _refusal(lambda: service.login("bob", PASSWORD, client="cli", label="x"))[
        1
    ] == ("invalid_credentials")

    again = service.disable("bob")  # idempotent
    assert (again.revoked_sign_in_keys, again.revoked) == (0, [])
    assert _refusal(lambda: service.reset("bob", hours=None, created_by=None)) == (
        409,
        "user_disabled",
    )

    # Enabling restores the account, not its credentials.
    assert service.enable("bob").status == "active"
    assert service.exchange(bob_key) is None
    assert service.reset("bob", hours=None, created_by=None).purpose == "reset"


def test_disable_names_the_agents_whose_toolbox_sources_hold_their_connections(
    service: PrincipalService, bound_engine: Engine
) -> None:
    """The caller stops those agents' Toolbox processes. An ibmi source has
    no process, and an instance connection outlives the admin who added it."""
    _active(service, "admin", "admin")
    _active(service, "bob")
    bob = service.get("bob")
    assert bob is not None
    hr = _connection(bound_engine, bob.id, "hr.main")
    with bound_engine.begin() as tx:
        held = {"hr": hr}
        for agent, scope in (("sales", "personal"), ("crm", "instance")):
            held[agent] = uuid4()
            tx.execute(
                insert(connections).values(
                    id=held[agent],
                    type="postgres",
                    scope=scope,
                    owner_id=bob.id,
                    name=f"{agent}.main",
                )
            )
        for agent, connection_id in held.items():
            tx.execute(
                insert(agent_sources).values(
                    agent_id=agent,
                    source="main",
                    type="ibmi" if agent == "hr" else "postgres",
                    connection_id=connection_id,
                )
            )

    assert service.disable("bob").toolbox_agents == ["sales"]


def test_re_enabling_restores_no_password(service: PrincipalService) -> None:
    """The old password stays dead after enable, until a reset code sets a
    new one: whoever knew it (a leaver, a thief) cannot sign in meanwhile."""
    _active(service, "admin", "admin")
    _active(service, "bob")
    _active(service, "carol")
    service.disable("bob")

    assert service.enable("bob").status == "active"
    service.enable("carol")  # never disabled: her password stays

    assert _refusal(
        lambda: service.login("bob", PASSWORD, client="cli", label="x")
    ) == (
        401,
        "invalid_credentials",
    )
    service.login("carol", PASSWORD, client="cli", label="x")
    reset = service.reset("bob", hours=None, created_by=None)
    assert reset.purpose == "reset"
    service.redeem(reset.code, "a new password!", client="cli", label="x")
    service.login("bob", "a new password!", client="cli", label="x")


def test_the_operator_invite_restores_no_password_to_a_disabled_user(
    service: PrincipalService,
) -> None:
    _active(service, "admin", "admin")
    _active(service, "bob")
    _active(service, "carol")
    service.disable("bob")

    code = service.recover("bob", "member", hours=1).code
    service.recover("carol", "member", hours=1)  # enabled: her password stays

    assert _refusal(
        lambda: service.login("bob", PASSWORD, client="cli", label="x")
    ) == (
        401,
        "invalid_credentials",
    )
    service.login("carol", PASSWORD, client="cli", label="x")
    service.redeem(code, "a new password!", client="cli", label="x")
    service.login("bob", "a new password!", client="cli", label="x")


@pytest.mark.parametrize("revocation", ["disable", "reset"])
def test_a_sign_in_racing_a_revocation_gets_no_key(
    service: PrincipalService,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    revocation: str,
) -> None:
    """The password check ran before a disable (or a reset's redemption)
    committed, and the key would be stored after it: it is refused, so no key
    outlives the revocation (and none comes back on enable)."""
    _active(service, "admin", "admin")
    _active(service, "bob")
    reset = service.reset("bob", hours=1, created_by=None).code
    check = principals_module.verify_password

    def revoked_meanwhile(password: str, stored: str | None) -> bool:
        matches = check(password, stored)
        monkeypatch.setattr(principals_module, "verify_password", check)
        if revocation == "disable":
            service.disable("bob")
        else:
            service.redeem(reset, "a new password!", client="cli", label="x")
        return matches

    monkeypatch.setattr(principals_module, "verify_password", revoked_meanwhile)

    assert _refusal(
        lambda: service.login("bob", PASSWORD, client="cli", label="x")
    ) == (
        401,
        "invalid_credentials",
    )
    if revocation == "disable":
        service.enable("bob")
    bob = service.get("bob")
    assert bob is not None
    keys = _count(
        bound_engine,
        sign_in_keys,
        sign_in_keys.c.principal_id == bob.id,
        sign_in_keys.c.revoked_at.is_(None),
    )
    assert keys == (0 if revocation == "disable" else 1)  # the reset's own key


def test_the_last_admin_cannot_be_disabled(service: PrincipalService) -> None:
    _active(service, "admin", "admin")
    service.invite("next", "admin", hours=1, created_by=None)  # not yet active
    service.ensure_local_principal()  # never counts

    assert _refusal(lambda: service.disable("admin")) == (409, "last_admin")
    assert _refusal(lambda: service.disable("nobody")) == (404, "user_not_found")


def _slow_rows(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Hold each change for ``seconds`` once it has locked its user's row:
    two changes started together then each hold one admin's row, and without
    the roles lock each would wait for the other's (a deadlock)."""
    read = PrincipalService._row

    def slow(tx: Any, name: str) -> Any:
        row = read(tx, name)
        time.sleep(seconds)
        return row

    monkeypatch.setattr(PrincipalService, "_row", staticmethod(slow))


def _race(*calls: Callable[[], Any]) -> list[object]:
    """Run ``calls`` in threads started together; what each raised (its
    ``(status, error_id)`` for a refusal), or ``None``."""
    results: list[object] = [None] * len(calls)

    def run(i: int, call: Callable[[], Any]) -> None:
        try:
            call()
        except ApiError as exc:
            results[i] = (exc.status_code, exc.error_id)
        except Exception as exc:
            results[i] = type(exc).__name__

    threads = [threading.Thread(target=run, args=(i, c)) for i, c in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_two_demotions_cannot_both_pass(
    service: PrincipalService, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _active(service, "alice", "admin")
    _active(service, "bob", "admin")
    _slow_rows(monkeypatch, 0.3)

    results = _race(
        lambda: service.set_role("alice", "member"),
        lambda: service.set_role("bob", "member"),
    )

    assert sorted(map(str, results)) == ["(409, 'last_admin')", "None"]
    roles = _role_of(bound_engine, "alice") + _role_of(bound_engine, "bob")
    assert sorted(roles) == [role_slug("admin"), role_slug("member")]


def test_a_demotion_and_a_disable_cannot_both_pass(
    service: PrincipalService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _active(service, "alice", "admin")
    _active(service, "bob", "admin")
    _slow_rows(monkeypatch, 0.3)

    results = _race(
        lambda: service.set_role("bob", "member"),
        lambda: service.disable("alice"),
    )

    assert sorted(map(str, results)) == ["(409, 'last_admin')", "None"]
    admins = [
        u.name
        for u in service.list_users()
        if u.role == "admin" and u.status == "active"
    ]
    assert len(admins) == 1


def test_invite_takes_the_default_role_and_refuses_an_unknown_one(
    service: PrincipalService, bound_engine: Engine
) -> None:
    invited = service.invite("devuser", None, hours=1, created_by=None, actor="admin")

    assert invited.role == "member"
    assert _role_of(bound_engine, "devuser") == [role_slug("member")]
    assert ("admin", "devuser", '["role:member"]') in _changes(
        bound_engine, "user.assigned"
    )
    assert _refusal(lambda: service.invite("ops", "ops", hours=1, created_by=None)) == (
        404,
        "role_not_found",
    )
    role_store().set_role_meta(role_slug("member"), is_default=False)
    assert _refusal(lambda: service.invite("ops", None, hours=1, created_by=None)) == (
        400,
        "role_required",
    )
    assert _count(bound_engine, principals, principals.c.name == "ops") == 0


def test_a_failing_role_write_leaves_no_ixora_row(
    service: PrincipalService, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("store down")

    monkeypatch.setattr(role_store(), "set_role", fail)

    with pytest.raises(RuntimeError, match="store down"):
        service.invite("devuser", "member", hours=1, created_by=None)

    assert _count(bound_engine, principals) == 0
    assert _count(bound_engine, one_time_codes) == 0
    assert _audit(bound_engine) == []


def test_a_user_without_a_role_cannot_sign_in(
    service: PrincipalService, bound_engine: Engine
) -> None:
    key = _active(service, "devuser")
    holder = service.exchange(key)
    assert holder is not None
    code = service.reset("devuser", hours=1, created_by=None).code
    role_store().unassign("devuser", role_slug("member"))

    with bound_engine.connect() as conn:
        devuser = conn.execute(
            select(principals.c.id).where(principals.c.name == "devuser")
        ).scalar_one()
    assert service.session("devuser", str(holder.key_id)) == (devuser, None)
    assert _refusal(lambda: service.exchange(key)) == (403, "no_role")
    assert _refusal(
        lambda: service.login("devuser", PASSWORD, client="cli", label="x")
    ) == (403, "no_role")
    assert _refusal(
        lambda: service.redeem(code, "a new password!", client="cli", label="x")
    ) == (403, "no_role")
    assert service.get("devuser") is None
    assert service.list_users()[0].role is None

    service.set_role("devuser", "member")  # the code is still usable
    signed = service.redeem(code, "a new password!", client="cli", label="x")
    assert signed.role == "member"


def test_two_assignments_fail_closed(
    service: PrincipalService, bound_engine: Engine
) -> None:
    """Only a direct database edit gives a person two roles: their role reads
    fail rather than pick one."""
    key = _active(service, "devuser")
    holder = service.exchange(key)
    assert holder is not None
    with bound_engine.begin() as conn:
        conn.execute(
            insert(grouping()).values(subject="devuser", role=role_slug("admin"))
        )

    with pytest.raises(MultipleResultsFound):
        service.session("devuser", str(holder.key_id))
    with pytest.raises(MultipleResultsFound):
        service.exchange(key)


def _connection(engine: Engine, owner_id: UUID, name: str) -> UUID:
    secret_id, connection_id = uuid4(), uuid4()
    with engine.begin() as tx:
        tx.execute(
            insert(vault_secrets).values(
                id=secret_id,
                owner_id=owner_id,
                kind="connection.password",
                name=str(connection_id),
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
        tx.execute(
            insert(connections).values(
                id=connection_id,
                owner_id=owner_id,
                name=name,
                host="acmedev.example.com",
                port=8076,
                user_profile="DEVUSER",
                options={"access": "read call"},
                tls_fingerprint="sha256:" + "a" * 64,
                password_secret_id=secret_id,
            )
        )
    return connection_id


# --------------------------------------------------------------------------
# Minting against a revocation: the caller middleware resolved the person
# before the revocation committed, and the mint runs after it (it waited for
# the roles lock, or ran alongside)
# --------------------------------------------------------------------------


def _mint_as(principal: Principal, name: str, **body: Any) -> Any:
    """``POST /auth/service-accounts`` as ``principal``, resolved earlier."""
    from auth.sa_router import MintRequest, mint

    request = MintRequest(name=name, role="member", allow_privileged=True, **body)
    return mint(request, principal=principal)


def test_a_mint_that_authenticated_before_a_disable_is_refused(
    service: PrincipalService, agno_db: PostgresDb
) -> None:
    _active(service, "admin", "admin")
    bob = _signed_in(service, _active(service, "bob"))
    service.disable("bob")

    assert _refusal(lambda: _mint_as(bob, "ci")) == (401, "session_revoked")
    service.enable("bob")
    assert service.service_account_owner("ci") is None


def test_a_mint_that_authenticated_before_a_removal_is_refused(
    service: PrincipalService, agno_db: PostgresDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also while the removal's role unassign, which runs after its commit,
    has not landed: the account would be the next bob's."""
    admin = _signed_in(service, _active(service, "admin", "admin"))
    bob = _signed_in(service, _active(service, "bob"))
    monkeypatch.setattr(role_store(), "unassign", lambda *args, **kwargs: None)
    service.remove("bob", admin, dry_run=False)

    assert _refusal(lambda: _mint_as(bob, "ci")) == (401, "session_revoked")
    service.invite("bob", "member", hours=1, created_by=None)
    assert service.service_account_owner("ci") is None


def test_a_mint_that_authenticated_before_a_demotion_is_stale(
    service: PrincipalService, agno_db: PostgresDb
) -> None:
    """The admin's checks (lifetime, reveal) would apply to a member."""
    _active(service, "admin", "admin")
    root = _signed_in(service, _active(service, "root", "admin"))
    service.set_role("root", "member")

    assert _refusal(lambda: _mint_as(root, "ci", never_expires=True)) == (
        401,
        "session_stale",
    )


@pytest.mark.parametrize("creation", ["invite", "operator", "bootstrap"])
def test_a_new_user_inherits_no_account_left_under_the_name(
    service: PrincipalService, agno_db: PostgresDb, creation: str
) -> None:
    """An account a removed user of that name left behind (a mint that raced
    the removal) is revoked when the name is given to someone new."""
    name = "admin" if creation == "bootstrap" else "bob"
    _mint(agno_db, "ci", name, ["agents:run"])

    if creation == "invite":
        service.invite(name, "member", hours=1, created_by=None)
    elif creation == "operator":
        service.recover(name, "member", hours=1)
    else:
        service.ensure_bootstrap_admin(hash_token(generate_token()))

    assert service.service_account_owner("ci") is None


def _held(
    monkeypatch: pytest.MonkeyPatch, step: str
) -> tuple[threading.Event, threading.Event]:
    """``auth.service_accounts.<step>`` held open in its transaction once it
    has run: ``(reached, release)``."""
    reached, release = threading.Event(), threading.Event()
    run = getattr(sa_module, step)

    def held(*args: Any, **kwargs: Any) -> Any:
        result = run(*args, **kwargs)
        reached.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(sa_module, step, held)
    return reached, release


def _start(call: Callable[[], Any]) -> tuple[threading.Thread, list[object]]:
    """``call`` in a thread; the list gets what it returned, or its refusal
    ``(status, error_id)``, or the name of what else it raised."""
    outcome: list[object] = []

    def run() -> None:
        try:
            outcome.append(call())
        except ApiError as exc:
            outcome.append((exc.status_code, exc.error_id))
        except Exception as exc:
            outcome.append(type(exc).__name__)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, outcome


def _waits_for_the_roles_lock(engine: Engine, thread: threading.Thread) -> None:
    """Until ``thread`` is done or a transaction of this database waits for
    an advisory lock (the roles lock)."""
    deadline = time.monotonic() + 10
    while thread.is_alive():
        with engine.connect() as conn:
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks l "
                    "JOIN pg_database d ON d.oid = l.database "
                    "WHERE l.locktype = 'advisory' AND NOT l.granted "
                    "AND d.datname = current_database()"
                )
            ).scalar_one()
        if waiting:
            return
        assert time.monotonic() < deadline, "neither done nor waiting"
        time.sleep(0.01)


def _waits_on_a_lock(engine: Engine, thread: threading.Thread) -> None:
    """Until ``thread`` is done or a backend of this database waits on a
    lock (a row lock shows as a wait on the holder's transaction id)."""
    deadline = time.monotonic() + 15
    while thread.is_alive():
        with engine.connect() as conn:
            waiting = conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                )
            ).scalar_one()
        if waiting:
            return
        assert time.monotonic() < deadline, "neither done nor waiting"
        time.sleep(0.01)


def test_a_reset_revokes_a_mint_in_flight(
    service: PrincipalService,
    agno_db: PostgresDb,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The mint has stored its account, not yet committed, when the user
    redeems a reset code: the redemption waits for it, then revokes it."""
    _active(service, "admin", "admin")
    bob = _signed_in(service, _active(service, "bob"))
    code = service.reset("bob", hours=1, created_by=None).code
    inserted, release = _held(monkeypatch, "insert_account")
    minting, _ = _start(lambda: _mint_as(bob, "ci"))
    assert inserted.wait(10)

    redeeming, redeemed = _start(
        lambda: service.redeem(code, "a new password!", client="cli", label="x")
    )
    _waits_for_the_roles_lock(bound_engine, redeeming)
    release.set()
    minting.join()
    redeeming.join()

    assert [n for n, _ in redeemed[0].revoked] == ["ci"]  # type: ignore[attr-defined]
    assert service.service_account_owner("ci") is None


def test_a_mint_waits_for_a_reset_in_flight(
    service: PrincipalService,
    agno_db: PostgresDb,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The redemption has revoked bob's keys and accounts, not yet committed,
    when a mint authenticated before it runs: the mint waits, then finds the
    key revoked."""
    _active(service, "admin", "admin")
    bob = _signed_in(service, _active(service, "bob"))
    code = service.reset("bob", hours=1, created_by=None).code
    revoked, release = _held(monkeypatch, "revoke_owned")
    redeeming, _ = _start(
        lambda: service.redeem(code, "a new password!", client="cli", label="x")
    )
    assert revoked.wait(10)

    minting, minted = _start(lambda: _mint_as(bob, "ci"))
    _waits_for_the_roles_lock(bound_engine, minting)
    release.set()
    redeeming.join()
    minting.join()

    assert minted == [(401, "session_revoked")]
    assert service.service_account_owner("ci") is None


def test_reset_and_redeem_do_not_deadlock(
    service: PrincipalService, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A reset holds bob's row when he redeems an older code. Without the
    roles lock first, the reset locked the row and then the codes, and the
    redemption the reverse, so Postgres aborted one of them."""
    _active(service, "admin", "admin")
    _active(service, "bob")
    code = service.reset("bob", hours=1, created_by=None).code
    reached, release = threading.Event(), threading.Event()
    new_code = principals_module._new_code

    def held(*args: Any, **kwargs: Any) -> Any:  # reset holds bob's row here
        if not reached.is_set():
            reached.set()
            assert release.wait(15)
        return new_code(*args, **kwargs)

    monkeypatch.setattr(principals_module, "_new_code", held)
    resetting, reset = _start(lambda: service.reset("bob", hours=1, created_by=None))
    assert reached.wait(15)
    redeeming, redeemed = _start(
        lambda: service.redeem(code, "a new password!", client="cli", label="x")
    )
    _waits_on_a_lock(bound_engine, redeeming)
    release.set()
    resetting.join()
    redeeming.join()
    assert not any(isinstance(o, str) for o in (*reset, *redeemed))


# --------------------------------------------------------------------------
# Boot and operator recovery
# --------------------------------------------------------------------------


def test_bootstrap_key_is_idempotent_and_replaces_an_earlier_one(
    service: PrincipalService, bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    old, new = generate_token(), generate_token()

    service.ensure_bootstrap_admin(hash_token(old))
    service.ensure_bootstrap_admin(hash_token(old))
    holder = service.exchange(old)
    assert holder is not None and (holder.name, holder.role) == ("admin", "admin")
    assert [u.status for u in service.list_users()] == ["active"]
    assert service.sign_in_key(holder.key_id).prefix == "ixp_"  # type: ignore[union-attr]

    with caplog.at_level("WARNING", logger="auth.principals"):
        service.ensure_bootstrap_admin(hash_token(new))
    assert service.exchange(old) is None
    assert service.exchange(new) is not None
    assert "Revoked 1 earlier bootstrap key(s) of admin" in caplog.text
    assert _count(bound_engine, sign_in_keys) == 2


def test_a_revoked_bootstrap_key_stays_revoked(service: PrincipalService) -> None:
    key = generate_token()
    service.ensure_bootstrap_admin(hash_token(key))
    service.logout(key)

    service.ensure_bootstrap_admin(hash_token(key))

    assert service.exchange(key) is None


def test_a_signed_in_key_as_the_bootstrap_hash_changes_nothing(
    service: PrincipalService, caplog: pytest.LogCaptureFixture
) -> None:
    # An operator sets IXORA_ADMIN_TOKEN_SHA256 to the hash of a key someone
    # signed in for.
    bootstrap = generate_token()
    service.ensure_bootstrap_admin(hash_token(bootstrap))
    bob_key = _active(service, "bob")

    with caplog.at_level("WARNING", logger="auth.principals"):
        service.ensure_bootstrap_admin(hash_token(bob_key))

    admin, bob = service.exchange(bootstrap), service.exchange(bob_key)
    assert admin is not None and admin.name == "admin"
    assert bob is not None and (bob.name, bob.role) == ("bob", "member")
    assert "names a cli sign-in key" in caplog.text


def test_the_bootstrap_key_refuses_a_member_named_admin(
    service: PrincipalService,
) -> None:
    service.invite("admin", "member", hours=1, created_by=None)

    with pytest.raises(ValueError, match="not an enabled admin"):
        service.ensure_bootstrap_admin(hash_token(generate_token()))


def test_admin_can_sign_in(service: PrincipalService, bound_engine: Engine) -> None:
    assert service.admin_can_sign_in() is False
    service.ensure_local_principal()
    service.invite("bob", "member", hours=1, created_by=None)
    assert service.admin_can_sign_in() is False

    service.invite("ops", "admin", hours=1, created_by=None)
    assert service.admin_can_sign_in() is True  # an unused invite
    _expire_codes(bound_engine)
    assert service.admin_can_sign_in() is False

    _active(service, "root", "admin")
    assert service.admin_can_sign_in() is True  # a password


def test_local_principal_is_idempotent(
    service: PrincipalService, bound_engine: Engine
) -> None:
    assert service.ensure_local_principal() == LOCAL_PRINCIPAL
    assert service.ensure_local_principal() == LOCAL_PRINCIPAL

    assert service.get("local") == LOCAL_PRINCIPAL
    assert _count(bound_engine, principals) == 1


def test_token_mode_disables_local_and_none_mode_enables_it(
    service: PrincipalService, bound_engine: Engine
) -> None:
    service.disable_local_principal()  # nothing to disable
    service.ensure_local_principal()

    service.disable_local_principal()
    service.disable_local_principal()
    assert service.get("local") is None  # its schedules stop running as it

    service.ensure_local_principal()
    assert service.get("local") == LOCAL_PRINCIPAL
    assert _audit(bound_engine) == [("boot", "user.disable", "local")]


def test_without_the_hash_every_bootstrap_key_is_revoked(
    service: PrincipalService, bound_engine: Engine
) -> None:
    key = generate_token()
    service.ensure_bootstrap_admin(hash_token(key))
    bob_key = _active(service, "bob")

    service.revoke_bootstrap_keys()
    service.revoke_bootstrap_keys()

    assert service.exchange(key) is None
    assert service.exchange(bob_key) is not None
    assert [a for a in _audit(bound_engine) if a[0] == "boot"] == [
        ("boot", "bootstrap.register", "admin"),
        ("boot", "bootstrap.revoke", "admin"),
    ]


def test_bootstrap_auth(
    monkeypatch: pytest.MonkeyPatch,
    service: PrincipalService,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")

    bootstrap_auth()
    assert "python -m auth invite <name> --role admin" in caplog.text

    key = generate_token()
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", hash_token(key).upper())
    config.reload()
    caplog.clear()
    bootstrap_auth()
    bootstrap_auth()
    assert "No admin can sign in" not in caplog.text
    assert service.exchange(key) is not None

    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")
    config.reload()
    bootstrap_auth()
    assert service.exchange(key) is None  # unset: the bootstrap key goes


def test_bootstrap_auth_in_none_mode(
    monkeypatch: pytest.MonkeyPatch, service: PrincipalService
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    monkeypatch.setenv("RUNTIME_ENV", "dev")
    monkeypatch.setenv("JWT_VERIFICATION_KEY", "only refused in token mode")

    bootstrap_auth()

    assert service.get("local") == LOCAL_PRINCIPAL


def test_python_m_auth_invite(
    capsys: pytest.CaptureFixture[str],
    service: PrincipalService,
    bound_engine: Engine,
) -> None:
    assert auth_cli.main(["invite", "ops", "--role", "admin"]) == 0
    out, err = capsys.readouterr()
    code = out.strip()
    assert out == f"{code}\n"  # stdout carries the code and nothing else
    assert "Invited ops (admin)" in err and code not in err
    service.redeem(code, PASSWORD, client="cli", label="x")

    # Again, for the now active user: a reset code, the role set, re-enabled.
    _active(service, "admin", "admin")
    service.disable("ops")
    assert (
        auth_cli.main(["invite", "ops", "--role", "member", "--expires-in-hours", "2"])
        == 0
    )
    out, err = capsys.readouterr()
    assert "New reset code for ops (member)" in err
    signed = service.redeem(out.strip(), "another password", client="cli", label="x")
    assert (signed.name, signed.role) == ("ops", "member")
    assert ("container-exec", "ops", '["role:member"]') in _changes(
        bound_engine, "user.assigned"
    )

    assert auth_cli.main(["invite", "Bad Name", "--role", "member"]) == 1
    assert auth_cli.main(["invite", "ops", "--role", "owner"]) == 1
    assert "error: no role 'owner'. Roles: admin, member" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        auth_cli.main(["invite", "x", "--role", "member", "--expires-in-hours", "0"])


def test_python_m_auth_invite_prints_only_the_code(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    service: PrincipalService,
) -> None:
    """``CODE=$(docker exec … python -m auth invite …)`` captures the code alone.
    In the container agno's log handler writes to the process's stdout and its
    role engine logs each decision at INFO: both recreated here."""
    engine_log = logging.getLogger("agno.authz.engine")
    level = engine_log.level
    with monkeypatch.context() as patch:
        for handler in logging.getLogger("agno").handlers:
            if isinstance(handler, logging.StreamHandler):
                patch.setattr(handler, "stream", sys.stdout)
        engine_log.setLevel(logging.INFO)
        try:
            assert auth_cli.main(["invite", "devuser", "--role", "member"]) == 0
        finally:
            engine_log.setLevel(level)
    out, err = capsys.readouterr()
    lines = out.splitlines()
    assert len(lines) == 1 and lines[0].startswith("ixc_"), out
    assert "Invited devuser (member)" in err
    service.redeem(lines[0], PASSWORD, client="cli", label="x")


# --------------------------------------------------------------------------
# End to end: /auth, /auth/roles, /auth/service-accounts and agno's
# /service-accounts behind both middlewares (the ``stack`` fixture)
# --------------------------------------------------------------------------


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _access(client: TestClient, key: str) -> dict[str, str]:
    response = client.post("/auth/token", headers=_bearer(key))
    assert response.status_code == 200, response.text
    return _bearer(response.json()["access_token"])


def _join(client: TestClient, admin: dict[str, str], name: str) -> dict[str, str]:
    code = client.post(
        "/auth/users", json={"name": name, "role": "member"}, headers=admin
    ).json()["code"]
    signed = client.post("/auth/login", json={"code": code, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def _mint_via_api(
    client: TestClient,
    headers: dict[str, str],
    name: str,
    role: str,
    *,
    allow_privileged: bool = False,
) -> Any:
    return client.post(
        "/auth/service-accounts",
        json={"name": name, "role": role, "allow_privileged": allow_privileged},
        headers=headers,
    )


def _role(
    client: TestClient, admin: dict[str, str], name: str, scopes: list[str]
) -> None:
    created = client.post(
        "/auth/roles", json={"name": name, "scopes": scopes}, headers=admin
    )
    assert created.status_code == 201, created.text


def test_end_to_end(stack: SimpleNamespace) -> None:
    client: TestClient = stack.client
    admin = _access(client, stack.admin_key)
    assert client.get("/auth/me", headers=admin).json()["name"] == "admin"

    bob = _join(client, admin, "bob")
    carol = _join(client, admin, "carol")
    me = client.get("/auth/me", headers=bob).json()
    assert (me["name"], me["kind"], me["sign_in_key"]["kind"]) == ("bob", "user", "cli")

    # Members mint accounts holding a role within their own.
    _role(client, admin, "runner", ["agents:run", "sessions:read"])
    minted = _mint_via_api(client, bob, "ci-nightly", "runner")
    assert minted.status_code == 201, minted.text
    assert minted.json()["role"] == "runner"
    pat = _bearer(minted.json()["token"])
    denied = _mint_via_api(client, bob, "ci-cfg", "member")
    assert (denied.status_code, denied.json()["error_id"]) == (400, "privileged_scopes")

    who = client.get("/auth/me", headers=pat).json()
    assert (who["user_id"], who["name"], who["kind"]) == (
        "sa:ci-nightly",
        "bob",
        "service_account",
    )
    assert client.get("/auth/users", headers=pat).status_code == 403

    # Isolation: each person sees and revokes only their own accounts.
    carols = _mint_via_api(client, carol, "carol-bot", "runner").json()
    bob_list = client.get("/service-accounts", headers=bob).json()["data"]
    assert [a["name"] for a in bob_list] == ["ci-nightly"]
    ours = client.get("/auth/service-accounts", headers=bob).json()
    assert [(a["name"], a["role"]) for a in ours] == [("ci-nightly", "runner")]
    assert (
        client.delete(f"/service-accounts/{carols['id']}", headers=bob).status_code
        == 404
    )
    admin_list = client.get("/service-accounts", headers=admin).json()["data"]
    assert {a["name"] for a in admin_list} == {"ci-nightly", "carol-bot"}

    # A name stays with its first owner, revoked or not.
    bob_account = bob_list[0]["id"]
    assert (
        client.delete(f"/service-accounts/{bob_account}", headers=bob).status_code
        == 204
    )
    taken = _mint_via_api(client, carol, "ci-nightly", "runner")
    assert (taken.status_code, taken.json()["error_id"]) == (
        409,
        "service_account_name_taken",
    )
    rotated = _mint_via_api(client, bob, "ci-nightly", "runner")
    assert rotated.status_code == 201
    pat = _bearer(rotated.json()["token"])

    # Disabling bob ends his sign-in and his account at once.
    disabled = client.post("/auth/users/bob:disable", headers=admin)
    assert disabled.status_code == 200
    assert disabled.json()["revoked_service_accounts"] == ["ci-nightly"]
    assert client.get("/auth/me", headers=bob).json()["error_id"] == "session_revoked"
    assert client.get("/auth/me", headers=pat).status_code == 401

    # A role change makes a live access token stale.
    assert (
        client.patch(
            "/auth/users/carol", json={"role": "admin"}, headers=admin
        ).status_code
        == 200
    )
    stale = client.get("/auth/me", headers=carol)
    assert (stale.status_code, stale.json()["error_id"]) == (401, "session_stale")

    # Every change above is in the auth audit trail, by whom and from where.
    with stack.engine.connect() as conn:
        rows = conn.execute(
            select(
                auth_audit.c.actor,
                auth_audit.c.action,
                auth_audit.c.target,
                auth_audit.c.source_ip,
            )
            .where(auth_audit.c.action.not_in(("sign_in", "invite.redeem")))
            .order_by(auth_audit.c.id)
        ).all()
    assert [tuple(row) for row in rows] == [
        ("boot", "bootstrap.register", "admin", None),
        ("admin", "invite.issue", "bob", "testclient"),
        ("admin", "invite.issue", "carol", "testclient"),
        ("bob", "service_account.mint", "sa:ci-nightly", "testclient"),
        ("carol", "service_account.mint", "sa:carol-bot", "testclient"),
        ("bob", "service_account.revoke", None, "testclient"),
        ("bob", "service_account.mint", "sa:ci-nightly", "testclient"),
        ("admin", "user.disable", "bob", "testclient"),
        ("admin", "role.change", "carol", "testclient"),
    ]


def test_a_learning_belongs_to_the_caller(stack: SimpleNamespace) -> None:
    """agno's learnings router pins a non-admin's learning to the caller, so
    ixora adds nothing: a body that names no user is theirs, another user's id
    and another user's session are refused, and an admin's learning is shared.
    A service account is a caller of its own (``sa:<name>``)."""
    client: TestClient = stack.client
    admin = _access(client, stack.admin_key)
    bob = _join(client, admin, "bob")
    carol = _join(client, admin, "carol")
    _role(client, admin, "learner", ["learnings:write"])
    # Every write scope is privileged.
    minted = _mint_via_api(client, bob, "ci", "learner", allow_privileged=True)
    assert minted.status_code == 201, minted.text
    account = _bearer(minted.json()["token"])
    session_id = str(uuid4())
    now = int(time.time())
    stack.db.upsert_session(
        AgentSession(
            session_id=session_id,
            agent_id="a",
            user_id="carol",
            created_at=now,
            updated_at=now,
        )
    )

    def create(headers: dict[str, str], **body: Any) -> Any:
        return client.post(
            "/learnings",
            headers=headers,
            json={
                "learning_type": "learned_knowledge",
                "namespace": "ibmi",
                "content": {"note": "n"},
                **body,
            },
        )

    mine = create(bob)
    assert (mine.status_code, mine.json()["user_id"]) == (201, "bob")
    assert create(carol, user_id="carol").json()["user_id"] == "carol"
    by_account = create(account)
    assert (by_account.status_code, by_account.json()["user_id"]) == (201, "sa:ci")

    other = create(bob, user_id="carol")
    assert (other.status_code, other.json()["detail"]) == (
        403,
        "Cannot create learnings for another user",
    )
    foreign = create(bob, learning_type="session_context", session_id=session_id)
    assert (foreign.status_code, foreign.json()["detail"]) == (
        404,
        "Session not found",
    )
    own = create(carol, learning_type="session_context", session_id=session_id)
    assert (own.status_code, own.json()["user_id"]) == (201, "carol")

    shared = create(admin)
    assert (shared.status_code, shared.json()["user_id"]) == (201, None)
    named = create(admin, user_id="bob")
    assert (named.status_code, named.json()["user_id"]) == (201, "bob")

    stack.db.delete_session(session_id)


def test_a_person_with_two_roles_is_refused_not_guessed(stack: SimpleNamespace) -> None:
    """Two assignments (a direct database edit): the request fails closed."""
    client: TestClient = stack.client
    admin = _access(client, stack.admin_key)
    bob = _join(client, admin, "bob")
    assert client.get("/auth/me", headers=bob).json()["role"] == "member"
    with stack.engine.begin() as conn:
        conn.execute(insert(grouping()).values(subject="bob", role=role_slug("admin")))

    refused = client.get("/auth/me", headers=bob)

    assert (refused.status_code, refused.json()["error_id"]) == (
        503,
        "auth_unavailable",
    )
