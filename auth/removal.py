"""Remove a user and everything stored for them (``DELETE /auth/users/{name}``).

One transaction on the one database the platform uses, in this order:

1. The roles lock (:data:`auth.roles.ROLES_LOCK_KEY`), the user's row, locked,
   and the refusals: an unknown user (404), the caller themselves, the last
   active admin, and ``admin`` while ``IXORA_ADMIN_TOKEN_SHA256`` is set (the
   next boot would re-create it and its key).
2. Instance toolkits and instance connections the user added stay: each is
   recorded as the caller's, and its secrets are sealed again under the
   caller (the vault binds a secret to its owner; a connection's keep their
   ids).
3. The ``ixora`` schema: the user's stored agents' model overrides, the MCP
   tools of their agents and teams, their
   sources (the ``agent_sources`` rows, then the agent-owned connections
   whoever owns them, with their passwords and source secrets), the sources of
   other users' ixora/v3 agents that hold a connection the user owns (an
   admin who applied a member's agent last owns its connections; that agent
   needs an apply with its secrets again; its other sources stay), their
   personal connections,
   personal toolkits, vault secrets (a ``vault_audit`` row
   each; the audit trail stays), sign-in keys, one-time codes, and the role
   rows of the service accounts they ever owned. Every other reference to the
   user (who invited or set something) becomes NULL.
4. agno's tables and the other tables keyed by an agno ``user_id``, for the
   user's name and each ``sa:<name>`` of a service account they ever owned:
   the stored agents, teams and workflows they own (links, versions, and the
   schedules of others aimed at them, which are disabled as agno does), the
   spans of their traces, then every base table with a text ``user_id`` column
   outside ``ixora``: sessions, runs, memories, learnings, traces, schedules,
   approvals, service accounts, personal skills, knowledge contents and
   vector rows, and whatever else agno or a knowledge base keys that way.
5. The user's row. The name is free for a new invite.

After a real removal commits, the Toolbox processes of the removed agents
stop, and the user's role assignment leaves agno's role
store (one ``user.unassigned`` row on agno's change trail); a failure there is
logged, not answered.

A dry run runs the same statements and rolls back, so its counts are the
removal's own; it seals nothing again. The caller evicts the process state
after a real removal: service-account tokens from agno's verifier cache and
the Mapepire pools of the removed connections (:attr:`Removal.token_hashes`,
:attr:`Removal.pools`).

A run already in flight for the user can still write its session after the
removal commits. A request in flight can also write a schedule under the freed
name; a schedule older than its owner never fires (:mod:`app._schedule_owner`),
so it cannot run as the next user or account given that name.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from agno.db.schemas.scheduler import build_run_endpoint
from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from pydantic import SecretStr
from sqlalchemy import and_, delete, insert, or_, select, text, tuple_, update
from sqlalchemy.engine import Connection, Engine

from app.errors import ApiError
from auth import service_accounts as sa
from auth.principals import (
    BOOTSTRAP_ADMIN,
    Principal,
    PrincipalService,
    Status,
    _owned_connections,
    _refuse_last_admin,
    _status,
)
from auth.audit import record
from auth.roles import lock_roles, role_name, role_slug, role_store
from config import settings
from db.session import get_postgres_db
from vault import Vault, VaultError, VaultUnavailable, get_vault
from db.tables import (
    SCHEMA,
    agent_sources,
    agent_wiring,
    connections,
    ixora_metadata,
    mcp_tools,
    one_time_codes,
    principals,
    run_overrides,
    service_account_roles,
    sign_in_keys,
    toolkits,
    vault_audit,
    vault_secrets,
)

logger = logging.getLogger(__name__)

# ``vault_audit.purpose`` of what a removal does to the vault.
PURPOSE = "user.remove"

# The ``ixora`` columns that make a row the user's: the rows go. Every other
# foreign key to principals only records who did something: it becomes NULL.
_OWNED = (
    sign_in_keys.c.principal_id,
    one_time_codes.c.principal_id,
    vault_secrets.c.owner_id,
    connections.c.owner_id,
    toolkits.c.owner_id,
    run_overrides.c.caller_id,
)

# Base tables keyed by an agno user id (text), outside the ixora schema.
_USER_ID_TABLES = text(
    "SELECT c.table_schema, c.table_name FROM information_schema.columns c "
    "JOIN information_schema.tables t "
    "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
    "WHERE c.column_name = 'user_id' AND t.table_type = 'BASE TABLE' "
    "AND c.data_type IN ('text', 'character varying') "
    "AND c.table_schema NOT IN ('pg_catalog', 'information_schema', :ixora) "
    "ORDER BY c.table_schema, c.table_name"
)


@dataclass(frozen=True)
class Removal:
    """What a removal deleted, or a dry run would delete."""

    name: str
    # None when the user held no role.
    role: str | None
    status: Status
    dry_run: bool
    connections: list[str]
    service_accounts: list[str]
    toolkits: list[str]
    # Stored agents, teams and workflows the user (or their accounts) owned.
    agents: list[str]
    # Instance toolkits the user added, now recorded as the caller's.
    reassigned_toolkits: list[str]
    # Other people's schedules aimed at the removed agents, now disabled.
    disabled_schedules: int
    # Rows deleted per table (``schema.table``), only tables with any.
    rows: dict[str, int]
    # For the caller's eviction after a real removal.
    token_hashes: list[str] = field(default_factory=list)
    pools: list[tuple[UUID, int]] = field(default_factory=list)
    # Removed agents that ran a Toolbox process; the caller stops theirs and
    # every one that holds a connection in ``pools``.
    toolbox_agents: list[str] = field(default_factory=list)
    # Other users' ixora/v3 agents whose sources went, because they used a
    # secret or a managed connection of the user; each needs an apply again.
    sources_forgotten: list[str] = field(default_factory=list)


def _stop_toolbox(name: str, removal: Removal) -> None:
    """Stop the removed agents' Toolbox processes and every one that holds
    a connection the removal deletes; a failure is logged."""
    from toolbox.service import get_supervisor

    agents = set(removal.toolbox_agents)
    held = {str(connection_id) for connection_id, _ in removal.pools}
    try:
        get_supervisor().stop(
            lambda key: key.agent_id in agents or bool(held & key.connection_ids())
        )
    except Exception:
        logger.exception("Removing %s: stopping their Toolbox processes failed", name)


class _Rollback(Exception):
    """Ends a dry run's transaction, carrying its result out."""

    def __init__(self, removal: Removal) -> None:
        self.removal = removal


