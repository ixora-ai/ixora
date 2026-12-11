"""Roles at boot: the move of ``principals.role`` into agno's role store, the
shipped templates, and agno's authorization tables (``auth.roles``,
``db.tables``, ``db.migrate``).

The redeploy case: a database a pre-roles build left (``principals.role``
filled, no ``role_templates``, an empty role store) boots once into the same
role assignments, and every user still signs in with their role.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from agno.db.postgres import PostgresDb
from sqlalchemy import func, inspect, insert, select, text
from sqlalchemy.engine import Connection, Engine

import auth.roles as roles
from auth.bootstrap import bootstrap_auth
from auth.passwords import hash_password
from auth.principals import LOCAL_PRINCIPAL, PrincipalService
from auth.roles import (
    MEMBER_V1,
    MEMBER_V2,
    MEMBER_V3,
    MEMBER_V4,
    MEMBER_V5,
    TEMPLATES,
    Template,
    grouping,
    principal_role_slug,
    reconcile_templates,
    role_slug,
    role_store,
)
from auth.scopes import ADMIN_SCOPE
from db.migrate import ensure_authz_tables
from db.tables import ensure_ixora_tables, principals, role_templates

PASSWORD = "correct horse battery"

AUTHZ_TABLES = {
    "agno_authz_policy",
    "agno_authz_grouping",
    "agno_authz_roles",
    "agno_authz_users",
    "agno_authz_audit",
    "agno_authz_decisions",
}


def _changes(engine: Engine) -> list[tuple[str | None, str, str, list, list]]:
    """(actor, action, target, before, after) of agno's change trail, oldest
    first. ``created_at`` is epoch seconds and ``event_id`` a random uuid, so
    rows written within one second have no stable order: assert by content."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT actor, action, target, before, after FROM ai.agno_authz_audit "
                "ORDER BY created_at, event_id"
            )
        ).all()
    return [
        (r.actor, r.action, r.target, json.loads(r.before), json.loads(r.after))
        for r in rows
    ]


def _assignments(engine: Engine) -> set[tuple[str, str]]:
    with engine.connect() as conn:
        return set(
            conn.execute(text("SELECT subject, role FROM ai.agno_authz_grouping"))
            .tuples()
            .all()
        )


def _columns(engine: Engine, table: str) -> set[str]:
    return {c["name"] for c in inspect(engine).get_columns(table, schema="ixora")}


def _pre_roles(conn: Connection) -> None:
    """``ixora`` as a pre-roles build left it: ``principals.role`` with its
    check, no role tables, no stored fingerprint. Then an admin, two members
    and ``local``, each with a password."""
    conn.execute(text("ALTER TABLE ixora.principals ADD COLUMN role text"))
    conn.execute(
        text(
            "ALTER TABLE ixora.principals ADD CONSTRAINT principals_role_check "
            "CHECK (role IN ('admin', 'member'))"
        )
    )
    conn.execute(text("DROP TABLE ixora.role_templates"))
    conn.execute(text("DROP TABLE ixora.service_account_roles"))
    conn.execute(text("DELETE FROM ixora.schema_version"))
    now = datetime.now(UTC)
    for name, role in (("admin", "admin"), ("devuser", "member"), ("ops", "member")):
        conn.execute(
            text(
                "INSERT INTO ixora.principals "
                "(id, name, role, password_hash, activated_at) "
                "VALUES (:id, :name, :role, :password_hash, :now)"
            ),
            {
                "id": uuid4(),
                "name": name,
                "role": role,
                "password_hash": hash_password(PASSWORD),
                "now": now,
            },
        )
    conn.execute(
        text(
            "INSERT INTO ixora.principals (id, name, role) VALUES (:id, 'local', 'admin')"
        ),
        {"id": LOCAL_PRINCIPAL.id},
    )
    conn.execute(text("ALTER TABLE ixora.principals ALTER COLUMN role SET NOT NULL"))
    # A role store from before roles: empty.
    conn.execute(
        text(
            "TRUNCATE ai.agno_authz_policy, ai.agno_authz_grouping, "
            "ai.agno_authz_roles, ai.agno_authz_audit"
        )
    )


