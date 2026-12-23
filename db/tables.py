"""Ixora-owned tables in the Postgres schema ``ixora`` (agno keeps its own).

Principals (people) with their sign-in keys and one-time codes, the auth audit
trail, the shipped role templates applied and each service account's role (a
person's role lives in agno's role store: :mod:`auth.roles`), the vault
(encrypted secrets and their audit trail), stored database connections, toolkits
(external MCP servers), shared file stores, per-agent wiring (model overrides
and approval modes), each agent's sources, model providers, the models admins add to the catalog, the runtime
settings admins change without a restart (the default model), the embedder
that built each knowledge base's vector table, the knowledge bases people
create, and the agents and teams published as MCP tools. UUID primary keys are generated
in Python so a row's id is known before its INSERT: the vault binds each
ciphertext to its row id.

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
from uuid import UUID as PyUUID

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
    true,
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


# The id of ``local``, the built-in principal of IXORA_AUTH=none
# (:data:`auth.principals.LOCAL_PRINCIPAL`). It holds no role in agno's store:
# whoever reads a principal's role reads ``local``'s as admin.
LOCAL_PRINCIPAL_ID = PyUUID(int=1)

# A principal's role is not a column: agno's role store holds it (auth.roles).
principals = Table(
    "principals",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    _created_at(),
    Column("disabled_at", DateTime(timezone=True)),
    # pbkdf2_sha256$<iterations>$<salt b64>$<hash b64>; null until one is set.
    Column("password_hash", Text),
    # Set when the principal's first credential is created; null means invited.
    Column("activated_at", DateTime(timezone=True)),
    Column("created_by", ForeignKey("ixora.principals.id")),
    # Lowercase and trimmed; the os.agno.com account this user signs in as
    # (auth.control_plane). Null: none.
    Column("email", Text),
    # A user who holds agent_os:admin signs in through os.agno.com only when
    # an admin allowed it: an os.agno.com email is only as safe as that
    # service keeps it.
    Column("control_plane_allowed", Boolean, nullable=False, server_default=false()),
    # The last os.agno.com sign-in, at most once per five minutes.
    Column("control_plane_seen_at", DateTime(timezone=True)),
    UniqueConstraint("email", name="principals_email_key"),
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
        "kind IN ('bootstrap', 'cli', 'browser', 'control_plane')",
        name="sign_in_keys_kind_check",
    ),
)

# Accounts of agno's control plane (os.agno.com) that presented a token here
# (auth/control_plane.py). A row with no principal is a pending access request,
# which an admin approves by linking it (``ixora users link``); a linked row
# makes that account sign in as the principal. ``id`` is the number an admin
# types. ``display`` is the token's name or email claim: untrusted text, shown
# only to admins.
# The os.agno.com connection (auth.control_plane): at most one row. Set with
# PUT /auth/control-plane, read on each os.agno.com request, so a change
# applies without a restart.
control_plane = Table(
    "control_plane",
    ixora_metadata,
    Column("id", Boolean, primary_key=True, server_default=true()),
    # The AgentOS id in os.agno.com: the tokens' aud.
    Column("os_id", Text, nullable=False),
    # PEM RSA public key os.agno.com signs this OS's tokens with.
    Column("public_key", Text, nullable=False),
    # 'invite': only users with a matching email sign in; 'auto': an unknown
    # email from the org becomes a user holding the default role.
    Column("join_mode", Text, nullable=False),
    Column("connected_by", ForeignKey(principals.c.id, ondelete="SET NULL")),
    Column("connected_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("id", name="control_plane_one_row"),
    CheckConstraint("join_mode IN ('invite', 'auto')", name="control_plane_join_check"),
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

# The version of each shipped role template (auth.roles.TEMPLATES) last
# applied to agno's role store: the boot adds only scopes a later version adds.
role_templates = Table(
    "role_templates",
    ixora_metadata,
    Column("role", Text, primary_key=True),
    Column("version", Integer, nullable=False),
    Column(
        "applied_at", DateTime(timezone=True), nullable=False, server_default=func.now()
    ),
)

# The role each service account holds (its stored scopes follow it). No FK:
# agno owns agno_service_accounts. An account without a row was minted before
# roles.
service_account_roles = Table(
    "service_account_roles",
    ixora_metadata,
    Column("account_id", Text, primary_key=True),
    # The role's name, not its slug.
    Column("role", Text, nullable=False),
    _updated_at(),
)
Index("service_account_roles_role_idx", service_account_roles.c.role)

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

# Stored database connections: an IBM i sign-on (``type: ibmi``, its own
# columns and a vault-sealed password) or a Toolbox source document
# (``config``, its ``${NAME}`` values in the vault by ``secret_ids``). A
# ``personal`` connection is its owner's; an ``instance`` one every member's
# (``owner_id`` is the admin who added it). A connection with ``agent_id`` is
# agent-owned: an ixora/v3 agent's inline source, changed only by apply, owned
# by whoever applied the agent last.
connections = Table(
    "connections",
    ixora_metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    # ``ibmi`` or a Toolbox source type (toolbox.render.SOURCE_TYPES).
    Column("type", Text, nullable=False, server_default="ibmi"),
    Column("scope", Text, nullable=False, server_default="personal"),
    Column("owner_id", ForeignKey(principals.c.id), nullable=False),
    Column("name", Text, nullable=False),
    # The agent and source of an agent-owned connection; NULL otherwise.
    Column("agent_id", Text),
    Column("agent_source", Text),
    # ``read_only`` or ``read_write``. For ibmi it mirrors options.access
    # (``all`` is read_write); connections.service is its only writer.
    Column("access", Text, nullable=False, server_default="read_only"),
    # The source document without type, access, connection and requires;
    # ``${NAME}`` references stay text. ``{}`` on an ibmi connection a
    # person added (its columns are its document).
    Column("config", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # NAME -> vault secret id of each reference in ``config``.
    Column("secret_ids", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # The IBM i columns: set on every ibmi row, NULL on every other type.
    Column("host", Text),
    Column("port", Integer),
    Column("user_profile", Text),
    Column("system_name", Text),
    Column("release", Text),
    Column(
        "special_authorities",
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'::text[]"),
    ),
    Column("group_profile", Text),
    # JDBC options for every job opened on an ibmi connection; always has
    # "access" there, ``{}`` on other types.
    Column("options", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("tls_fingerprint", Text),
    Column("password_secret_id", ForeignKey(vault_secrets.c.id)),
    Column("credential_version", Integer, nullable=False, server_default=text("1")),
    _created_at(),
    _updated_at(),
    Column("last_checked_at", DateTime(timezone=True)),
    Column("last_used_at", DateTime(timezone=True)),
    CheckConstraint(
        "scope IN ('personal', 'instance')", name="connections_scope_check"
    ),
    CheckConstraint(
        "access IN ('read_only', 'read_write')", name="connections_access_check"
    ),
    CheckConstraint(
        "(agent_id IS NULL) = (agent_source IS NULL) "
        "AND (agent_id IS NULL OR scope = 'personal')",
        name="connections_agent_check",
    ),
    CheckConstraint(
        "type <> 'ibmi' OR (host IS NOT NULL AND port IS NOT NULL "
        "AND user_profile IS NOT NULL AND tls_fingerprint IS NOT NULL "
        "AND password_secret_id IS NOT NULL)",
        name="connections_ibmi_check",
    ),
)

# A name is unique once among instance connections and once per owner among
# personal ones; an agent-owned connection is unique per agent and source,
# and never named by a caller.
connections_instance_name = Index(
    "connections_instance_name_key",
    connections.c.name,
    unique=True,
    postgresql_where=connections.c.scope == "instance",
)

connections_personal_name = Index(
    "connections_personal_name_key",
    connections.c.owner_id,
    connections.c.name,
    unique=True,
    postgresql_where=(connections.c.scope == "personal")
    & connections.c.agent_id.is_(None),
)

connections_agent_source = Index(
    "connections_agent_source_key",
    connections.c.agent_id,
    connections.c.agent_source,
    unique=True,
    postgresql_where=connections.c.agent_id.is_not(None),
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

# Shared file stores (``filesystem.store.scope: shared`` in a manifest): the
# files are agno's (namespace ``shared/<name>``); this row says whose the name
# is and whether other owners' agents may attach it (filesystems.stores).
file_stores = Table(
    "file_stores",
    ixora_metadata,
    Column("name", Text, primary_key=True),
    # agno's ``components.user_id`` of the first agent applied with the name:
    # a person's name or ``sa:<name>``. NULL when that agent had no owner.
    Column("owner", Text),
    # Private: only the owner's agents attach it.
    Column("private", Boolean, nullable=False, server_default=false()),
    _created_at(),
    _updated_at(),
)

agent_wiring = Table(
    "agent_wiring",
    ixora_metadata,
    Column("agent_id", Text, primary_key=True),
    Column("model", Text),
    Column("model_set_by", ForeignKey(principals.c.id)),
    Column("model_set_at", DateTime(timezone=True)),
    # The agent's approval mode (runtime.approvals); NULL = the instance
    # default. Checked in code, not by a constraint, so a new mode needs no
    # schema change; an unknown value resolves to confirm.
    Column("approval_mode", Text),
    Column("approval_set_by", ForeignKey(principals.c.id)),
    Column("approval_set_at", DateTime(timezone=True)),
    # The run user id a bypass set by the agent's owner (not an admin)
    # applies to; NULL when an admin set the mode (it applies to every run).
    Column("approval_for", Text),
)

# An ixora/v3 agent's sources (app.manifest.v3, sources.service): one row per
# source of the agent's current version, each on a connection. An inline
# source's connection is agent-owned and holds its document and secrets.
agent_sources = Table(
    "agent_sources",
    ixora_metadata,
    Column("agent_id", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("type", Text, nullable=False),
    Column(
        "connection_id",
        ForeignKey(
            connections.c.id,
            ondelete="RESTRICT",
            name="agent_sources_connection_id_fkey",
        ),
        nullable=False,
    ),
    # The effective access at apply: the agent's cap. The default exists only
    # so a sync can add the column to a table with rows.
    Column("access", Text, nullable=False, server_default="read_only"),
    Column("applied_by", ForeignKey(principals.c.id)),
    _created_at(),
    _updated_at(),
    PrimaryKeyConstraint("agent_id", "source", name="agent_sources_pkey"),
    CheckConstraint(
        "access IN ('read_only', 'read_write')", name="agent_sources_access_check"
    ),
)

# A run that overrides a source's connection (runtime.override): the source
# names and the connection ids the run's IBM i calls take, written by the
# run's pre-hook before its first tool call. A run without a row runs on the
# agent's own connections. Deleted with its caller and with the agent; never
# by age, because a run paused for approval can be continued at any time.
run_overrides = Table(
    "run_overrides",
    ixora_metadata,
    Column("run_id", Text, primary_key=True),
    Column("agent_id", Text, nullable=False),
    Column("overrides", JSONB, nullable=False),
    Column(
        "caller_id",
        ForeignKey(
            principals.c.id, ondelete="CASCADE", name="run_overrides_caller_id_fkey"
        ),
        nullable=False,
    ),
    _created_at(),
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
# ``approval_mode`` holds ``{"mode": "confirm" | "bypass"}``: the instance
# default approval mode (``runtime.approvals``). ``mcp_builtin_tools`` holds
# ``{"enabled": <bool>}``: whether ``/mcp`` serves its built-in tools
# (``app.mcp_tools``).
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


# Agents and teams published as named tools on ``/mcp`` (``app.mcp_tools``), one
# tool each. No FK: agno owns the components, and a code-defined agent has no
# row. A deleted component's row goes with it.
mcp_tools = Table(
    "mcp_tools",
    ixora_metadata,
    Column("name", Text, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("component_id", Text, nullable=False),
    # NULL = the agent's or team's own description.
    Column("description", Text),
    Column("added_by", ForeignKey(principals.c.id)),
    _created_at(),
    _updated_at(),
    UniqueConstraint("kind", "component_id", name="mcp_tools_component_key"),
    CheckConstraint("kind IN ('agent', 'team')", name="mcp_tools_kind_check"),
)


# The embedder that built each knowledge base's vector table, by table name:
# ``provider:model`` and its dimensions (``knowledge.embedding_guard``).
knowledge_embedders = Table(
    "knowledge_embedders",
    ixora_metadata,
    Column("table_name", Text, primary_key=True),
    Column("embedder", Text, nullable=False),
    Column("dimensions", Integer, nullable=False),
    _updated_at(),
)


# The knowledge bases people create through the API (``knowledge.bases``); the
# built-in ones are code. ``id`` is the slug clients name it by and agno's
# name for it; ``name`` is its display name, unique without regard to case
# (checked in code). The vector table and its ``<table_name>_contents`` table
# live in agno's schema.
knowledge_bases = Table(
    "knowledge_bases",
    ixora_metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("created_by", ForeignKey(principals.c.id)),
    # ``provider:model`` and its dimensions.
    Column("embedder", Text, nullable=False),
    Column("dimensions", Integer, nullable=False),
    Column("table_name", Text, nullable=False),
    _created_at(),
    _updated_at(),
    UniqueConstraint("table_name", name="knowledge_bases_table_name_key"),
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
SYNC_STEPS = 4

# The advisory lock a sync holds ("ixora.db"): of two processes that find the
# fingerprint stale at once, one syncs and the other then finds it current. Not
# app._boot's lock: the boot holds that on another connection while it syncs.
# ``db.migrate.ensure_authz_tables`` holds it too, while it creates agno's
# authorization and service-accounts tables.
SYNC_LOCK_KEY = 0x69786F72612E6462

# One step of a sync: the line it logs, and its statements. A summary's
# further lines are warnings (:data:`_DROPPED`) that a sync logs once its
# transaction commits, and ``--check`` prints as what it would drop.
_Change = tuple[str, list[Any]]
_DROPPED = "binding dropped: "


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
    warnings: list[str] = []
    with engine.begin() as conn:
        _lock(conn)
        stored = _stored_fingerprint(conn)
        if stored != declared:
            warnings = _sync(conn, stored)
    for line in warnings:  # committed
        logger.warning(line)


def sync_ixora_tables(engine: Engine) -> None:
    """Sync now, whatever fingerprint the database stores
    (``python -m db.migrate``)."""
    with engine.begin() as conn:
        _lock(conn)
        warnings = _sync(conn, _stored_fingerprint(conn))
    for line in warnings:  # committed
        logger.warning(line)


def ixora_schema_drift(engine: Engine) -> list[str]:
    """The steps a sync would run now, as commented SQL; empty when the
    database matches the definitions (``python -m db.migrate --check``).

    While the stored fingerprint is current, check constraints are compared by
    name only: the fingerprint vouches for their definitions.
    """
    with engine.connect() as conn:
        full = _stored_fingerprint(conn) != schema_fingerprint()
        steps = []
        for summary, statements in _plan(conn, full=full):
            first, *dropped = summary.split("\n")
            would = [
                "-- would drop binding: " + line.removeprefix(_DROPPED)
                for line in dropped
            ]
            sql = [f"{_sql(s, conn)};" for s in statements]
            steps.append("\n".join([f"-- {first}", *would, *sql]))
        return steps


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


def _sync(conn: Connection, stored: str | None) -> list[str]:
    """Run the plan on ``conn``; returns the warnings to log once the
    transaction commits."""
    logger.info(
        "ixora schema: syncing, fingerprint %s -> %s",
        stored or "none",
        schema_fingerprint(),
    )
    warnings: list[str] = []
    for summary, statements in _plan(conn, full=True):
        for statement in statements:
            conn.execute(statement)
        first, *dropped = summary.split("\n")
        logger.info("ixora schema: %s", first)
        warnings += dropped
    return warnings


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
    connection_columns = {c["name"] for c in columns.get((SCHEMA, "connections"), [])}
    # Explicit step, before the columns: the managed connection columns take
    # their phase 2 names, which the column loop then counts as present.
    renamed: set[str] = set()
    if "managed_agent_id" in connection_columns:
        changes.append(_rename_managed_columns())
        renamed = {"agent_id", "agent_source"}
    for table in tables:
        present = {c["name"] for c in columns[(SCHEMA, table.name)]}
        if table is connections:
            present |= renamed
        changes += [
            _add_column(conn, c) for c in table.columns if c.name not in present
        ]
    # Explicit step, after the columns: it fills the added scope column.
    if "shared" in {c["name"] for c in columns.get((SCHEMA, "toolkits"), [])}:
        changes.append(_scope_toolkits())
    # Explicit steps, after the columns and before the constraints: typed
    # connections, and the source documents moved onto them.
    uniques = inspector.get_multi_unique_constraints(schema=SCHEMA)
    if "connections_owner_name_key" in {
        u["name"] for u in uniques.get((SCHEMA, "connections"), [])
    }:
        changes.append(_type_connections())
    if "config" in {c["name"] for c in columns.get((SCHEMA, "agent_sources"), [])}:
        changes.append(_move_source_documents(conn))
    # Explicit step: profile-slot bindings and default connections are gone.
    changes += _drop_bindings(conn, existing, connection_columns)

    indexes = inspector.get_multi_indexes(schema=SCHEMA)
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
    # Explicit step, after the checks: dropping the column drops
    # principals_role_check with it, which the check step planned to drop.
    if "role" in {c["name"] for c in columns.get((SCHEMA, "principals"), [])}:
        changes.append(_move_principal_roles(conn))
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


def _rename_managed_columns() -> _Change:
    """Explicit step (SYNC_STEPS 3). A phase 1 managed connection's columns
    become the agent-owned connection's: ``managed_agent_id`` is ``agent_id``
    and ``managed_source`` is ``agent_source``."""
    alter = f"ALTER TABLE {SCHEMA}.connections"
    return (
        f"renamed {SCHEMA}.connections.managed_agent_id and managed_source to "
        "agent_id and agent_source",
        [
            text(f"{alter} RENAME COLUMN managed_agent_id TO agent_id"),
            text(f"{alter} RENAME COLUMN managed_source TO agent_source"),
        ],
    )


def _type_connections() -> _Change:
    """Explicit step (SYNC_STEPS 3). Connections get a type: the IBM i
    columns become nullable (other types leave them NULL), ``options``
    gets a default, the one-name-per-owner constraint gives way to the
    per-scope indexes, and an IBM i connection whose JDBC access is ``all``
    is ``read_write``. The rows already there are IBM i connections; the
    added columns' defaults make them ``type ibmi``, ``scope personal``."""
    table = f"{SCHEMA}.connections"
    nullable = ("host", "port", "user_profile", "tls_fingerprint", "password_secret_id")
    return (
        f"typed {table}: IBM i columns nullable, owner-name constraint dropped",
        [
            *(
                text(f"ALTER TABLE {table} ALTER COLUMN {column} DROP NOT NULL")
                for column in nullable
            ),
            text(f"ALTER TABLE {table} ALTER COLUMN port DROP DEFAULT"),
            text(f"ALTER TABLE {table} ALTER COLUMN options SET DEFAULT '{{}}'::jsonb"),
            text(f"ALTER TABLE {table} DROP CONSTRAINT connections_owner_name_key"),
            text(
                f"UPDATE {table} SET access = 'read_write' "
                "WHERE options->>'access' = 'all'"
            ),
        ],
    )