def remove_user(
    engine: Engine,
    name: str,
    actor: Principal,
    *,
    dry_run: bool,
    vault: Vault | None = None,
) -> Removal:
    """Remove ``name`` for ``actor`` (an admin); see the module docs.
    ``vault`` re-seals moved toolkit headers (default: the process vault)."""
    try:
        with engine.begin() as tx:
            removal = _remove(tx, name, actor, dry_run=dry_run, vault=vault)
            if dry_run:
                raise _Rollback(removal)
            # Before the deletes commit: no process keeps serving the values.
            _stop_toolbox(name, removal)
            record(
                tx,
                "user.remove",
                actor=actor.name,
                via=actor.via,
                target=name,
                detail={
                    "service_accounts": removal.service_accounts,
                    "rows": removal.rows,
                },
            )
    except _Rollback as done:
        return done.removal
    # Again once the rows are gone: a run may have started one meanwhile.
    _stop_toolbox(name, removal)
    if removal.role is not None:
        try:
            role_store().unassign(
                name, role_slug(removal.role), actor=actor.via or actor.name
            )
        except Exception:
            logger.exception(
                "Removed %s, but dropping their role assignment failed", name
            )
    return removal


def _remove(
    tx: Connection,
    name: str,
    actor: Principal,
    *,
    dry_run: bool,
    vault: Vault | None,
) -> Removal:
    lock_roles(tx)
    row = PrincipalService._row(tx, name)
    user_id: UUID = row.id
    if user_id == actor.id:
        raise ApiError(
            409,
            "cannot_remove_self",
            "You cannot remove yourself. Ask another admin to remove you.",
        )
    if name == BOOTSTRAP_ADMIN and settings.auth.admin_token_sha256:
        raise ApiError(
            409,
            "bootstrap_admin",
            f"{name} is the bootstrap user: IXORA_ADMIN_TOKEN_SHA256 would "
            "re-create it and its sign-in key at the next boot. Unset the "
            "variable and restart the API first.",
        )
    _refuse_last_admin(tx, row, name)

    rows: dict[str, int] = {}

    def count(table: str, n: int) -> None:
        if n:
            rows[table] = rows.get(table, 0) + n

    db = get_postgres_db()
    accounts = _accounts(tx, name)
    agno_ids = [name, *(f"{SERVICE_ACCOUNT_PRINCIPAL_PREFIX}{n}" for n, _ in accounts)]
    owned_agents = _owned_components(tx, db, agno_ids)
    agent_ids = [cid for cid, _ in owned_agents if not _code_defined(cid)]
    reassigned = _reassign_instance_toolkits(
        tx, user_id, actor, dry_run=dry_run, vault=vault
    )
    _reassign_instance_connections(tx, user_id, actor, dry_run=dry_run, vault=vault)
    owned_connections = _owned_connections(tx, user_id)
    connection_ids = [c.id for c in owned_connections]

    count(
        agent_wiring.fullname,
        tx.execute(
            delete(agent_wiring).where(agent_wiring.c.agent_id.in_(agent_ids))
        ).rowcount,
    )
    published = {(cid, kind) for cid, kind in owned_agents}
    count(
        mcp_tools.fullname,
        tx.execute(
            delete(mcp_tools).where(
                tuple_(mcp_tools.c.component_id, mcp_tools.c.kind).in_(published)
            )
        ).rowcount,
    )
    # Their runs' overrides, and the override rows of their agents' runs.
    count(
        run_overrides.fullname,
        tx.execute(
            delete(run_overrides).where(
                or_(
                    run_overrides.c.caller_id == user_id,
                    run_overrides.c.agent_id.in_(agent_ids),
                )
            )
        ).rowcount,
    )
    # Before the user's connections go: other agents that use them.
    dependent = _dependent_agents(tx, user_id, agent_ids)
    sources = _remove_sources(tx, user_id, agent_ids, dependent, count)
    count(
        connections.fullname,
        tx.execute(
            delete(connections).where(connections.c.owner_id == user_id)
        ).rowcount,
    )
    personal = tx.execute(
        delete(toolkits)
        .where(toolkits.c.owner_id == user_id, toolkits.c.scope == "personal")
        .returning(toolkits.c.name)
    ).scalars()
    toolkit_names = sorted(personal)
    count(toolkits.fullname, len(toolkit_names))
    secrets = (
        tx.execute(
            delete(vault_secrets)
            .where(
                or_(
                    vault_secrets.c.owner_id == user_id,
                    vault_secrets.c.id.in_(sources.secrets),
                )
            )
            .returning(vault_secrets.c.id)
        )
        .scalars()
        .all()
    )
    count(vault_secrets.fullname, len(secrets))
    for secret_id in secrets:
        tx.execute(
            insert(vault_audit).values(
                secret_id=secret_id,
                action="delete",
                principal=actor.name,
                via=actor.via,
                purpose=PURPOSE,
                outcome="ok",
            )
        )
    for table in (sign_in_keys, one_time_codes):
        count(
            table.fullname,
            tx.execute(delete(table).where(table.c.principal_id == user_id)).rowcount,
        )
    _clear_references(tx, user_id)

    # The role rows of their service accounts, before the accounts go.
    count(service_account_roles.fullname, sa.drop_roles(tx, name))

    # agno, and every other table keyed by an agno user id.
    disabled = _remove_components(tx, db, owned_agents, count)
    _remove_spans(tx, db, agno_ids, count)
    for schema, table in tx.execute(_USER_ID_TABLES, {"ixora": SCHEMA}).all():
        quoted = _quoted(tx, schema, table)
        count(
            f"{schema}.{table}",
            tx.execute(
                text(f"DELETE FROM {quoted} WHERE user_id = ANY(:ids)"),
                {"ids": agno_ids},
            ).rowcount,
        )

    tx.execute(delete(principals).where(principals.c.id == user_id))
    count(principals.fullname, 1)
    return Removal(
        name=name,
        role=role_name(row.role_slug),
        status=_status(row),
        dry_run=dry_run,
        connections=[c.name for c in owned_connections],
        service_accounts=sorted({n for n, _ in accounts}),
        toolkits=toolkit_names,
        agents=sorted(cid for cid, _ in owned_agents),
        reassigned_toolkits=reassigned,
        disabled_schedules=disabled,
        rows=dict(sorted(rows.items())),
        token_hashes=[token_hash for _, token_hash in accounts],
        pools=[
            *((c.id, c.credential_version) for c in owned_connections),
            *(p for p in sources.pools if p[0] not in set(connection_ids)),
        ],
        toolbox_agents=sources.toolbox_agents,
        sources_forgotten=dependent,
    )


