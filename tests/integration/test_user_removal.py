"""Removing a user (``auth.removal``) on Postgres.

alice (an admin) gets every kind of data the platform stores for a person, and
bob the same kinds; after alice is removed nothing keyed by her (her id, her
name, or one of her service accounts' ``sa:<name>``) is left in any table, and
bob's data is as it was. agno's tables with a ``user_id`` column are seeded
generically, one row per owner, so a table agno adds is covered too.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.db.base import ComponentType
from agno.db.schemas.scheduler import Schedule
from pydantic import SecretStr
from sqlalchemy import MetaData, Table, func, insert, select, text
from sqlalchemy.engine import Connection, Engine

import auth.removal as removal_mod
from app.errors import ApiError
from auth.principals import Principal, PrincipalService
from auth.roles import role_slug, role_store
from db.tables import (
    agent_bindings,
    agent_sources,
    agent_wiring,
    connections,
    ixora_metadata,
    model_catalog,
    principals,
    runtime_settings,
    service_account_roles,
    toolkits,
    vault_audit,
    vault_secrets,
)
from skills.store import SkillsStore
from toolkits.service import ToolkitsService
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault

PASSWORD = "correct horse battery"
SKILL = "---\nname: {name}\ndescription: A test skill.\n---\nDo the thing.\n"
# Seeded explicitly: their rows need more than a user_id.
# Every agno table a user's data can reach, created up front.
_AGNO_TABLES = (
    "sessions",
    "runs",
    "memories",
    "metrics",
    "evals",
    "knowledge",
    "traces",
    "spans",
    "components",
    "component_configs",
    "component_links",
    "learnings",
    "schedules",
    "schedule_runs",
    "jobs",
    "tool_results",
    "approvals",
    "auth_tokens",
    "service_accounts",
)
_EXPLICIT = {"agno_components", "agno_service_accounts", "ixora_skills"}


@pytest.fixture
def agno_db(bound_engine: Engine) -> Any:
    from db import get_postgres_db

    db = get_postgres_db()
    for table_type in _AGNO_TABLES:
        db._get_table(table_type, create_table_if_not_found=True)
    return db


@pytest.fixture
def vault(bound_engine: Engine) -> Vault:
    return Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)


@pytest.fixture
def service(bound_engine: Engine) -> PrincipalService:
    return PrincipalService(bound_engine)


@pytest.fixture
def vectors(bound_engine: Engine, agno_db: Any) -> Iterator[str]:
    """A table shaped like a knowledge base's vector table."""
    name = f"{agno_db.db_schema}.removal_test_vectors"
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {name} "
                "(id varchar PRIMARY KEY, content text, user_id varchar)"
            )
        )
    yield name
    with bound_engine.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {name}"))


def _active(service: PrincipalService, name: str, role: str) -> Principal:
    code = service.recover(name, role, hours=1).code
    service.redeem(code, PASSWORD, client="cli", label="laptop")
    found = service.get(name)
    assert found is not None
    return found