# A phase 1 agent-owned connection's name (connections.service.managed_name)
# in SQL: ``<agent>.<source>``, else ``agent-<12 hex of sha256(agent)>.<source>``.
_MANAGED_NAME = (
    "CASE WHEN s.agent_id || '.' || s.source "
    "~ '^[A-Za-z0-9_$#@][A-Za-z0-9_$#@.-]{0,63}$' "
    "THEN s.agent_id || '.' || s.source "
    "ELSE 'agent-' || left(encode(sha256(convert_to(s.agent_id, 'UTF8')), 'hex'), 12)"
    " || '.' || s.source END"
)


def _drop_bindings(
    conn: Connection, existing: set[str], connection_columns: set[str]
) -> list[_Change]:
    """Explicit step (SYNC_STEPS 4). Profile-slot bindings and default
    connections are gone: each ``agent_bindings`` row is carried on the step
    (``binding dropped: agent <id> slot <slot> was bound to
    <owner>/<connection>``, the line an operator converts a v2 agent from,
    logged once the sync commits), then the table is dropped;
    then the index ``connections_owner_default_key`` and the column
    ``connections.is_default`` are."""
    changes: list[_Change] = []
    if "agent_bindings" in existing:
        rows = conn.execute(
            text(
                f"SELECT b.agent_id, b.slot, p.name, c.name "
                f"FROM {SCHEMA}.agent_bindings b "
                f"JOIN {SCHEMA}.connections c ON c.id = b.connection_id "
                f"LEFT JOIN {SCHEMA}.principals p ON p.id = c.owner_id "
                "ORDER BY b.agent_id, b.slot"
            )
        ).all()
        lines = [
            f"{_DROPPED}agent {agent_id} slot {slot} was bound to {owner}/{connection}"
            for agent_id, slot, owner, connection in rows
        ]
        changes.append(
            (
                "\n".join(
                    [
                        f"dropped table {SCHEMA}.agent_bindings ({len(rows)} bindings)",
                        *lines,
                    ]
                ),
                [text(f"DROP TABLE {SCHEMA}.agent_bindings")],
            )
        )
    if "is_default" in connection_columns:
        changes.append(
            (
                f"dropped {SCHEMA}.connections.is_default and its index",
                [
                    text(
                        f"DROP INDEX IF EXISTS {SCHEMA}.connections_owner_default_key"
                    ),
                    text(f"ALTER TABLE {SCHEMA}.connections DROP COLUMN is_default"),
                ],
            )
        )
    return changes


