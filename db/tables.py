"""Ixora-owned tables in the Postgres schema ``ixora`` (agno keeps its own).

Principals (people) with their sign-in keys and one-time codes, the vault
(encrypted secrets and their audit trail), stored IBM i connections, toolkits
(external MCP servers), per-agent wiring (profile-slot bindings and model
overrides), model providers, the models admins add to the catalog, and the
runtime settings admins change without a restart (the default model). UUID
primary keys are generated in Python so a row's id is known before its INSERT:
the vault binds each ciphertext to its row id.

:func:`ensure_ixora_tables` creates the schema and every table, and adds the
columns later releases introduced to an existing database; it runs at boot
from :func:`db.migrate.migrate_databases`.
"""

from __future__ import annotations

from datetime import datetime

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
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.schema import CreateColumn, CreateIndex, CreateSchema

SCHEMA = "ixora"

ixora_metadata = MetaData(schema=SCHEMA)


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
    CheckConstraint(
        "purpose IN ('invite', 'reset', 'login')", name="one_time_codes_purpose_check"
    ),
)

vault_secrets = Table(
    "vault_secrets",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # NULL = instance scope (instance secrets, model provider keys).
    Column("owner_id", ForeignKey(principals.c.id)),
    Column("kind", Text, nullable=False),
    Column("name", Text, nullable=False),
    # Fields that decide where the secret is sent (host/port/user for a
    # connection password); part of the ciphertext's associated data.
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
    Column(
        "scope",
        Text,
        CheckConstraint(
            "scope IN ('instance', 'personal')", name="toolkits_scope_check"
        ),
        nullable=False,
        server_default="personal",
    ),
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


# Added to a table after its first release, oldest first. ``create_all``
# creates missing tables but never alters one that exists, so each is added in
# place (idempotent): an existing database keeps its rows.
_LATE_COLUMNS = (
    agent_bindings.c.surface,
    connections.c.is_default,
    principals.c.password_hash,
    principals.c.activated_at,
    principals.c.created_by,
    vault_audit.c.via,
    toolkits.c.scope,
    agent_bindings.c.allow_override,
)
_LATE_INDEXES = (
    connections_owner_default,
    toolkits_instance_name,
    toolkits_personal_name,
)


def ensure_ixora_tables(engine: Engine) -> None:
    """Create the ``ixora`` schema and any of its tables that do not exist,
    then add the late columns and indexes an older database lacks.

    ``access_tokens`` held the ``ixp_`` bearers that ``sign_in_keys`` replace;
    it is dropped (the branch that created it never shipped). Toolkits from
    before scopes move to them (:func:`_scope_toolkits`).
    """
    with engine.begin() as conn:
        conn.execute(CreateSchema(SCHEMA, if_not_exists=True))
        conn.execute(text(f"DROP TABLE IF EXISTS {SCHEMA}.access_tokens"))
        ixora_metadata.create_all(conn)
        preparer = conn.dialect.identifier_preparer
        for column in _LATE_COLUMNS:
            spec = CreateColumn(column).compile(dialect=conn.dialect)
            conn.execute(
                text(
                    f"ALTER TABLE {preparer.format_table(column.table)} "
                    f"ADD COLUMN IF NOT EXISTS {spec}"
                )
            )
        _scope_toolkits(conn)
        for index in _LATE_INDEXES:
            conn.execute(CreateIndex(index, if_not_exists=True))


def _scope_toolkits(conn: Connection) -> None:
    """Toolkits from before scopes had a ``shared`` flag and one name per
    instance: a shared toolkit becomes an instance toolkit (``owner_id`` keeps
    who added it), every other one its owner's personal toolkit (the late
    column's default). Runs after the late columns: their ``ALTER TABLE`` locks
    the table, so a concurrent boot waits and then finds ``shared`` gone."""
    shared = conn.execute(
        text(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = :schema "
            "AND table_name = 'toolkits' AND column_name = 'shared'"
        ),
        {"schema": SCHEMA},
    ).first()
    if shared is None:
        return
    conn.execute(text(f"UPDATE {SCHEMA}.toolkits SET scope = 'instance' WHERE shared"))
    conn.execute(text(f"ALTER TABLE {SCHEMA}.toolkits DROP COLUMN shared"))
    conn.execute(
        text(
            f"ALTER TABLE {SCHEMA}.toolkits DROP CONSTRAINT IF EXISTS toolkits_name_key"
        )
    )
