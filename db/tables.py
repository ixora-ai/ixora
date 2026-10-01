"""Ixora-owned tables in the Postgres schema ``ixora`` (agno keeps its own).

Principals (people) with their sign-in keys and one-time codes, the auth audit
trail, the vault
(encrypted secrets and their audit trail), stored IBM i connections, toolkits
(external MCP servers), per-agent wiring (profile-slot bindings and model
overrides), model providers, the models admins add to the catalog, and the
runtime settings admins change without a restart (the default model). UUID
primary keys are generated in Python so a row's id is known before its INSERT:
the vault binds each ciphertext to its row id.

The database stores a fingerprint of these definitions (``schema_version``).
:func:`ensure_ixora_tables` runs at boot: when the stored fingerprint is the
current one it does nothing more; otherwise it syncs the database to these
definitions and stores the new fingerprint. ``python -m db.migrate [--check]``
runs a sync, or prints one, by hand.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from typing import Any

from psycopg.errors import UndefinedTable
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    exists,
    false,
    func,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.schema import (
    AddConstraint,
    CreateColumn,
    CreateIndex,
    CreateSchema,
    CreateTable,
)
from sqlalchemy.sql import ClauseElement

from config import settings

SCHEMA = "ixora"

ixora_metadata = MetaData(schema=SCHEMA)

logger = logging.getLogger(__name__)


def _created_at() -> Column[datetime]:
    return Column(
        "created_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _updated_at() -> Column[datetime]:
    return Column(
        "updated_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


principals = Table(
    "principals",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("role", Text, nullable=False),
    _created_at(),
    Column("disabled_at", DateTime(timezone=True)),
    # pbkdf2_sha256$<iterations>$<salt b64>$<hash b64>; null until one is set.
    Column("password_hash", Text),
    # Set when the principal's first credential is created; null means invited.
    Column("activated_at", DateTime(timezone=True)),
    Column("created_by", ForeignKey("ixora.principals.id")),
    CheckConstraint("role IN ('admin', 'member')", name="principals_role_check"),
)

sign_in_keys = Table(
    "sign_in_keys",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("principal_id", ForeignKey(principals.c.id), nullable=False),
    Column("kind", Text, nullable=False),
    Column("label", Text, nullable=False),
    # The key's first 12 characters, for display; ``ixp_`` for a bootstrap key.
    Column("prefix", Text, nullable=False),
    # SHA-256 hex of the key; the key itself is never stored.
    Column("token_hash", Text, nullable=False, unique=True),
    Column("created_by", ForeignKey(principals.c.id)),
    _created_at(),
    Column("expires_at", DateTime(timezone=True)),
    Column("last_used_at", DateTime(timezone=True)),
    Column("revoked_at", DateTime(timezone=True)),
    # A key from a login link: the key the link was issued with. It never
    # outlives that key, and stops working once that key is revoked.
    Column("parent_id", ForeignKey("ixora.sign_in_keys.id", ondelete="CASCADE")),
    CheckConstraint(
        "kind IN ('bootstrap', 'cli', 'browser')", name="sign_in_keys_kind_check"
    ),
)

one_time_codes = Table(
    "one_time_codes",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("principal_id", ForeignKey(principals.c.id), nullable=False),
    Column("purpose", Text, nullable=False),
    # SHA-256 hex of the code; the code itself is never stored.
    Column("code_hash", Text, nullable=False, unique=True),
    Column("created_by", ForeignKey(principals.c.id)),
    _created_at(),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("used_at", DateTime(timezone=True)),
    # A login code: the sign-in key it was issued with (its key's parent).
    Column("parent_key_id", ForeignKey(sign_in_keys.c.id, ondelete="CASCADE")),
    CheckConstraint(
        "purpose IN ('invite', 'reset', 'login')", name="one_time_codes_purpose_check"
    ),
)

auth_audit = Table(
    "auth_audit",
    ixora_metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Who acted: a principal's name, ``container-exec`` (an operator command in
    # the API container), ``boot``, or NULL (an unauthenticated caller).
    Column("actor", Text),
    # What acted for ``actor``: ``sa:<name>`` or ``__scheduler__``.
    Column("via", Text),
    Column("action", Text, nullable=False),
    # The principal (or ``sa:<name>``) acted on. No FK: the trail outlives them.
    Column("target", Text),
    Column("source_ip", Text),
    # The sign-in key or service account involved.
    Column("credential_id", Text),
    Column("detail", JSONB),
)

vault_secrets = Table(
    "vault_secrets",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # NULL = instance scope (instance secrets, model provider keys).
    Column("owner_id", ForeignKey(principals.c.id)),
    Column("kind", Text, nullable=False),
    Column("name", Text, nullable=False),
    # Fields that decide where the secret is sent (host/port/user/tls_fingerprint
    # for a connection password); part of the ciphertext's associated data.
    Column("bound", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # nonce ‖ ciphertext ‖ tag
    Column("ciphertext", LargeBinary, nullable=False),
    Column("key_id", Text, nullable=False),
    Column("alg", Text, nullable=False, server_default="A256GCM.1"),
    _created_at(),
    _updated_at(),
    UniqueConstraint(
        "owner_id",
        "kind",
        "name",
        name="vault_secrets_owner_kind_name_key",
        postgresql_nulls_not_distinct=True,
    ),
)

vault_audit = Table(
    "vault_audit",
    ixora_metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # No FK: the audit trail outlives the secrets it records.
    Column("secret_id", UUID(as_uuid=True)),
    Column("action", Text, nullable=False),
    Column("principal", Text),
    Column("agent_id", Text),
    Column("run_id", Text),
    Column("purpose", Text),
    Column("outcome", Text, nullable=False),
    # What acted for ``principal``: ``sa:<name>`` or ``__scheduler__``.
    Column("via", Text),
)

connections = Table(
    "connections",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("owner_id", ForeignKey(principals.c.id), nullable=False),
    Column("name", Text, nullable=False),
    Column("host", Text, nullable=False),
    Column("port", Integer, nullable=False, server_default=text("8076")),
    Column("user_profile", Text, nullable=False),
    Column("system_name", Text),
    Column("release", Text),
    Column(
        "special_authorities",
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    ),
    Column("group_profile", Text),
    # JDBC options for every job opened on this connection; always has "access".
    Column("options", JSONB, nullable=False),
    Column("tls_fingerprint", Text, nullable=False),
    Column("password_secret_id", ForeignKey(vault_secrets.c.id), nullable=False),
    Column("credential_version", Integer, nullable=False, server_default=text("1")),
    _created_at(),
    _updated_at(),
    Column("last_checked_at", DateTime(timezone=True)),
    Column("last_used_at", DateTime(timezone=True)),
    # The owner's default connection: it runs the owner's own agents (and
    # code agents) on slots no binding fills. One per owner.
    Column("is_default", Boolean, nullable=False, server_default=false()),
    UniqueConstraint("owner_id", "name", name="connections_owner_name_key"),
)

connections_owner_default = Index(
    "connections_owner_default_key",
    connections.c.owner_id,
    unique=True,
    postgresql_where=connections.c.is_default,
)

agent_bindings = Table(
    "agent_bindings",
    ixora_metadata,
    Column("agent_id", Text, nullable=False),
    Column("slot", Text, nullable=False),
    Column(
        "connection_id",
        ForeignKey(
            connections.c.id,
            ondelete="RESTRICT",
            name="agent_bindings_connection_id_fkey",
        ),
        nullable=False,
    ),
    # The stored agent's definition surface the binding's owner consented to
    # (runtime.agents.definition_surface); null for a code component.
    Column("surface", Text),
    # Override: a person who runs the agent uses their own default connection
    # instead, when they have one (runtime.resolve).
    Column("allow_override", Boolean, nullable=False, server_default=false()),
    Column("bound_by", ForeignKey(principals.c.id)),
    Column(
        "bound_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
    PrimaryKeyConstraint("agent_id", "slot", name="agent_bindings_pkey"),
)

toolkits = Table(
    "toolkits",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # Unique per scope: once among instance toolkits, once per owner among
    # personal ones (the partial indexes below).
    Column("name", Text, nullable=False),
    # ``instance``: admins write it, everyone uses it. ``personal``: its owner's.
    Column("scope", Text, nullable=False, server_default="personal"),
    # The personal toolkit's owner; for an instance toolkit, who added it.
    Column("owner_id", ForeignKey(principals.c.id), nullable=False),
    Column("url", Text, nullable=False),
    Column("transport", Text, nullable=False, server_default="streamable-http"),
    # NULL = every tool the server offers.
    Column("include_tools", ARRAY(Text)),
    Column("exclude_tools", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    Column("confirm", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    # NULL = the tools keep the server's names.
    Column("tool_name_prefix", Text),
    Column("timeout_seconds", Integer, nullable=False, server_default=text("30")),
    # The values are vault secrets (kind ``toolkit.header``).
    Column("header_names", ARRAY(Text), nullable=False, server_default=text("'{}'")),
    _created_at(),
    _updated_at(),
    # Table-level like every check here: a sync reads table.constraints.
    CheckConstraint("scope IN ('instance', 'personal')", name="toolkits_scope_check"),
    CheckConstraint(
        "transport IN ('streamable-http', 'sse')", name="toolkits_transport_check"
    ),
)

toolkits_instance_name = Index(
    "toolkits_instance_name_key",
    toolkits.c.name,
    unique=True,
    postgresql_where=toolkits.c.scope == "instance",
)

toolkits_personal_name = Index(
    "toolkits_personal_name_key",
    toolkits.c.owner_id,
    toolkits.c.name,
    unique=True,
    postgresql_where=toolkits.c.scope == "personal",
)

agent_wiring = Table(
    "agent_wiring",
    ixora_metadata,
    Column("agent_id", Text, primary_key=True),
    Column("model", Text),
    Column("model_set_by", ForeignKey(principals.c.id)),
    Column("model_set_at", DateTime(timezone=True)),
)

model_providers = Table(
    "model_providers",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # The model-ID prefix; the kind comes from it (providers.kinds).
    Column("name", Text, nullable=False),
    # OpenAI-compatible providers only; stored without a trailing '/'. A
    # built-in or custom provider's URL is fixed (providers.kinds).
    Column("base_url", Text),
    # The key (vault kind ``model.credential``); NULL = no key.
    Column("key_secret_id", ForeignKey(vault_secrets.c.id)),
    Column("credential_version", Integer, nullable=False, server_default=text("1")),
    Column("added_by", ForeignKey(principals.c.id)),
    _created_at(),
    _updated_at(),
    Column("last_checked_at", DateTime(timezone=True)),
    UniqueConstraint("name", name="model_providers_name_key"),
    CheckConstraint(
        "name ~ '^[a-z][a-z0-9_-]{0,31}$'", name="model_providers_name_check"
    ),
    CheckConstraint(
        "name NOT IN ('anthropic', 'openai', 'google') OR base_url IS NULL",
        name="model_providers_base_url_check",
    ),
    # A provider without its own URL (a built-in or custom one) needs a key.
    CheckConstraint(
        "base_url IS NOT NULL OR key_secret_id IS NOT NULL",
        name="model_providers_key_check",
    ),
)

# Models admins add through the API; the environment's entries are not rows.
# No foreign key to model_providers: a prefix may also name an environment or
# agno provider.
model_catalog = Table(
    "model_catalog",
    ixora_metadata,
    # "provider:model-id", exactly as added.
    Column("model", Text, primary_key=True),
    Column("added_by", ForeignKey(principals.c.id)),
    Column(
        "added_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
)


# Settings an admin changes at runtime, one row per key. ``default_model`` holds
# ``{"model": "<provider:id>"}``: the platform default (``runtime.models``).
runtime_settings = Table(
    "runtime_settings",
    ixora_metadata,
    Column("key", Text, primary_key=True),
    Column("value", JSONB, nullable=False),
    Column("updated_by", ForeignKey(principals.c.id)),
    Column(
        "updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
)


# The fingerprint of the last sync, one row (id 1): a boot whose definitions
# hash to it has nothing to sync (:func:`ensure_ixora_tables`).
schema_version = Table(
    "schema_version",
    ixora_metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("fingerprint", Text, nullable=False),
    Column("synced_at", DateTime(timezone=True), nullable=False),
    # IXORA_VERSION of the build that synced.
    Column("ixora_version", Text, nullable=False),
)

# Bump when a sync's explicit steps (marked in :func:`_plan`) change: they are
# not table definitions, so only this makes an existing database sync again.
SYNC_STEPS = 1

# The advisory lock a sync holds ("ixora.db"): of two processes that find the
# fingerprint stale at once, one syncs and the other then finds it current. Not
# app._boot's lock: the boot holds that on another connection while it syncs.
SYNC_LOCK_KEY = 0x69786F72612E6462

# One step of a sync: the line it logs, and its statements.
_Change = tuple[str, list[Any]]


def schema_fingerprint() -> str:
    """SHA-256 of the definitions above: the PostgreSQL DDL of every table (its
    columns and constraints) and index, sorted, and :data:`SYNC_STEPS`."""
    tables = ixora_metadata.tables.values()
    elements: list[ClauseElement] = [
        *map(CreateTable, tables),
        *(CreateIndex(index) for table in tables for index in table.indexes),
    ]
    dialect = postgresql.dialect()
    ddl = sorted(str(element.compile(dialect=dialect)) for element in elements)
    steps = f"sync steps {SYNC_STEPS}"
    return hashlib.sha256("\n".join([steps, *ddl]).encode()).hexdigest()


def ensure_ixora_tables(engine: Engine) -> None:
    """Boot's gate: read the stored fingerprint, and sync only when it is not
    :func:`schema_fingerprint` (a build that changed the definitions, or a
    database from before fingerprints). A current database gets one SELECT.

    The sync takes :data:`SYNC_LOCK_KEY` and reads the fingerprint again under
    it. It runs in one transaction: when it fails, nothing is changed or
    stored, and the error stops the boot.
    """
    declared = schema_fingerprint()
    try:
        with engine.connect() as conn:
            stored = conn.scalar(select(schema_version.c.fingerprint))
    except ProgrammingError as exc:
        if not isinstance(exc.orig, UndefinedTable):
            raise
        stored = None  # no schema_version table: never synced
    if stored == declared:
        return
    with engine.begin() as conn:
        _lock(conn)
        stored = _stored_fingerprint(conn)
        if stored != declared:
            _sync(conn, stored)


def sync_ixora_tables(engine: Engine) -> None:
    """Sync now, whatever fingerprint the database stores
    (``python -m db.migrate``)."""
    with engine.begin() as conn:
        _lock(conn)
        _sync(conn, _stored_fingerprint(conn))


def ixora_schema_drift(engine: Engine) -> list[str]:
    """The steps a sync would run now, as commented SQL; empty when the
    database matches the definitions (``python -m db.migrate --check``).

    While the stored fingerprint is current, check constraints are compared by
    name only: the fingerprint vouches for their definitions.
    """
    with engine.connect() as conn:
        full = _stored_fingerprint(conn) != schema_fingerprint()
        return [
            "\n".join([f"-- {summary}", *(f"{_sql(s, conn)};" for s in statements)])
            for summary, statements in _plan(conn, full=full)
        ]


def _lock(conn: Connection) -> None:
    conn.execute(select(func.pg_advisory_xact_lock(SYNC_LOCK_KEY)))


def _stored_fingerprint(conn: Connection) -> str | None:
    """The fingerprint the last sync stored; ``None`` before the first."""
    # A catalog query, not to_regclass(): that reads the session's catalog
    # cache, which after the lock wait can still miss the table another
    # process's sync just created.
    if not inspect(conn).has_table(schema_version.name, schema=SCHEMA):
        return None
    return conn.scalar(select(schema_version.c.fingerprint))


def _sync(conn: Connection, stored: str | None) -> None:
    logger.info(
        "ixora schema: syncing, fingerprint %s -> %s",
        stored or "none",
        schema_fingerprint(),
    )
    for summary, statements in _plan(conn, full=True):
        for statement in statements:
            conn.execute(statement)
        logger.info("ixora schema: %s", summary)


def _plan(conn: Connection, *, full: bool) -> list[_Change]:
    """The steps that bring the database to the definitions, in order.

    Missing tables, columns, indexes, unique constraints and foreign keys
    are added. Nothing is renamed, retyped or dropped except by the explicit
    steps. Check constraints are dropped and re-created from the definitions:
    Postgres keeps only its own rewrite of a check's SQL, so a changed one
    cannot be told from an unchanged one. ``full`` (a sync) re-creates them on
    every table and stores the fingerprint; otherwise only a table whose check
    names differ gets them.
    """
    inspector = inspect(conn)
    changes: list[_Change] = []
    existing: set[str] = set()
    if inspector.has_schema(SCHEMA):
        existing = set(inspector.get_table_names(schema=SCHEMA))
    else:
        changes.append((f"created schema {SCHEMA}", [CreateSchema(SCHEMA)]))
    # Explicit step: access_tokens held the ixp_ bearers that sign_in_keys
    # replace (the branch that created it never shipped).
    if "access_tokens" in existing:
        drop = text(f"DROP TABLE {SCHEMA}.access_tokens")
        changes.append((f"dropped table {SCHEMA}.access_tokens", [drop]))
    tables = []
    for table in ixora_metadata.sorted_tables:
        if table.name in existing:
            tables.append(table)
        else:
            create = [CreateTable(table), *map(CreateIndex, _by_name(table.indexes))]
            changes.append((f"created table {table.fullname}", create))

    columns = inspector.get_multi_columns(schema=SCHEMA)
    for table in tables:
        present = {c["name"] for c in columns[(SCHEMA, table.name)]}
        changes += [
            _add_column(conn, c) for c in table.columns if c.name not in present
        ]
    # Explicit step, after the columns: it fills the added scope column.
    if "shared" in {c["name"] for c in columns.get((SCHEMA, "toolkits"), [])}:
        changes.append(_scope_toolkits())

    indexes = inspector.get_multi_indexes(schema=SCHEMA)
    uniques = inspector.get_multi_unique_constraints(schema=SCHEMA)
    foreign_keys = inspector.get_multi_foreign_keys(schema=SCHEMA)
    checks = inspector.get_multi_check_constraints(schema=SCHEMA)
    for table in tables:
        key = (SCHEMA, table.name)
        index_names = {i["name"] for i in indexes[key]}
        for index in _by_name(table.indexes):
            if index.name not in index_names:
                summary = f"created index {index.name} on {table.fullname}"
                changes.append((summary, [CreateIndex(index)]))
        # By columns, like foreign keys: a column's unique=True has no name.
        unique_columns = [u["column_names"] for u in uniques[key]]
        for unique in _by_name(table.constraints):
            if not isinstance(unique, UniqueConstraint):
                continue
            names = [c.name for c in unique.columns]
            if names not in unique_columns:
                summary = (
                    f"added unique constraint ({', '.join(names)}) on {table.fullname}"
                )
                changes.append((summary, [_add_constraint(unique)]))
        fk_columns = [fk["constrained_columns"] for fk in foreign_keys[key]]
        for fk in _by_name(table.foreign_key_constraints):
            if fk.column_keys not in fk_columns:
                summary = (
                    f"added foreign key ({', '.join(fk.column_keys)}) "
                    f"on {table.fullname}"
                )
                changes.append((summary, [_add_constraint(fk)]))
        dropped = sorted(str(c["name"]) for c in checks[key])
        added = [
            c for c in _by_name(table.constraints) if isinstance(c, CheckConstraint)
        ]
        if (dropped or added) and (full or dropped != [c.name for c in added]):
            changes.append(_replace_checks(conn, table, dropped, added))
    if full:
        changes.append(_store_fingerprint())
    return changes


def _add_column(conn: Connection, column: Column[Any]) -> _Change:
    """ADD COLUMN for a defined column its table lacks. A NOT NULL column
    without a server default has no value for the rows a table already holds:
    that takes an explicit step, so it stops the sync."""
    table = column.table
    if (
        not column.nullable
        and column.server_default is None
        and conn.scalar(select(exists().select_from(table)))
    ):
        raise RuntimeError(
            f"ixora schema: cannot add NOT NULL column {column.name} to "
            f"{table.fullname}, which has rows: the column has no server "
            "default. Give it one, or add an explicit step to db.tables._plan "
            "and bump SYNC_STEPS."
        )
    alter = f"ALTER TABLE {conn.dialect.identifier_preparer.format_table(table)}"
    spec = CreateColumn(column).compile(dialect=conn.dialect)
    summary = f"added column {column.name} to {table.fullname}"
    return summary, [text(f"{alter} ADD COLUMN {spec}")]


def _scope_toolkits() -> _Change:
    """Explicit step. Toolkits from before scopes had a ``shared`` flag and one
    name per instance: a shared toolkit becomes an instance toolkit
    (``owner_id`` keeps who added it), every other one its owner's personal
    toolkit (the added ``scope`` column's default)."""
    return (
        f"moved {SCHEMA}.toolkits from the shared flag to scopes",
        [
            text(f"UPDATE {SCHEMA}.toolkits SET scope = 'instance' WHERE shared"),
            text(f"ALTER TABLE {SCHEMA}.toolkits DROP COLUMN shared"),
            text(
                f"ALTER TABLE {SCHEMA}.toolkits "
                "DROP CONSTRAINT IF EXISTS toolkits_name_key"
            ),
        ],
    )


def _replace_checks(
    conn: Connection, table: Table, dropped: list[str], added: list[CheckConstraint]
) -> _Change:
    preparer = conn.dialect.identifier_preparer
    alter = f"ALTER TABLE {preparer.format_table(table)}"
    names = [str(c.name) for c in added]
    summary = (
        f"replaced check constraints on {table.fullname}: dropped "
        f"{', '.join(dropped) or 'none'}; added {', '.join(names) or 'none'}"
    )
    return summary, [
        *(text(f"{alter} DROP CONSTRAINT {preparer.quote(name)}") for name in dropped),
        *map(_add_constraint, added),
    ]


def _store_fingerprint() -> _Change:
    fingerprint = schema_fingerprint()
    values = {
        "fingerprint": fingerprint,
        "synced_at": func.now(),
        "ixora_version": settings.runtime.version,
    }
    upsert = (
        postgresql.insert(schema_version)
        .values(id=1, **values)
        .on_conflict_do_update(index_elements=[schema_version.c.id], set_=values)
    )
    return f"stored fingerprint {fingerprint}", [upsert]


def _add_constraint(constraint: Any) -> AddConstraint:
    # By default AddConstraint drops the constraint from the table's own
    # CREATE TABLE from then on, which would change the fingerprint.
    return AddConstraint(constraint, isolate_from_table=False)


def _by_name(items: Any) -> list[Any]:
    """Indexes or constraints in a stable order (a table keeps them in sets):
    by name, then by columns for unnamed ones."""
    return sorted(
        items, key=lambda item: (item.name or "", [c.name for c in item.columns])
    )


def _sql(statement: ClauseElement, conn: Connection) -> str:
    compiled = statement.compile(
        dialect=conn.dialect, compile_kwargs={"literal_binds": True}
    )
    return str(compiled).strip()