@dataclass
class _Sources:
    # Vault secrets to delete: the source values and the managed passwords.
    secrets: set[UUID]
    pools: list[tuple[UUID, int]]
    toolbox_agents: list[str]


def _dependent_agents(tx: Connection, user_id: UUID, agent_ids: list[str]) -> list[str]:
    """Other users' agents with an ixora/v3 source whose connection the user
    owns (an agent-owned one they applied last): their sources go with the
    user, so no row holds a deleted connection and no child runs on the
    removed user's values."""
    return sorted(
        set(
            tx.execute(
                select(agent_sources.c.agent_id)
                .join(connections, connections.c.id == agent_sources.c.connection_id)
                .where(
                    connections.c.owner_id == user_id,
                    agent_sources.c.agent_id.not_in(agent_ids),
                )
            ).scalars()
        )
    )


def _remove_sources(
    tx: Connection,
    user_id: UUID,
    agent_ids: list[str],
    dependent: list[str],
    count: Callable[[str, int], None],
) -> _Sources:
    """The ixora/v3 sources that go with the user: every ``agent_sources``
    row of the user's own agents, and of a ``dependent`` agent only the rows
    whose connection the user owns (first: the foreign key restricts); then
    the agent-owned connections of those rows. A dependent agent's other
    sources stay, and the run guard refuses the one that is gone
    (``source_connection_gone``). Returns the secrets the caller deletes with
    the user's own."""
    theirs = select(connections.c.id).where(connections.c.owner_id == user_id)
    rows = tx.execute(
        delete(agent_sources)
        .where(
            or_(
                agent_sources.c.agent_id.in_(agent_ids),
                and_(
                    agent_sources.c.agent_id.in_(dependent),
                    agent_sources.c.connection_id.in_(theirs),
                ),
            )
        )
        .returning(agent_sources.c.agent_id, agent_sources.c.type)
    ).all()
    count(agent_sources.fullname, len(rows))
    owned = tx.execute(
        select(
            connections.c.id,
            connections.c.credential_version,
            connections.c.password_secret_id,
            connections.c.secret_ids,
            connections.c.type,
        ).where(
            or_(
                connections.c.agent_id.in_(agent_ids),
                and_(
                    connections.c.agent_id.in_(dependent),
                    connections.c.owner_id == user_id,
                ),
            )
        )
    ).all()
    ids = [m.id for m in owned]
    count(
        connections.fullname,
        tx.execute(delete(connections).where(connections.c.id.in_(ids))).rowcount,
    )
    secrets = {UUID(str(i)) for m in owned for i in (m.secret_ids or {}).values()}
    secrets |= {m.password_secret_id for m in owned if m.password_secret_id}
    return _Sources(
        secrets=secrets,
        pools=[(m.id, m.credential_version) for m in owned if m.type == "ibmi"],
        toolbox_agents=sorted({r.agent_id for r in rows if r.type != "ibmi"}),
    )