def _connection(engine: Engine, owner: Principal, name: str, default: bool) -> UUID:
    secret_id, connection_id = uuid4(), uuid4()
    with engine.begin() as tx:
        tx.execute(
            insert(vault_secrets).values(
                id=secret_id,
                owner_id=owner.id,
                kind="connection.password",
                name=str(connection_id),
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
        tx.execute(
            insert(connections).values(
                id=connection_id,
                owner_id=owner.id,
                name=name,
                host="acmedev.example.com",
                port=8076,
                user_profile="DEVUSER",
                options={"access": "read call"},
                tls_fingerprint="sha256:" + "a" * 64,
                password_secret_id=secret_id,
                is_default=default,
            )
        )
    return connection_id


def _mint(db: Any, name: str, owner: str, *, revoked: bool = False) -> str:
    from agno.db.schemas.service_accounts import ServiceAccount
    from agno.os.service_accounts import generate_token

    _, token_hash, prefix = generate_token()
    db.create_service_account(
        ServiceAccount(
            id=str(uuid4()),
            name=name,
            token_hash=token_hash,
            token_prefix=prefix,
            scopes=["agents:run"],
            user_id=owner,
            created_by=owner,
        ).to_dict()
    )
    if revoked:
        with db.Session() as sess, sess.begin():
            sess.execute(
                text(
                    f"UPDATE {db.db_schema}.{db.service_accounts_table_name} "
                    "SET revoked_at = 1 WHERE name = :name"
                ),
                {"name": name},
            )
    return token_hash


def _filler(column: Any, n: int) -> Any:
    try:
        kind = column.type.python_type
    except NotImplementedError:
        return None
    if kind is str:
        return str(uuid4())
    if kind is bool:
        return False
    if kind in (int, float):
        return 1_700_000_000 + n
    if kind is datetime:
        return datetime.now(timezone.utc)
    if kind is date:
        return date(2026, 1, 1) + timedelta(days=n)
    if kind is dict:
        return {}
    if kind is list:
        return []
    return None


def _user_id_tables(conn: Connection) -> list[tuple[str, str]]:
    return [
        (schema, table)
        for schema, table in conn.execute(
            removal_mod._USER_ID_TABLES, {"ixora": "ixora"}
        )
    ]


def _seed_row(conn: Connection, table: Table, n: int, **values: Any) -> None:
    """One row with ``values``; every other required column gets a filler, and
    a foreign key the row of its parent table with the same ``user_id``."""
    for column in table.columns:
        if column.name in values:
            continue
        fks = list(column.foreign_keys)
        if fks and "user_id" in values:
            parent = fks[0].column.table
            values[column.name] = conn.execute(
                select(fks[0].column)
                .where(parent.c.user_id == values["user_id"])
                .limit(1)
            ).scalar_one()
        elif column.primary_key or (
            not column.nullable and column.server_default is None
        ):
            values[column.name] = _filler(column, n)
    conn.execute(insert(table).values(**values))


def _seed_agno(engine: Engine, owners: list[str]) -> None:
    """One row per owner in every agno-keyed table, parents first."""
    with engine.begin() as conn:
        tables = [
            Table(name, MetaData(), schema=schema, autoload_with=conn)
            for schema, name in _user_id_tables(conn)
            if name not in _EXPLICIT
        ]
        # A table whose foreign keys point at another seeded table goes after it.
        tables.sort(key=lambda t: len(t.foreign_keys))
        n = 0
        for table in tables:
            for owner in owners:
                n += 1
                _seed_row(conn, table, n, user_id=owner)


def _counts(engine: Engine, owners: list[str]) -> dict[str, int]:
    """Rows per agno-keyed table for ``owners``."""
    with engine.connect() as conn:
        return {
            f"{schema}.{table}": conn.execute(
                text(
                    f'SELECT count(*) FROM "{schema}"."{table}" WHERE user_id = ANY(:o)'
                ),
                {"o": owners},
            ).scalar_one()
            for schema, table in _user_id_tables(conn)
        }


def _references(engine: Engine, principal_id: UUID) -> dict[str, int]:
    """Rows of every ixora table with a foreign key to ``principal_id``."""
    found: dict[str, int] = {}
    with engine.connect() as conn:
        for table in ixora_metadata.sorted_tables:
            for fk in table.foreign_keys:
                if fk.column is principals.c.id:
                    n = conn.execute(
                        select(func.count())
                        .select_from(table)
                        .where(fk.parent == principal_id)
                    ).scalar_one()
                    if n:
                        found[f"{table.name}.{fk.parent.name}"] = n
    return found


def _snapshot(engine: Engine) -> dict[str, int]:
    """Row counts of every table the removal may touch."""
    with engine.connect() as conn:
        names = [
            f"{s}.{t}"
            for s, t in conn.execute(
                text(
                    "SELECT table_schema, table_name FROM information_schema.tables "
                    "WHERE table_schema IN ('ixora', 'ai', 'public') "
                    "AND table_type = 'BASE TABLE'"
                )
            )
        ]
        return {
            name: conn.execute(text(f"SELECT count(*) FROM {name}")).scalar_one()
            for name in names
        }


_OWNERS = ["alice", "sa:alice-ci", "sa:alice-old", "bob", "sa:bob-ci"]


def _clean(engine: Engine, db: Any) -> None:
    """agno's tables are not truncated between tests: drop what this file adds."""
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {db.db_schema}.{db.span_table_name}"))
        for table in ("component_links", "component_configs", "components"):
            name = getattr(db, f"{table}_table_name")
            conn.execute(text(f"DELETE FROM {db.db_schema}.{name}"))
        for schema, table in _user_id_tables(conn):
            conn.execute(
                text(f'DELETE FROM "{schema}"."{table}" WHERE user_id = ANY(:o)'),
                {"o": _OWNERS},
            )
        conn.execute(text("DELETE FROM ixora_skills WHERE scope <> 'builtin'"))


@pytest.fixture
def world(
    service: PrincipalService,
    bound_engine: Engine,
    agno_db: Any,
    vault: Vault,
    vectors: str,
) -> Iterator[dict[str, Any]]:
    _clean(bound_engine, agno_db)
    root = _active(service, "root", "admin")
    alice = _active(service, "alice", "admin")
    service.reset("alice", hours=1, created_by=root.id)  # an unused code
    with bound_engine.begin() as tx:
        tx.execute(
            insert(principals).values(id=uuid4(), name="bob", created_by=alice.id)
        )
    bob = _active(service, "bob", "member")
    service.reset("bob", hours=1, created_by=alice.id)

    alice_dev = _connection(bound_engine, alice, "dev", True)
    alice_prod = _connection(bound_engine, alice, "prod", False)
    bob_dev = _connection(bound_engine, bob, "dev", True)

    tk = ToolkitsService(engine=bound_engine, vault=vault)
    header = {"Authorization": SecretStr("Bearer t0ken")}
    url = "https://93.184.216.34/mcp"
    tk.add(alice, name="gh", url=url, headers=header)
    tk.add(alice, name="shared", url=url, scope="instance", headers=header)
    tk.add(bob, name="gh", url=url, headers=header)

    tokens = {
        "alice-ci": _mint(agno_db, "alice-ci", "alice"),
        "alice-old": _mint(agno_db, "alice-old", "alice", revoked=True),
        "bob-ci": _mint(agno_db, "bob-ci", "bob"),
    }
    # Each account holds a role.
    with bound_engine.begin() as tx:
        tx.execute(
            text(
                f"INSERT INTO {service_account_roles.fullname} (account_id, role) "
                f"SELECT id, 'member' FROM {agno_db.db_schema}."
                f"{agno_db.service_accounts_table_name}"
            )
        )
    config = {"name": "x", "model": {"provider": "openai", "id": "gpt-4o"}}
    for cid, owner in (
        ("alice-agent", "alice"),
        ("alice-bot-agent", "sa:alice-ci"),
        ("bob-agent", "bob"),
        ("bob-agent2", "bob"),
    ):
        agno_db.create_component_with_config(
            component_id=cid,
            component_type=ComponentType.AGENT,
            name=cid,
            config=config,
            user_id=owner,
        )
    agno_db.create_component_with_config(
        component_id="bob-team",
        component_type=ComponentType.TEAM,
        name="bob-team",
        config=config,
        user_id="bob",
        links=[
            {
                "link_kind": "member",
                "link_key": "alice-agent",
                "child_component_id": "alice-agent",
                "child_version": 1,
                "position": 0,
            }
        ],
    )
    with bound_engine.begin() as tx:
        tx.execute(
            insert(agent_bindings),
            [
                # Bob's agent on alice's connection.
                {
                    "agent_id": "bob-agent",
                    "slot": "default",
                    "connection_id": alice_prod,
                    "bound_by": alice.id,
                },
                # Alice's agent on bob's connection.
                {
                    "agent_id": "alice-agent",
                    "slot": "default",
                    "connection_id": bob_dev,
                    "bound_by": bob.id,
                },
                # Bob's agent on bob's connection, bound by alice (an admin).
                {
                    "agent_id": "bob-agent2",
                    "slot": "default",
                    "connection_id": bob_dev,
                    "bound_by": alice.id,
                },
            ],
        )
        tx.execute(
            insert(agent_wiring),
            [
                {
                    "agent_id": "alice-agent",
                    "model": "openai:gpt-4o",
                    "model_set_by": alice.id,
                },
                {
                    "agent_id": "bob-agent",
                    "model": "openai:gpt-4o",
                    "model_set_by": alice.id,
                },
            ],
        )
        tx.execute(
            insert(model_catalog).values(model="openai:gpt-4o", added_by=alice.id)
        )
        tx.execute(
            insert(runtime_settings).values(
                key="default_model",
                value={"model": "openai:gpt-4o"},
                updated_by=alice.id,
            )
        )

    schedules = {}
    for label, owner, endpoint in (
        ("alice", "alice", "/agents/bob-agent/runs"),
        ("bob-on-alice", "bob", "/agents/alice-agent/runs"),
        ("bob", "bob", "/agents/bob-agent/runs"),
    ):
        schedules[label] = agno_db.create_schedule(
            Schedule(
                id=str(uuid4()),
                name=label,
                cron_expr="0 2 * * *",
                endpoint=endpoint,
                user_id=owner,
            ).to_dict()
        )["id"]

    store = SkillsStore(bound_engine)
    store.push({"SKILL.md": SKILL.format(name="mine")}, scope="personal", owner="alice")
    store.push({"SKILL.md": SKILL.format(name="mine")}, scope="personal", owner="bob")
    store.push(
        {"SKILL.md": SKILL.format(name="team")}, scope="instance", pushed_by="alice"
    )

    alice_ids = ["alice", "sa:alice-ci", "sa:alice-old"]
    _seed_agno(bound_engine, _OWNERS)
    with bound_engine.begin() as conn:
        trace_ids = dict(
            conn.execute(
                text(
                    f"SELECT user_id, trace_id FROM {agno_db.db_schema}."
                    f"{agno_db.trace_table_name} WHERE user_id IN ('alice', 'bob')"
                )
            ).all()
        )
        spans = Table(
            agno_db.span_table_name,
            MetaData(),
            schema=agno_db.db_schema,
            autoload_with=conn,
        )
        for n, owner in enumerate(("alice", "bob")):
            _seed_row(conn, spans, 900 + n, trace_id=trace_ids[owner])

    yield {
        "root": root,
        "alice": alice,
        "bob": bob,
        "tokens": tokens,
        "alice_ids": alice_ids,
        "bob_ids": ["bob", "sa:bob-ci"],
        "connections": (alice_dev, alice_prod, bob_dev),
        "schedules": schedules,
        "trace_ids": trace_ids,
        "toolkits": tk,
    }

    _clean(bound_engine, agno_db)


def test_a_dry_run_counts_and_changes_nothing(
    world: dict[str, Any], service: PrincipalService, bound_engine: Engine
) -> None:
    before = _snapshot(bound_engine)

    preview = service.remove("alice", world["root"], dry_run=True)

    assert _snapshot(bound_engine) == before
    assert preview.dry_run
    assert (preview.name, preview.role, preview.status) == ("alice", "admin", "active")
    assert role_store().roles_of("alice") == [role_slug("admin")]
    assert preview.connections == ["dev", "prod"]
    assert preview.service_accounts == ["alice-ci", "alice-old"]
    assert preview.toolkits == ["gh"]
    assert preview.reassigned_toolkits == ["shared"]
    assert preview.agents == ["alice-agent", "alice-bot-agent"]
    assert [(b.agent_id, b.connection) for b in preview.bindings] == [
        ("alice-agent", "bob/dev"),
        ("bob-agent", "prod"),
    ]
    assert preview.disabled_schedules == 1
    assert preview.rows["ixora.connections"] == 2
    assert preview.rows["ixora.principals"] == 1
    assert preview.rows["ai.agno_service_accounts"] == 2
    assert preview.rows["ixora.service_account_roles"] == 2  # revoked one too
    assert preview.rows["ai.agno_sessions"] == 3  # alice and her two accounts
    assert preview.rows["ai.removal_test_vectors"] == 3


def test_a_rotated_service_account_is_listed_once(
    world: dict[str, Any], service: PrincipalService, agno_db: Any
) -> None:
    """Rotation revokes a token and mints another under the same name: both
    rows go, and the plan names the account once."""
    old = _mint(agno_db, "alice-rot", "alice", revoked=True)
    new = _mint(agno_db, "alice-rot", "alice")

    preview = service.remove("alice", world["root"], dry_run=True)

    assert preview.service_accounts == ["alice-ci", "alice-old", "alice-rot"]
    assert {old, new} <= set(preview.token_hashes)
    assert preview.rows["ai.agno_service_accounts"] == 4


def test_removal_deletes_everything_of_the_user_and_nothing_else(
    world: dict[str, Any],
    service: PrincipalService,
    bound_engine: Engine,
    agno_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice, bob, root = world["alice"], world["bob"], world["root"]
    bob_before = _counts(bound_engine, world["bob_ids"])
    preview = service.remove("alice", root, dry_run=True)
    audit_before = _snapshot(bound_engine)["ixora.vault_audit"]
    monkeypatch.setattr(removal_mod, "get_vault", lambda: world["toolkits"]._vault)

    done = service.remove("alice", root, dry_run=False)

    assert not done.dry_run
    assert done.rows == preview.rows
    assert sorted(done.token_hashes) == sorted(
        [world["tokens"]["alice-ci"], world["tokens"]["alice-old"]]
    )
    assert {cid for cid, _ in done.pools} == set(world["connections"][:2])
    # Nothing of alice's is left, anywhere: her role assignment left agno's
    # role store, by root.
    assert service.get("alice") is None
    assert role_store().roles_of("alice") == []
    with bound_engine.connect() as conn:
        unassigned = conn.execute(
            text(
                "SELECT actor, before, after FROM ai.agno_authz_audit "
                "WHERE action = 'user.unassigned' AND target = 'alice'"
            )
        ).all()
    assert [tuple(row) for row in unassigned] == [("root", '["role:admin"]', "[]")]
    assert _references(bound_engine, alice.id) == {}
    assert set(_counts(bound_engine, world["alice_ids"]).values()) == {0}
    # Only bob's account still holds a role.
    with bound_engine.connect() as conn:
        assert conn.execute(
            text(
                f"SELECT sa.name FROM {service_account_roles.fullname} r JOIN "
                f"{agno_db.db_schema}.{agno_db.service_accounts_table_name} sa "
                "ON sa.id = r.account_id"
            )
        ).scalars().all() == ["bob-ci"]
    # bob's data is as it was.
    assert _counts(bound_engine, world["bob_ids"]) == bob_before
    with bound_engine.connect() as conn:
        assert conn.execute(
            select(connections.c.name).where(connections.c.owner_id == bob.id)
        ).scalars().all() == ["dev"]
        assert conn.execute(
            select(agent_bindings.c.agent_id, agent_bindings.c.bound_by)
        ).all() == [("bob-agent2", None)]
        assert conn.execute(
            select(agent_wiring.c.agent_id, agent_wiring.c.model_set_by)
        ).all() == [("bob-agent", None)]
        assert (
            conn.execute(
                select(principals.c.created_by).where(principals.c.id == bob.id)
            ).scalar_one()
            is None
        )
        assert conn.execute(select(model_catalog.c.added_by)).scalar_one() is None
        # The instance toolkit stays, as root's; bob's personal one stays.
        assert conn.execute(
            select(toolkits.c.name, toolkits.c.scope, toolkits.c.owner_id).order_by(
                toolkits.c.scope
            )
        ).all() == [("shared", "instance", root.id), ("gh", "personal", bob.id)]
        # The audit trail stays, with a row per deleted secret.
        deletes = (
            conn.execute(
                select(vault_audit.c.principal).where(
                    vault_audit.c.action == "delete",
                    vault_audit.c.purpose == "user.remove",
                )
            )
            .scalars()
            .all()
        )
        assert deletes == ["root"] * done.rows["ixora.vault_secrets"]
        assert (
            conn.execute(select(func.count()).select_from(vault_audit)).scalar_one()
            > audit_before
        )
        components = (
            conn.execute(
                text(
                    f"SELECT component_id FROM {agno_db.db_schema}."
                    f"{agno_db.components_table_name} ORDER BY 1"
                )
            )
            .scalars()
            .all()
        )
        assert components == ["bob-agent", "bob-agent2", "bob-team"]
        links = conn.execute(
            text(
                f"SELECT count(*) FROM {agno_db.db_schema}."
                f"{agno_db.component_links_table_name}"
            )
        ).scalar_one()
        assert links == 0
        spans = (
            conn.execute(
                text(
                    f"SELECT trace_id FROM {agno_db.db_schema}.{agno_db.span_table_name}"
                )
            )
            .scalars()
            .all()
        )
        assert spans == [world["trace_ids"]["bob"]]
        skills = conn.execute(
            text(
                "SELECT name, scope, user_id FROM ixora_skills "
                "WHERE scope <> 'builtin' ORDER BY name"
            )
        ).all()
        assert skills == [("mine", "personal", "bob"), ("team", "instance", None)]
    enabled = {
        label: agno_db.get_schedule(sid) for label, sid in world["schedules"].items()
    }
    assert enabled["alice"] is None
    assert enabled["bob-on-alice"]["enabled"] is False
    assert (
        enabled["bob-on-alice"]["disabled_reason"]
        == "target_archived:agent:alice-agent"
    )
    assert enabled["bob"]["enabled"] is True
    # The moved header still decrypts, now sealed under root.
    with bound_engine.connect() as conn:
        shared_id = conn.execute(
            select(toolkits.c.id).where(toolkits.c.name == "shared")
        ).scalar_one()
    shared = world["toolkits"].by_id(shared_id)
    assert world["toolkits"].reveal_headers(shared, actor=root) == {
        "Authorization": "Bearer t0ken"
    }
    # The name is free again.
    assert (
        service.invite("alice", "member", hours=1, created_by=root.id).name == "alice"
    )


def test_refusals(
    service: PrincipalService, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _active(service, "root", "admin")
    admin = _active(service, "admin", "admin")

    def refusal(name: str, actor: Principal) -> tuple[int, str]:
        with pytest.raises(ApiError) as exc:
            service.remove(name, actor, dry_run=True)
        return exc.value.status_code, exc.value.error_id

    assert refusal("nobody", root) == (404, "user_not_found")
    assert refusal("local", root) == (404, "user_not_found")
    assert refusal("root", root) == (409, "cannot_remove_self")
    # An actor that is not itself an active admin row: root is the last one.
    outsider = Principal(uuid4(), "ops", "admin", True)
    with bound_engine.begin() as tx:
        tx.execute(
            principals.update()
            .where(principals.c.name == "admin")
            .values(disabled_at=func.now())
        )
    assert refusal("root", outsider) == (409, "last_admin")

    monkeypatch.setattr(
        removal_mod,
        "settings",
        SimpleNamespace(auth=SimpleNamespace(admin_token_sha256="a" * 64)),
    )
    assert refusal("admin", root) == (409, "bootstrap_admin")
    monkeypatch.setattr(
        removal_mod,
        "settings",
        SimpleNamespace(auth=SimpleNamespace(admin_token_sha256=None)),
    )
    assert service.remove("admin", root, dry_run=False).rows == {
        "ixora.one_time_codes": 1,
        "ixora.principals": 1,
        "ixora.sign_in_keys": 1,
    }
    assert admin.name not in [u.name for u in service.list_users()]


def _secret(engine: Engine, owner: Principal, name: str) -> UUID:
    secret_id = uuid4()
    with engine.begin() as tx:
        tx.execute(
            insert(vault_secrets).values(
                id=secret_id,
                owner_id=owner.id,
                kind="agent.source.secret",
                name=name,
                ciphertext=b"sealed",
                key_id="k1",
            )
        )
    return secret_id


def _agent_owned(
    engine: Engine,
    owner: Principal,
    agent_id: str,
    source: str,
    type_: str,
    secret_ids: dict[str, UUID],
) -> UUID:
    """An agent-owned connection of ``agent_id``'s ``source`` (an ibmi one
    with its password), holding ``secret_ids``."""
    if type_ == "ibmi":
        connection_id = _connection(engine, owner, f"{agent_id}.{source}", False)
        values: dict[str, Any] = {}
    else:
        connection_id = uuid4()
        values = {
            "id": connection_id,
            "type": type_,
            "owner_id": owner.id,
            "name": f"{agent_id}.{source}",
        }
    with engine.begin() as tx:
        if values:
            tx.execute(insert(connections).values(**values))
        tx.execute(
            connections.update()
            .where(connections.c.id == connection_id)
            .values(
                agent_id=agent_id,
                agent_source=source,
                secret_ids={n: str(i) for n, i in secret_ids.items()},
            )
        )
    return connection_id


def _source(
    engine: Engine, agent_id: str, source: str, type_: str, connection: UUID, by: Any
) -> None:
    with engine.begin() as tx:
        tx.execute(
            insert(agent_sources).values(
                agent_id=agent_id,
                source=source,
                type=type_,
                connection_id=connection,
                applied_by=by.id,
            )
        )


def _password(engine: Engine, connection_id: UUID) -> UUID:
    with engine.connect() as conn:
        return conn.execute(
            select(connections.c.password_secret_id).where(
                connections.c.id == connection_id
            )
        ).scalar_one()


def test_removal_takes_the_ixora_v3_sources_of_the_removed_agents(
    world: dict[str, Any],
    service: PrincipalService,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """alice's agent has two inline sources: one connection is hers, one
    bob's (an admin applied it last). Both go with her agent, rows first;
    bob's own agent keeps its source row, with the reference to alice as its
    applier cleared."""
    monkeypatch.setattr(removal_mod, "get_vault", lambda: world["toolkits"]._vault)
    alice, bob = world["alice"], world["bob"]
    hers = _secret(bound_engine, alice, "alice-agent/SHOP_PASSWORD")
    his = _secret(bound_engine, bob, "alice-agent/FIN_PASSWORD")
    kept = _secret(bound_engine, bob, "bob-agent/BOB_PASSWORD")
    shop = _agent_owned(
        bound_engine, alice, "alice-agent", "shop", "postgres", {"SHOP_PASSWORD": hers}
    )
    fin = _agent_owned(
        bound_engine, bob, "alice-agent", "fin", "ibmi", {"FIN_PASSWORD": his}
    )
    main = _agent_owned(
        bound_engine, bob, "bob-agent", "main", "postgres", {"BOB_PASSWORD": kept}
    )
    fin_password = _password(bound_engine, fin)
    with bound_engine.begin() as tx:
        tx.execute(
            insert(agent_bindings).values(
                agent_id="alice-agent", slot="fin", connection_id=fin, bound_by=bob.id
            )
        )
    _source(bound_engine, "alice-agent", "shop", "postgres", shop, alice)
    _source(bound_engine, "alice-agent", "fin", "ibmi", fin, bob)
    _source(bound_engine, "bob-agent", "main", "postgres", main, alice)

    preview = service.remove("alice", world["root"], dry_run=True)
    assert preview.rows["ixora.agent_sources"] == 2
    assert preview.toolbox_agents == ["alice-agent"]

    done = service.remove("alice", world["root"], dry_run=False)

    assert (fin, 1) in done.pools
    with bound_engine.connect() as conn:
        left = conn.execute(
            select(agent_sources.c.agent_id, agent_sources.c.applied_by)
        ).all()
        assert left == [("bob-agent", None)]
        assert set(
            conn.execute(
                select(connections.c.agent_id).where(connections.c.agent_id.isnot(None))
            ).scalars()
        ) == {"bob-agent"}
        secrets = set(conn.execute(select(vault_secrets.c.id)).scalars())
        assert {hers, his, fin_password}.isdisjoint(secrets)
        assert kept in secrets


def test_removal_forgets_other_agents_sources_that_use_the_users_values(
    world: dict[str, Any],
    service: PrincipalService,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bob (say an admin) applied alice's v3 agent last: he owns two of its
    connections. Removing bob forgets that agent's sources (rows, then
    connections and secrets) instead of leaving rows that hold deleted
    connections and a child on his values; alice applies it again."""
    monkeypatch.setattr(removal_mod, "get_vault", lambda: world["toolkits"]._vault)
    alice, bob = world["alice"], world["bob"]
    hers = _secret(bound_engine, alice, "alice-agent/SHOP_PASSWORD")
    his = _secret(bound_engine, bob, "alice-agent/SALES_PASSWORD")
    shop = _agent_owned(
        bound_engine, alice, "alice-agent", "shop", "postgres", {"SHOP_PASSWORD": hers}
    )
    sales = _agent_owned(
        bound_engine, bob, "alice-agent", "sales", "mysql", {"SALES_PASSWORD": his}
    )
    fin = _agent_owned(bound_engine, bob, "alice-agent", "fin", "ibmi", {})
    fin_password = _password(bound_engine, fin)
    _source(bound_engine, "alice-agent", "shop", "postgres", shop, alice)
    _source(bound_engine, "alice-agent", "sales", "mysql", sales, bob)
    _source(bound_engine, "alice-agent", "fin", "ibmi", fin, bob)

    preview = service.remove("bob", world["root"], dry_run=True)
    assert preview.sources_forgotten == ["alice-agent"]
    assert preview.toolbox_agents == ["alice-agent"]
    assert preview.rows["ixora.agent_sources"] == 3

    done = service.remove("bob", world["root"], dry_run=False)
    assert done.sources_forgotten == ["alice-agent"]
    with bound_engine.connect() as conn:
        assert (
            conn.execute(select(func.count()).select_from(agent_sources)).scalar_one()
            == 0
        )
        assert (
            conn.execute(
                select(func.count()).where(connections.c.agent_id.isnot(None))
            ).scalar_one()
            == 0
        )
        secrets = set(conn.execute(select(vault_secrets.c.id)).scalars())
        assert {hers, his, fin_password}.isdisjoint(secrets)


def test_removal_reassigns_the_instance_connections_the_user_added(
    world: dict[str, Any],
    service: PrincipalService,
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An instance connection outlives the admin who added it: it becomes
    the remover's, with its secrets sealed again under them, same ids."""
    vault = world["toolkits"]._vault
    monkeypatch.setattr(removal_mod, "get_vault", lambda: vault)
    alice, root = world["alice"], world["root"]
    connection_id = uuid4()
    secret = vault.put(
        owner_id=alice.id,
        kind="connection.secret",
        name=f"{connection_id}/CRM_PASSWORD",
        value=SecretStr("crm-pass"),
        bound={"connection": str(connection_id), "document": "d"},
    )
    with bound_engine.begin() as tx:
        tx.execute(
            insert(connections).values(
                id=connection_id,
                type="postgres",
                scope="instance",
                owner_id=alice.id,
                name="crm",
                config={"host": "db.example.com", "password": "${CRM_PASSWORD}"},
                secret_ids={"CRM_PASSWORD": str(secret.id)},
            )
        )

    done = service.remove("alice", root, dry_run=False)

    assert "crm" not in done.connections
    with bound_engine.connect() as conn:
        owner = conn.execute(
            select(connections.c.owner_id).where(connections.c.id == connection_id)
        ).scalar_one()
        assert owner == root.id
        sealed = conn.execute(
            select(vault_secrets.c.owner_id).where(vault_secrets.c.id == secret.id)
        ).scalar_one()
        assert sealed == root.id
    assert vault.reveal(secret.id, purpose="test").get_secret_value() == "crm-pass"