def _move_source_documents(conn: Connection) -> _Change:
    """Explicit step (SYNC_STEPS 3). A phase 1 ``agent_sources`` row held its
    source document and secret ids; they move to the source's connection.

    A Toolbox source gets an agent-owned connection, owned by whoever
    applied it (a row whose applier is gone is skipped, then deleted). An
    ibmi source's managed connection takes its document (``type`` left out)
    and secret ids. Each row then records its connection's access, a row
    that still has no connection is deleted, the two columns go, and the
    connection becomes required and RESTRICT. The rows to delete are named
    in this step's summary."""
    sources = f"{SCHEMA}.agent_sources"
    table = f"{SCHEMA}.connections"
    dropped = conn.execute(
        text(
            f"SELECT s.agent_id, s.source FROM {sources} s "
            f"LEFT JOIN {SCHEMA}.principals p ON p.id = s.applied_by "
            "WHERE s.connection_id IS NULL AND (s.type = 'ibmi' OR p.id IS NULL) "
            "ORDER BY s.agent_id, s.source"
        )
    ).all()
    for agent_id, source in dropped:
        logger.warning(
            "ixora schema: source %s/%s has no connection and no applier; "
            "its agent needs an apply",
            agent_id,
            source,
        )
    deleted = ", ".join(f"{a}/{s}" for a, s in dropped) or "none"
    return (
        f"moved {sources}.config and secret_ids onto {table}; deleted sources "
        f"without a connection: {deleted}",
        [
            text(
                f"INSERT INTO {table} (id, type, scope, owner_id, name, agent_id, "
                "agent_source, access, config, secret_ids, options) "
                "SELECT gen_random_uuid(), s.type, 'personal', s.applied_by, "
                f"{_MANAGED_NAME}, s.agent_id, s.source, "
                "coalesce(s.config->>'access', 'read_only'), "
                "s.config - 'type' - 'access', s.secret_ids, '{}'::jsonb "
                f"FROM {sources} s JOIN {SCHEMA}.principals p ON p.id = s.applied_by "
                "WHERE s.type <> 'ibmi' AND s.connection_id IS NULL"
            ),
            text(
                f"UPDATE {sources} s SET connection_id = c.id FROM {table} c "
                "WHERE c.agent_id = s.agent_id AND c.agent_source = s.source "
                "AND s.type <> 'ibmi' AND s.connection_id IS NULL"
            ),
            text(
                f"UPDATE {table} c SET config = s.config - 'type', "
                f"secret_ids = s.secret_ids FROM {sources} s "
                "WHERE s.connection_id = c.id AND s.type = 'ibmi'"
            ),
            text(
                f"UPDATE {sources} s SET access = c.access FROM {table} c "
                "WHERE s.connection_id = c.id"
            ),
            text(f"DELETE FROM {sources} WHERE connection_id IS NULL"),
            text(f"ALTER TABLE {sources} DROP COLUMN config, DROP COLUMN secret_ids"),
            text(f"ALTER TABLE {sources} ALTER COLUMN connection_id SET NOT NULL"),
            text(
                f"ALTER TABLE {sources} "
                "DROP CONSTRAINT agent_sources_connection_id_fkey"
            ),
            text(
                f"ALTER TABLE {sources} ADD CONSTRAINT "
                "agent_sources_connection_id_fkey FOREIGN KEY (connection_id) "
                f"REFERENCES {table} (id) ON DELETE RESTRICT"
            ),
        ],
    )