def _quoted(tx: Connection, schema: str, table: str) -> str:
    preparer = tx.dialect.identifier_preparer
    return f"{preparer.quote_schema(schema)}.{preparer.quote(table)}"


def _accounts(tx: Connection, owner_name: str) -> list[tuple[str, str]]:
    """``(name, token_hash)`` of every service account ``owner_name`` ever
    owned, revoked ones included."""
    table = sa._accounts_table(tx)
    if table is None:
        return []
    rows = tx.execute(
        text(f"SELECT name, token_hash FROM {table} WHERE user_id = :owner"),
        {"owner": owner_name},
    )
    return [(n, token_hash) for n, token_hash in rows]


def _code_defined(component_id: str) -> bool:
    """A code-defined agent keeps its wiring: a stored component that shared
    its id is not the agent the wiring serves (``app.manifest.guard``)."""
    from runtime.agents import code_components

    return bool(code_components(component_id))


def _owned_components(
    tx: Connection, db: Any, owners: list[str]
) -> list[tuple[str, str]]:
    """``(component_id, component_type)`` of the stored components ``owners`` own."""
    table = sa._existing(tx, db.db_schema, db.components_table_name)
    if table is None:
        return []
    rows = tx.execute(
        text(
            f"SELECT component_id, component_type FROM {table} "
            "WHERE user_id = ANY(:owners) ORDER BY component_id FOR UPDATE"
        ),
        {"owners": owners},
    )
    return [(cid, ctype) for cid, ctype in rows]