@pytest.fixture
def pre_roles(
    test_engine: Engine, db_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Engine]:
    monkeypatch.setenv("IXORA_AUTH", "token")
    monkeypatch.setenv("IXORA_ADMIN_TOKEN_SHA256", "")
    with test_engine.begin() as conn:
        _pre_roles(conn)
    try:
        yield test_engine
    finally:
        ensure_ixora_tables(test_engine)  # never leave the shared schema behind


def _boot(engine: Engine) -> None:
    """The boot's role steps, in its order."""
    ensure_authz_tables()
    ensure_ixora_tables(engine)
    bootstrap_auth()


def test_a_pre_roles_database_boots_into_the_same_roles(
    pre_roles: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="db.tables")
    _boot(pre_roles)

    assert "role" not in _columns(pre_roles, "principals")
    assert _assignments(pre_roles) == {
        ("admin", "role:admin"),
        ("devuser", "role:member"),
        ("ops", "role:member"),
    }  # local holds none
    moved = [c for c in _changes(pre_roles) if c[0] == "migration"]
    assert sorted(moved) == [
        ("migration", "user.assigned", "admin", [], ["role:admin"]),
        ("migration", "user.assigned", "devuser", [], ["role:member"]),
        ("migration", "user.assigned", "ops", [], ["role:member"]),
    ]
    assert [m for m in caplog.messages if "moved ixora.principals.role" in m] == [
        "ixora schema: moved ixora.principals.role into agno's role store and "
        "dropped the column"
    ]

    store = role_store()
    assert store.get_role_scopes(role_slug("admin")) == [ADMIN_SCOPE]
    assert store.get_role_scopes(role_slug("member")) == TEMPLATES["member"].scopes
    assert store.default_role() == role_slug("member")
    with pre_roles.connect() as conn:
        assert dict(
            conn.execute(select(role_templates.c.role, role_templates.c.version))
            .tuples()
            .all()
        ) == {
            "admin": 1,
            "member": TEMPLATES["member"].version,
            "scheduler": TEMPLATES["scheduler"].version,
        }

    service = PrincipalService(pre_roles)
    for name, role in (("admin", "admin"), ("devuser", "member"), ("ops", "member")):
        signed = service.login(name, PASSWORD, client="cli", label="x")
        assert (signed.name, signed.role) == (name, role)
    with pre_roles.connect() as conn:  # local holds none, and reads as admin
        local = conn.execute(
            select(principal_role_slug(principals))
            .select_from(principals)
            .outerjoin(grouping(), grouping().c.subject == principals.c.name)
            .where(principals.c.id == LOCAL_PRINCIPAL.id)
        ).scalar_one()
    assert local == role_slug("admin")
    assert {u.name: u.role for u in service.list_users()} == {
        "admin": "admin",
        "devuser": "member",
        "ops": "member",
    }

    # A second boot: no sync, no change-trail row.
    changes = _changes(pre_roles)
    caplog.clear()
    _boot(pre_roles)
    assert not [m for m in caplog.messages if m.startswith("ixora schema:")]
    assert _changes(pre_roles) == changes


def test_an_assignment_already_in_the_store_is_kept(pre_roles: Engine) -> None:
    """A boot that stopped after its role writes: the move overwrites nothing."""
    with pre_roles.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ai.agno_authz_grouping (subject, role) "
                "VALUES ('ops', 'role:admin')"
            )
        )

    _boot(pre_roles)

    assert ("ops", "role:admin") in _assignments(pre_roles)
    assert ("ops", "role:member") not in _assignments(pre_roles)
    moved = sorted(c[2] for c in _changes(pre_roles) if c[0] == "migration")
    assert moved == ["admin", "devuser"]