def _move_principal_roles(conn: Connection) -> _Change:
    """Explicit step. A principal's role moves from ``principals.role`` into
    agno's role store as ``role:<role>`` (``local`` holds none), with one
    ``user.assigned`` row each on agno's change trail, then the column goes. An
    assignment already in the store is kept. agno's tables exist by now
    (:func:`db.migrate.ensure_authz_tables`)."""
    # Imported here: db.session imports the vault, which imports this module.
    from db.session import get_postgres_db

    db = get_postgres_db()
    preparer = conn.dialect.identifier_preparer
    schema = preparer.quote_schema(db.db_schema)
    grouping = f"{schema}.{preparer.quote(db.authz_grouping_table_name)}"
    audit = f"{schema}.{preparer.quote(db.authz_audit_table_name)}"
    move = text(
        f"WITH moved AS (INSERT INTO {grouping} (subject, role) "
        f"SELECT p.name, 'role:' || p.role FROM {SCHEMA}.principals p "
        f"WHERE p.id <> '{LOCAL_PRINCIPAL_ID}' "
        f"AND NOT EXISTS (SELECT 1 FROM {grouping} g WHERE g.subject = p.name) "
        "RETURNING subject, role) "
        f"INSERT INTO {audit} "
        "(event_id, created_at, actor, action, target, before, after) "
        "SELECT replace(gen_random_uuid()::text, '-', ''), "
        "extract(epoch FROM now())::bigint, 'migration', 'user.assigned', "
        "subject, '[]', json_build_array(role)::text FROM moved"
    )
    drop = text(f"ALTER TABLE {SCHEMA}.principals DROP COLUMN role")
    return (
        f"moved {SCHEMA}.principals.role into agno's role store and dropped the column",
        [move, drop],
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