def _remove_components(
    tx: Connection,
    db: Any,
    owned: list[tuple[str, str]],
    count: Callable[[str, int], None],
) -> int:
    """Delete the components' links, versions and rows, in agno's hard-delete
    order, and disable the schedules aimed at them; returns how many."""
    if not owned:
        return 0
    ids = [cid for cid, _ in owned]
    schema = db.db_schema
    links = sa._existing(tx, schema, db.component_links_table_name)
    if links is not None:
        count(
            f"{schema}.{db.component_links_table_name}",
            tx.execute(
                text(
                    f"DELETE FROM {links} WHERE parent_component_id = ANY(:ids) "
                    "OR child_component_id = ANY(:ids)"
                ),
                {"ids": ids},
            ).rowcount,
        )
    configs = sa._existing(tx, schema, db.component_configs_table_name)
    if configs is not None:
        count(
            f"{schema}.{db.component_configs_table_name}",
            tx.execute(
                text(f"DELETE FROM {configs} WHERE component_id = ANY(:ids)"),
                {"ids": ids},
            ).rowcount,
        )
    components = sa._existing(tx, schema, db.components_table_name)
    if components is not None:
        count(
            f"{schema}.{db.components_table_name}",
            tx.execute(
                text(f"DELETE FROM {components} WHERE component_id = ANY(:ids)"),
                {"ids": ids},
            ).rowcount,
        )
    schedules = sa._existing(tx, schema, db.schedules_table_name)
    if schedules is None:
        return 0
    disabled = 0
    for cid, ctype in owned:
        endpoint = build_run_endpoint(ctype, cid)
        disabled += tx.execute(
            text(
                f"UPDATE {schedules} SET enabled = false, disabled_reason = :reason, "
                "updated_at = extract(epoch FROM now())::bigint "
                "WHERE enabled AND ((target_type = :type AND target_id = :id) "
                "OR endpoint = ANY(:endpoints))"
            ),
            {
                "reason": f"target_archived:{ctype}:{cid}",
                "type": ctype,
                "id": cid,
                "endpoints": [endpoint, f"{endpoint}/"],
            },
        ).rowcount
    return disabled


def _remove_spans(
    tx: Connection, db: Any, owners: list[str], count: Callable[[str, int], None]
) -> None:
    """Spans reference their trace without a cascade: they go first."""
    schema = db.db_schema
    spans = sa._existing(tx, schema, db.span_table_name)
    traces = sa._existing(tx, schema, db.trace_table_name)
    if spans is None or traces is None:
        return
    count(
        f"{schema}.{db.span_table_name}",
        tx.execute(
            text(
                f"DELETE FROM {spans} WHERE trace_id IN "
                f"(SELECT trace_id FROM {traces} WHERE user_id = ANY(:owners))"
            ),
            {"owners": owners},
        ).rowcount,
    )


def _clear_references(tx: Connection, user_id: UUID) -> None:
    """NULL every foreign key to the user that only records who acted."""
    for table in ixora_metadata.sorted_tables:
        for fk in table.foreign_keys:
            owned = any(fk.parent is column for column in _OWNED)
            if fk.column is principals.c.id and not owned:
                tx.execute(
                    update(table)
                    .where(fk.parent == user_id)
                    .values({fk.parent.name: None})
                )