def test_the_check_command_prints_the_move_and_changes_nothing(
    pre_roles: Engine,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import db.migrate as migrate

    created: list[object] = []
    monkeypatch.setattr(
        migrate, "ensure_authz_tables", lambda db=None: created.append(db)
    )

    assert migrate.main(["--check"]) == 1

    out = capsys.readouterr().out
    assert (
        "-- moved ixora.principals.role into agno's role store and dropped the column"
        in out
    )
    assert "ALTER TABLE ixora.principals DROP COLUMN role;" in out
    assert created == []  # --check creates no table
    assert "role" in _columns(pre_roles, "principals")
    assert _assignments(pre_roles) == set()

    assert migrate.main([]) == 0
    assert created == [None]
    assert "role" not in _columns(pre_roles, "principals")


def test_ensure_authz_tables_creates_agnos_auth_tables(test_engine: Engine) -> None:
    """The six authorization tables, and the service-accounts table ixora's
    mint inserts into (agno creates it in a lifespan a mounted app never runs)."""
    schema = f"authz_{uuid4().hex[:8]}"
    db = PostgresDb(db_engine=test_engine, db_schema=schema)
    try:
        ensure_authz_tables(db)
        ensure_authz_tables(db)  # idempotent
        tables = set(inspect(test_engine).get_table_names(schema=schema))
        # agno stamps each table it creates in its versions table.
        assert tables == {
            *AUTHZ_TABLES,
            "agno_service_accounts",
            "agno_schema_versions",
        }
    finally:
        with test_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))


# ---------------------------------------------------------------------------
# Template versions
# ---------------------------------------------------------------------------


def _bump_member(monkeypatch: pytest.MonkeyPatch, *scopes: str) -> None:
    member = TEMPLATES["member"]
    monkeypatch.setitem(
        roles.TEMPLATES,
        "member",
        Template(
            member.name,
            member.description,
            (*member.added, scopes),
            default=member.default,
        ),
    )


def test_a_member_role_at_version_1_gains_the_later_scopes(
    bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """An instance whose member role is template version 1 boots into
    version 5: the Company reads, the owner-checked Company writes, agno's
    built-in components and the registry read, and nothing else."""
    caplog.set_level("INFO", logger="auth.roles")
    store = role_store()
    slug = role_slug("member")
    store.set_role_scopes(slug, list(MEMBER_V1), actor="admin")
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.update()
            .where(role_templates.c.role == "member")
            .values(version=1)
        )

    reconcile_templates(bound_engine)

    assert store.get_role_scopes(slug) == TEMPLATES["member"].scopes
    assert _role_lines(caplog) == [
        "Role member: applied template version 5, added "
        + ", ".join(sorted({*MEMBER_V2, *MEMBER_V3, *MEMBER_V4, *MEMBER_V5}))
    ]


def test_a_member_role_at_version_2_gains_the_company_writes(
    bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Version 2 to 5 adds the Company writes and deletes whose owner
    app.company_access checks, wiki:write, agno's built-in components and
    version 5's scopes; an admin's earlier removal stays removed."""
    caplog.set_level("INFO", logger="auth.roles")
    store = role_store()
    slug = role_slug("member")
    edited = [s for s in {*MEMBER_V1, *MEMBER_V2} if s != "metrics:read"]
    store.set_role_scopes(slug, sorted(edited), actor="admin")
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.update()
            .where(role_templates.c.role == "member")
            .values(version=2)
        )

    reconcile_templates(bound_engine)

    later = {*MEMBER_V3, *MEMBER_V4, *MEMBER_V5}
    assert store.get_role_scopes(slug) == sorted({*edited, *later})
    assert _role_lines(caplog) == [
        "Role member: applied template version 5, added " + ", ".join(sorted(later))
    ]


def test_a_member_role_at_version_3_gains_agnos_built_in_components(
    bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """The agno 3.3 upgrade: version 3 to 4 names Ixora Assistant, Platform
    Builder and Mini Agent, which ``agents:run`` and ``teams:run`` no longer
    reach."""
    caplog.set_level("INFO", logger="auth.roles")
    store = role_store()
    slug = role_slug("member")
    earlier = sorted({*MEMBER_V1, *MEMBER_V2, *MEMBER_V3})
    store.set_role_scopes(slug, earlier, actor="admin")
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.update()
            .where(role_templates.c.role == "member")
            .values(version=3)
        )

    reconcile_templates(bound_engine)

    assert store.get_role_scopes(slug) == TEMPLATES["member"].scopes
    assert _role_lines(caplog) == [
        "Role member: applied template version 5, added "
        + ", ".join(sorted({*MEMBER_V4, *MEMBER_V5}))
    ]


def test_a_member_role_at_version_4_gains_the_registry_read(
    bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Version 4 to 5: Studio's builder lists the registry, and a member
    refreshes metrics. An admin's earlier removal stays removed."""
    caplog.set_level("INFO", logger="auth.roles")
    store = role_store()
    slug = role_slug("member")
    edited = sorted({*MEMBER_V1, *MEMBER_V2, *MEMBER_V3, *MEMBER_V4} - {"metrics:read"})
    store.set_role_scopes(slug, edited, actor="admin")
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.update()
            .where(role_templates.c.role == "member")
            .values(version=4)
        )

    reconcile_templates(bound_engine)

    assert store.get_role_scopes(slug) == sorted({*edited, *MEMBER_V5})
    assert _role_lines(caplog) == [
        "Role member: applied template version 5, added metrics:write, registry:read"
    ]


def test_a_member_role_without_teams_run_gains_no_run_of_ixora_assistant(
    bound_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """An admin took ``teams:run`` from the member role on agno 3.2: version 4
    adds the built-in components only for the type-wide scopes the role still
    holds, and the removal stays at the next boot."""
    caplog.set_level("INFO", logger="auth.roles")
    store = role_store()
    slug = role_slug("member")
    edited = sorted({*MEMBER_V1, *MEMBER_V2, *MEMBER_V3} - {"teams:run"})
    store.set_role_scopes(slug, edited, actor="admin")
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.update()
            .where(role_templates.c.role == "member")
            .values(version=3)
        )

    reconcile_templates(bound_engine)

    added = sorted({*MEMBER_V4, *MEMBER_V5} - {"teams:superagent:run"})
    assert store.get_role_scopes(slug) == sorted({*edited, *added})
    assert _role_lines(caplog) == [
        "Role member: applied template version 5, added " + ", ".join(added)
    ]
    reconcile_templates(bound_engine)
    assert "teams:superagent:run" not in store.get_role_scopes(slug)


def test_a_template_bump_adds_only_its_new_scopes(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = role_store()
    slug = role_slug("member")
    # An admin removed one scope from member.
    edited = [s for s in store.get_role_scopes(slug) if s != "metrics:read"]
    store.set_role_scopes(slug, list(edited), actor="admin")
    reconcile_templates(bound_engine)
    assert "metrics:read" not in store.get_role_scopes(slug)  # nothing to add yet

    _bump_member(monkeypatch, "filesystem:read")
    before = [c[:3] for c in _changes(bound_engine)]
    reconcile_templates(bound_engine)

    assert store.get_role_scopes(slug) == sorted([*edited, "filesystem:read"])
    with bound_engine.connect() as conn:
        assert conn.scalar(
            select(role_templates.c.version).where(role_templates.c.role == "member")
        ) == len(roles.TEMPLATES["member"].added)
    # One new row, written by boot. The admin's edit above can share its
    # created_at second, and rows within one second have no stable order, so
    # compare by content, not position.
    after = [c[:3] for c in _changes(bound_engine)]
    assert Counter(after) == Counter([*before, ("boot", "role.set_scopes", slug)])

    reconcile_templates(bound_engine)  # current: nothing more
    assert len(_changes(bound_engine)) == len(after)


def test_a_deleted_member_stays_deleted(
    bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = role_store()
    store.remove_role(role_slug("member"), actor="admin")

    _bump_member(monkeypatch, "filesystem:read")
    reconcile_templates(bound_engine)

    assert store.get_role(role_slug("member")) is None
    with bound_engine.connect() as conn:
        assert conn.scalar(
            select(role_templates.c.version).where(role_templates.c.role == "member")
        ) == len(roles.TEMPLATES["member"].added)


def test_a_boot_that_stopped_between_its_writes_records_the_version(
    bound_engine: Engine,
) -> None:
    """The role exists with scopes, but its version row does not."""
    with bound_engine.begin() as conn:
        conn.execute(role_templates.delete())
    store = role_store()
    store.set_role_scopes(role_slug("member"), ["agents:read"], actor="admin")

    reconcile_templates(bound_engine)

    assert store.get_role_scopes(role_slug("member")) == ["agents:read"]
    with bound_engine.connect() as conn:
        assert conn.scalar(select(func.count()).select_from(role_templates)) == len(
            roles.TEMPLATES
        )


def test_an_admins_scheduler_role_stops_the_boot(bound_engine: Engine) -> None:
    """A role named ``scheduler`` an admin made before the name was reserved,
    with other scopes: the boot neither adopts nor changes it, and names its
    holders."""
    from tests.integration.conftest import add_principal

    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.delete().where(role_templates.c.role == "scheduler")
        )
        add_principal(conn, uuid4(), "alice", None)
        conn.execute(
            insert(grouping()).values(subject="alice", role=role_slug("scheduler"))
        )
    store = role_store()
    slug = role_slug("scheduler")
    store.set_role_scopes(slug, ["agents:read", "connections:write"], actor="admin")

    with pytest.raises(RuntimeError, match="held by user alice") as raised:
        reconcile_templates(bound_engine)

    assert "Start the previous release" in str(raised.value)
    assert store.get_role_scopes(slug) == ["agents:read", "connections:write"]
    with bound_engine.connect() as conn:
        assert (
            conn.scalar(
                select(role_templates.c.version).where(
                    role_templates.c.role == "scheduler"
                )
            )
            is None
        )


def test_a_scheduler_role_with_the_templates_scopes_is_adopted(
    bound_engine: Engine,
) -> None:
    """The scheduler role holds exactly the template's scopes and has no
    version row: a boot that stopped between its two writes."""
    with bound_engine.begin() as conn:
        conn.execute(
            role_templates.delete().where(role_templates.c.role == "scheduler")
        )

    reconcile_templates(bound_engine)

    assert role_store().get_role_scopes(role_slug("scheduler")) == (
        TEMPLATES["scheduler"].scopes
    )
    with bound_engine.connect() as conn:
        assert (
            conn.scalar(
                select(role_templates.c.version).where(
                    role_templates.c.role == "scheduler"
                )
            )
            == TEMPLATES["scheduler"].version
        )


def _role_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "auth.roles"]