def _reassign_instance_toolkits(
    tx: Connection,
    user_id: UUID,
    actor: Principal,
    *,
    dry_run: bool,
    vault: Vault | None,
) -> list[str]:
    """Record the instance toolkits the user added as the caller's, their
    header values sealed again under the caller. The user's copies of those
    values go with the user's other secrets."""
    from toolkits.service import HEADER_KIND

    instance = tx.execute(
        select(toolkits.c.id, toolkits.c.name)
        .where(toolkits.c.owner_id == user_id, toolkits.c.scope == "instance")
        .order_by(toolkits.c.name)
        .with_for_update()
    ).all()
    if not instance:
        return []
    tx.execute(
        update(toolkits)
        .where(toolkits.c.id.in_([t.id for t in instance]))
        .values(owner_id=actor.id)
    )
    if dry_run:
        return [t.name for t in instance]
    prefixes = tuple(f"{t.id}/" for t in instance)
    headers = [
        s
        for s in tx.execute(
            select(
                vault_secrets.c.id,
                vault_secrets.c.name,
                vault_secrets.c.bound,
            ).where(
                vault_secrets.c.owner_id == user_id,
                vault_secrets.c.kind == HEADER_KIND,
            )
        )
        if s.name.startswith(prefixes)
    ]
    try:
        for secret in headers:
            vault = vault or get_vault()
            value: SecretStr = vault.reveal(
                secret.id, purpose=PURPOSE, actor=actor.name, via=actor.via
            )
            vault.put(
                owner_id=actor.id,
                kind=HEADER_KIND,
                name=secret.name,
                value=value,
                bound=secret.bound,
                actor=actor.name,
                via=actor.via,
                conn=tx,
            )
    except VaultUnavailable as exc:
        raise ApiError(503, "vault_unavailable", str(exc)) from None
    except VaultError as exc:
        raise ApiError(
            409,
            "credential_unreadable",
            f"A header value of an instance toolkit this user added cannot be "
            f"moved to you: {exc}",
        ) from None
    return [t.name for t in instance]


def _reassign_instance_connections(
    tx: Connection,
    user_id: UUID,
    actor: Principal,
    *,
    dry_run: bool,
    vault: Vault | None,
) -> list[str]:
    """Record the instance connections the user added as the caller's, each
    secret sealed again under the caller with the same id (agents and their
    stored versions keep naming the connection and its values)."""
    instance = tx.execute(
        select(
            connections.c.id,
            connections.c.name,
            connections.c.password_secret_id,
            connections.c.secret_ids,
        )
        .where(connections.c.owner_id == user_id, connections.c.scope == "instance")
        .order_by(connections.c.name)
        .with_for_update()
    ).all()
    if not instance:
        return []
    tx.execute(
        update(connections)
        .where(connections.c.id.in_([c.id for c in instance]))
        .values(owner_id=actor.id)
    )
    if dry_run:
        return [c.name for c in instance]
    held = {UUID(str(i)) for c in instance for i in (c.secret_ids or {}).values()}
    held |= {c.password_secret_id for c in instance if c.password_secret_id}
    secrets = tx.execute(
        select(
            vault_secrets.c.id,
            vault_secrets.c.kind,
            vault_secrets.c.name,
            vault_secrets.c.bound,
        ).where(vault_secrets.c.id.in_(held))
    ).all()
    try:
        for secret in secrets:
            vault = vault or get_vault()
            value: SecretStr = vault.reveal(
                secret.id, purpose=PURPOSE, actor=actor.name, via=actor.via
            )
            vault.put(
                owner_id=actor.id,
                kind=secret.kind,
                name=secret.name,
                value=value,
                bound=secret.bound,
                secret_id=secret.id,
                actor=actor.name,
                via=actor.via,
                conn=tx,
            )
    except VaultUnavailable as exc:
        raise ApiError(503, "vault_unavailable", str(exc)) from None
    except VaultError as exc:
        raise ApiError(
            409,
            "credential_unreadable",
            f"A value of an instance connection this user added cannot be "
            f"moved to you: {exc}",
        ) from None
    return [c.name for c in instance]