def test_the_first_boot_logs_each_role_it_creates(
    pre_roles: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="auth.roles")

    _boot(pre_roles)

    assert _role_lines(caplog) == [
        "Role admin: applied template version 1, added agent_os:admin",
        "Role member: applied template version 5, added "
        + ", ".join(TEMPLATES["member"].scopes),
        "Role scheduler: applied template version 1, added "
        + ", ".join(TEMPLATES["scheduler"].scopes),
    ]
    assert all(r.levelname == "INFO" for r in caplog.records if r.name == "auth.roles")

    caplog.clear()
    _boot(pre_roles)  # nothing to change
    assert _role_lines(caplog) == []


def test_a_template_bump_logs_the_scopes_it_adds(
    bound_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level("INFO", logger="auth.roles")
    reconcile_templates(bound_engine)  # current: no change, no line
    assert _role_lines(caplog) == []

    _bump_member(monkeypatch, "approvals:delete", "agents:read")
    reconcile_templates(bound_engine)
    assert _role_lines(caplog) == [
        "Role member: applied template version 6, added approvals:delete"
    ]

    caplog.clear()
    reconcile_templates(bound_engine)
    assert _role_lines(caplog) == []


def test_a_bump_of_a_deleted_role_logs_nothing(
    bound_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level("INFO", logger="auth.roles")
    role_store().remove_role(role_slug("member"), actor="admin")
    _bump_member(monkeypatch, "approvals:delete")

    reconcile_templates(bound_engine)

    assert _role_lines(caplog) == []


def test_add_principal_writes_the_assignment(bound_engine: Engine) -> None:
    from tests.integration.conftest import add_principal

    with bound_engine.begin() as conn:
        add_principal(conn, uuid4(), "devuser", "member")
        conn.execute(insert(principals).values(id=uuid4(), name="ops"))
    assert _assignments(bound_engine) == {("devuser", "role:member")}
