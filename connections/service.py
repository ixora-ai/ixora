"""Stored database connections: an IBM i sign-on, or a Toolbox source document
(Postgres, MySQL, SQLite and every other type MCP Toolbox knows), owned by a
principal.

A connection has a ``scope``. A *personal* connection is its owner's: only
they change, check or explore it, and an admin reads it. An *instance*
connection is every member's to read, check and explore; only admins add,
change and remove one, and ``owner`` records the admin who added it. A
*SQLite* connection is for admins only, on every surface that lets the
caller choose the SQL: a SQLite file has no login, so the API process's own
files are its boundary.

An *agent-owned* connection holds an ixora/v3 agent's inline source (one per
source; ``agent_id`` and ``agent_source`` say which). Manifest apply creates,
changes and removes it (:meth:`ConnectionsService.put_agent_owned`,
:meth:`~ConnectionsService.remove_agent_owned`), and moves it, with its
secrets, to whoever applied the agent last. Update and remove refuse it
(:class:`ConnectionManaged`), and a name never resolves to one: it is named by
its id.

An IBM i connection keeps its own columns, and its document is rendered from
them. Trust on first use: :meth:`ConnectionsService.probe_certificate` shows
the certificate the Mapepire daemon presents; the caller confirms it and puts
its fingerprint in the document, and :meth:`~ConnectionsService.add` signs on
through that pin before anything is stored. Every job opened on a connection
afterwards checks the same pin before sending the password. The password is
sealed in the vault (kind ``connection.password``, named by the connection id)
bound to the host, port, user, and pinned certificate, and revealed with the
connection row's own copy of them: an edit to the row that redirects the
password to another system, or swaps the pin for an attacker's certificate,
makes it fail to decrypt.

A Toolbox connection stores its document (``config``) with ``${NAME}``
references, and each value in the vault (kind ``connection.secret``, named
``<connection id>/<NAME>``), sealed to the connection id and a digest of the
document: the document decides where a value is sent, so a document changed
outside this service fails to decrypt. Add, update and check sign on through a
one-off Toolbox load of the one source (``toolbox.service.validate``), which
counts toward the same per-principal sign-on limit as an IBM i sign-on.

Synchronous methods that sign on or close pools run the Mapepire coroutines on
the application's event loop (where the pools live) when called from a request
worker thread, and on a fresh loop otherwise. Do not call them from a coroutine.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import builtins
import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter
from collections.abc import (
    Callable,
    Coroutine,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache
from typing import Any, Literal, TypeVar, cast, get_args
from uuid import UUID, uuid4

import anyio
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from pydantic import SecretStr
from sqlalchemy import ColumnElement, Row, delete, func, insert, or_, select, update
from sqlalchemy.engine import Connection as DbConnection
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.errors import ApiError
from auth.context import current_principal
from auth.principals import Principal
from auth.rate_limit import RateLimiter
from connections.signon import SignOn, sign_on
from db.engine import get_engine, violates_constraint
from db.tables import agent_sources, connections, principals
from mapepire import pool as mapepire_pool
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireError,
    MapepireLookupBusy,
    MapepireQueryError,
    certificate_fingerprint,
    close_pool,
    LOOKUP_BUSY,
    fetch_certificate,
    get_pool,
    resolve,
)
from vault import Vault, VaultError, get_vault, redact
from vault.errors import SecretNotFound

Access = Literal["read only", "read call", "all"]
ACCESS_LEVELS: tuple[str, ...] = get_args(Access)
DEFAULT_ACCESS: Access = "read call"
DEFAULT_PORT = 8076
PASSWORD_KIND = "connection.password"
# The vault kind of a Toolbox connection's values (a connection someone added).
SECRET_KIND = "connection.secret"
# The vault kind of an agent-owned connection's values, named
# ``<agent>/<NAME>``: two inline sources of one agent share a name's value.
AGENT_SECRET_KIND = "agent.source.secret"
IBMI = "ibmi"
SQLITE = "sqlite"
SCOPES = ("personal", "instance")
Scope = Literal["personal", "instance"]
# The reference an IBM i connection's rendered document shows for its password.
IBMI_PASSWORD = "PASSWORD"

# What one :meth:`ConnectionsService.query` result may take once parsed
# (mapepire's estimate). Its callers, the manifest and authority checks, copy
# the rows and keep them, so they get a cap below mapepire's free allowance,
# and no share of the result memory. A PARSE_STATEMENT answer naming 45
# objects estimates at about 128 KiB.
CHECK_RESULT_BYTES = 128 * 1024

logger = logging.getLogger(__name__)

_NAME = re.compile(r"[A-Za-z0-9_$#@][A-Za-z0-9_$#@.-]{0,63}")
_USER = re.compile(r"[A-Z$#@][A-Z0-9$#@_]{0,9}")
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
# Sign-on holds (ConnectionsService._sign_on). The IBM i counts every
# rejected sign-on as a profile toward its QMAXSIGN (3 as shipped; QMAXSGNACN
# then disables the profile), whichever client sent it, and only a valid
# sign-on resets the count. Add, check and update sign on as any profile a
# caller names. So once SIGN_ON_REJECTIONS_IN_A_ROW sign-ons as one profile on
# one system were rejected in a row (those in flight count as rejected), they
# hold it, whoever asks, until a sign-on as it succeeds through ixora (theirs,
# or a pool opening a job) or SIGN_ON_HOLD seconds pass. The IBM i's count
# does not expire, so a profile nobody signs on as can still be disabled after
# about a day. A principal runs one sign-on at a time, and is refused once
# SIGN_ON_REJECTIONS of theirs were rejected within SIGN_ON_REJECTION_WINDOW
# seconds. In memory: a restart clears them.
SIGN_ON_REJECTIONS_IN_A_ROW = 2
SIGN_ON_HOLD = 24 * 60 * 60
SIGN_ON_REJECTIONS = 5
SIGN_ON_REJECTION_WINDOW = 15 * 60

# JT400 properties that carry a credential, besides every "...password" one
# ("password", "key ring password"), spaces, '_' and '-' removed. Options are
# stored and shown in plain text; the credentials are the connection's own
# user and vault-sealed password.
_CREDENTIAL_OPTIONS = frozenset({"user", "additionalauthenticationfactor"})


class ConnectionsError(Exception):
    """Base of the connection errors below."""


class InvalidConnection(ConnectionsError, ValueError):
    """A host, user, name, fingerprint, or JDBC option is not acceptable (HTTP 422)."""


class ConnectionNotFound(ConnectionsError):
    """No connection matches the reference (HTTP 404)."""


class ConnectionNameTaken(ConnectionsError):
    """The owner already has a connection with that name (HTTP 409)."""


class ConnectionInUse(ConnectionsError):
    """Agents run on the connection: their sources hold it (HTTP 409
    ``connection_in_use``, ``{"agents": [...]}``)."""

    def __init__(self, agent_ids: Sequence[str]) -> None:
        self.agent_ids = list(agent_ids)
        super().__init__(
            f"Connection is in use by agent(s): {', '.join(self.agent_ids)}; "
            "remove it from their manifests first"
        )


class SignOnFailed(ConnectionsError):
    """The sign-on did not complete: the daemon could not be reached, the IBM i
    refused the credentials, or the profile could not be read (HTTP 400
    ``signon_failed``). The message says which of the three, never why: the
    daemon's own text goes to the server log (:meth:`ConnectionsService._sign_on`)."""


class SignOnThrottled(ConnectionsError):
    """A sign-on refused before it is sent: the IBM i counts each rejected one
    toward the profile's limit, then disables it (HTTP 429 ``rate_limited``)."""


class ConnectionManaged(ConnectionsError):
    """An ixora/v3 agent's manifest declares the connection: change it there
    (HTTP 409 ``connection_managed``)."""

    def __init__(self, name: str, agent_id: str) -> None:
        self.agent_id = agent_id
        super().__init__(
            f"Connection '{name}' belongs to agent {agent_id}'s manifest; change "
            f"the source there and run `ixora agents apply`"
        )


class ConnectionNotOwned(ConnectionsError):
    """Only the owner may change a connection or explore with it (HTTP 403)."""


class OwnerDisabled(ConnectionsError):
    """The connection's owner is disabled: nothing runs on it until the
    owner is enabled again (a tool call refuses at call time)."""

    def __init__(self, owner: str, name: str) -> None:
        self.owner = owner
        self.name = name
        super().__init__(f"Connection {owner}/{name} is unusable: {owner} is disabled")


class OwnerNotAdmin(ConnectionsError):
    """The connection signs in as the instance's own cloud identity
    (``toolbox.render.cloud_identity``) and its owner is no longer an admin:
    nothing runs on it (a Toolbox process does not start)."""

    def __init__(self, owner: str, name: str) -> None:
        self.owner = owner
        self.name = name
        super().__init__(
            f"Connection {owner}/{name} signs in as the instance's own cloud "
            f"identity, which only an admin's connection may: {owner} is not an "
            "admin"
        )


def owner_is_admin(owner: str) -> bool:
    """Whether the active principal ``owner`` holds the admin scope through
    their role; False when they are disabled, hold no role or are gone."""
    from auth.principals import get_principal_service
    from auth.roles import role_scopes
    from auth.scopes import ADMIN_SCOPE

    person = get_principal_service().get(owner)
    return person is not None and ADMIN_SCOPE in role_scopes(person.role)


class CertificateMismatch(ConnectionsError):
    """The daemon's certificate is not the pinned one (HTTP 400)."""

    def __init__(self, expected: str, actual: str | None) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"TLS certificate changed: pinned {expected}, "
            f"presented {actual or 'no certificate'}"
        )


@dataclass(frozen=True)
class CertificateInfo:
    """What the daemon presented, for the user to confirm before trusting it."""

    fingerprint: str  # "sha256:<hex>"
    subject: str
    issuer: str
    not_after: datetime
    self_signed: bool


@dataclass(frozen=True)
class Connection:
    """A connection as callers may see it: no secret values."""

    id: UUID
    owner: str
    name: str
    host: str | None
    port: int | None
    user: str | None
    system_name: str | None
    release: str | None
    special_authorities: list[str]
    group_profile: str | None
    options: dict[str, str]
    tls_fingerprint: str | None
    credential_version: int
    created_at: datetime
    updated_at: datetime
    last_checked_at: datetime | None
    last_used_at: datetime | None
    type: str = IBMI
    scope: str = "personal"
    # ``read_only`` or ``read_write`` (for ibmi, read_write when the JDBC
    # access is ``all``).
    access: str = "read_only"
    # The stored document without type and access; ``{}`` on an ibmi
    # connection someone added.
    config: dict[str, Any] = field(default_factory=dict)
    # NAME -> vault secret id.
    secret_ids: dict[str, UUID] = field(default_factory=dict)
    # The ixora/v3 agent, and its source, that owns this connection; None for
    # a connection someone added.
    agent_id: str | None = None
    agent_source: str | None = None
    owner_id: UUID | None = None
    # Whether its owner is disabled (nothing runs on a personal or
    # agent-owned connection then).
    owner_disabled: bool = False
    # What checking the document of an add or an update reported, such as
    # ``access: read_only is not enforced for type bigquery`` (never stored).
    warnings: list[str] = field(default_factory=list)

    @property
    def jdbc_access(self) -> str | None:
        """An ibmi connection's JDBC access (``read only``, ``read call``,
        ``all``)."""
        return self.options.get("access")

    def document(self) -> dict[str, Any]:
        """The source document: an ibmi connection's rendered from its
        columns (the password as ``${PASSWORD}``), a Toolbox one's as stored,
        with ``access``. ``${NAME}`` references stay text."""
        if self.type == IBMI and self.agent_id is not None:
            # As the manifest wrote it: its references are the agent's.
            return {"type": IBMI, **self.config}
        if self.type == IBMI:
            return {
                "type": IBMI,
                "host": self.host,
                "port": self.port,
                "user": self.user,
                "password": f"${{{IBMI_PASSWORD}}}",
                "fingerprint": self.tls_fingerprint,
                "options": dict(self.options),
            }
        return {"type": self.type, **self.config, "access": self.access}

    def secret_names(self) -> list[str]:
        """The ``${NAME}`` references of the document."""
        if self.type == IBMI and self.agent_id is None:
            return [IBMI_PASSWORD]
        return _references(self.config)


@dataclass(frozen=True)
class ConnectionTarget:
    """What the toolkit needs to run one call on a connection."""

    connection_id: UUID
    name: str
    user: str
    system_name: str | None
    server: DaemonServer  # pinned; the password inside is a SecretStr
    jdbc_options: dict[str, str]  # always includes "access"
    access: Access
    pool_key: str  # f"conn:{id}:v{credential_version}", ":explore" appended to explore
    # The owner's name: the pool's host lookups count against them.
    owner: str


@dataclass(frozen=True)
class Updated:
    """An update's connection and what it replaced: the agents that run on
    the connection, the Toolbox processes stopped so the next call starts on
    the new settings, and the agents whose applied access stays narrower than
    the connection's new access until they are applied again."""

    connection: Connection
    agents: builtins.list[str] = field(default_factory=builtins.list)
    processes: int = 0
    agents_kept_narrow: builtins.list[str] = field(default_factory=builtins.list)


# ---------------------------------------------------------------------------
# Input rules
# ---------------------------------------------------------------------------


def normalize_host(host: str) -> str:
    host = host.strip()
    if not host or any(ch.isspace() or ch in "/?#@" for ch in host):
        raise InvalidConnection(f"Not a host name or address: {host!r}")
    return host


def normalize_port(port: int) -> int:
    if not 1 <= port <= 65535:
        raise InvalidConnection(f"Not a port number: {port}")
    return port


def normalize_user(user: str) -> str:
    """The IBM i user profile name, upper case."""
    profile = user.strip().upper()
    if not _USER.fullmatch(profile):
        raise InvalidConnection(
            f"Not an IBM i user profile name: {user!r} (up to 10 characters: "
            "letters, digits, $ # @ _)"
        )
    return profile


def validate_name(name: str) -> str:
    """A connection name: no ``/`` (it separates ``<owner>/<name>``) and not an id."""
    if not _NAME.fullmatch(name) or _is_uuid(name):
        raise InvalidConnection(
            f"Not a connection name: {name!r} (up to 64 characters: letters, "
            "digits, _ $ # @ . -)"
        )
    return name


def normalize_fingerprint(value: str) -> str:
    """``sha256:<hex>`` in lower case, from that form, colon-separated hex, or bare hex."""
    digits = value.strip().lower().removeprefix("sha256:").replace(":", "")
    if not _SHA256_HEX.fullmatch(digits):
        raise InvalidConnection(
            "A certificate fingerprint is sha256:<64 hex digits>, as "
            "POST /connections/probe returns it"
        )
    return "sha256:" + digits


def merged_options(
    current: Mapping[str, str],
    changes: Mapping[str, str] | None = None,
    unset: Sequence[str] = (),
) -> dict[str, str]:
    """``current`` with ``unset`` removed and ``changes`` applied.

    ``access`` is always present: unsetting it restores ``read call``.
    """
    options = {key: value for key, value in current.items() if key not in unset}
    options.update(changes or {})
    options.setdefault("access", DEFAULT_ACCESS)
    for key, value in options.items():
        if not key.strip() or any(ch in key + value for ch in ";="):
            raise InvalidConnection(
                f"JDBC option {key!r}: the key must not be empty, and neither "
                "key nor value may contain ';' or '='"
            )
        name = re.sub(r"[\s_-]", "", key.lower())
        if name in _CREDENTIAL_OPTIONS or "password" in name:
            raise InvalidConnection(
                f"JDBC option {key!r} carries a credential, and options are "
                "stored in plain text: the connection's user and password are "
                "its own fields"
            )
    if options["access"] not in ACCESS_LEVELS:
        raise InvalidConnection(
            f"access must be one of {', '.join(repr(a) for a in ACCESS_LEVELS)}"
        )
    return options


def certificate_info(der: bytes) -> CertificateInfo:
    """Read a DER certificate for a person to decide whether to trust it."""
    try:
        cert = x509.load_der_x509_certificate(der)
    except ValueError as exc:
        raise SignOnFailed(f"The daemon's certificate cannot be read: {exc}") from None
    try:
        cert.verify_directly_issued_by(cert)
        self_signed = True
    except (ValueError, TypeError, InvalidSignature):
        self_signed = False
    return CertificateInfo(
        fingerprint=certificate_fingerprint(der),
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
        not_after=cert.not_valid_after_utc,
        self_signed=self_signed,
    )


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------

T = TypeVar("T")


def _run(fn: Callable[..., Coroutine[Any, Any, T]], *args: Any) -> T:
    """Run ``fn(*args)`` to completion from synchronous code.

    From a request's worker thread it runs on the application's event loop,
    which owns the Mapepire pools; elsewhere (scripts, tests) on a new loop.
    ``anyio`` decides which before calling ``fn``.
    """
    try:
        return anyio.from_thread.run(fn, *args)
    except anyio.NoEventLoopError:
        return asyncio.run(fn(*args))


async def _presented(server: DaemonServer, person: str) -> tuple[str, str]:
    """The fingerprint of the certificate ``server``'s daemon presents now, and
    the address that presented it. The host is looked up once, for ``person``,
    so the sign-on can go to that same address."""
    addresses = await resolve(server.host, server.port, person)
    der, address = await fetch_certificate(
        server.host, server.port, addresses=addresses
    )
    return certificate_fingerprint(der), address


def _unreachable(where: str) -> str:
    return (
        f"Could not sign on at {where}: the host is unreachable, does not "
        "speak TLS on that port, or is not a Mapepire daemon"
    )


def _pool_key(connection_id: UUID, version: int) -> str:
    return f"conn:{connection_id}:v{version}"


def _read_only_pool_key(connection_id: UUID, version: int) -> str:
    """The pool of the agents whose source caps an ``all`` connection at
    ``read call`` (:func:`read_only_target`): its jobs never share state with
    the connection's own."""
    return f"{_pool_key(connection_id, version)}:ro"


def read_only_target(target: ConnectionTarget) -> ConnectionTarget:
    """``target`` capped at JDBC access ``read call`` on its own pool, when its
    connection allows ``all``; else ``target``."""
    if target.access != "all":
        return target
    return replace(
        target,
        jdbc_options={**target.jdbc_options, "access": "read call"},
        access="read call",
        pool_key=f"{target.pool_key}:ro",
    )


def _explore_pool_key(connection_id: UUID, version: int) -> str:
    """Exploration's own pool: its jobs never share state with agent runs."""
    return f"{_pool_key(connection_id, version)}:explore"


def _bound(host: str, port: int, user: str, fingerprint: str) -> dict[str, Any]:
    """The fields the password is sealed to: where it is sent, as whom, and the
    certificate that host must present."""
    return {"host": host, "port": port, "user": user, "tls_fingerprint": fingerprint}


def _row_bound(row: Row[Any]) -> dict[str, Any]:
    return _bound(row.host, row.port, row.user_profile, row.tls_fingerprint)


def _server(row: Row[Any], password: SecretStr, fingerprint: str) -> DaemonServer:
    return DaemonServer(
        host=row.host,
        port=row.port,
        user=row.user_profile,
        password=password,
        fingerprint=fingerprint,
    )


def _target(
    row: Row[Any], password: SecretStr, options: dict[str, str], pool_key: str
) -> ConnectionTarget:
    return ConnectionTarget(
        connection_id=row.id,
        name=row.name,
        user=row.user_profile,
        system_name=row.system_name,
        server=_server(row, password, row.tls_fingerprint),
        jdbc_options=options,
        access=cast(Access, options["access"]),
        pool_key=pool_key,
        owner=row.owner,
    )


def _profile(info: SignOn) -> dict[str, Any]:
    """Column values the sign-on refreshes."""
    return {
        "system_name": info.system_name,
        "release": info.release,
        "special_authorities": info.special_authorities,
        "group_profile": info.group_profile,
        "last_checked_at": func.now(),
    }


def _to_connection(row: Row[Any]) -> Connection:
    return Connection(
        id=row.id,
        owner=row.owner,
        name=row.name,
        host=row.host,
        port=row.port,
        user=row.user_profile,
        system_name=row.system_name,
        release=row.release,
        special_authorities=list(row.special_authorities),
        group_profile=row.group_profile,
        options=dict(row.options),
        tls_fingerprint=row.tls_fingerprint,
        credential_version=row.credential_version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_checked_at=row.last_checked_at,
        last_used_at=row.last_used_at,
        type=row.type,
        scope=row.scope,
        access=row.access,
        config=dict(row.config),
        secret_ids={k: UUID(str(v)) for k, v in (row.secret_ids or {}).items()},
        agent_id=row.agent_id,
        agent_source=row.agent_source,
        owner_id=row.owner_id,
        owner_disabled=row.owner_disabled_at is not None,
    )


def managed_name(agent_id: str, source: str) -> str:
    """An agent-owned connection's name: ``<agent>.<source>``;
    ``agent-<hash>.<source>`` when the agent id makes no valid connection
    name (a character it refuses, or past 64). ``db.tables`` writes the same
    rule in SQL for the migration."""
    name = f"{agent_id}.{source}"
    if _NAME.fullmatch(name) and not _is_uuid(name):
        return name
    digest = hashlib.sha256(agent_id.encode()).hexdigest()[:12]
    return f"agent-{digest}.{source}"


def _references(value: Any) -> list[str]:
    """The ``${NAME}`` references in ``value``'s strings, once each, in order."""
    from app.manifest.v3 import references

    return list(dict.fromkeys(references(value)))


def ibmi_access(options: Mapping[str, str]) -> str:
    """The ``access`` column of an ibmi connection: its JDBC access ``all``
    is ``read_write``, anything else ``read_only``."""
    return "read_write" if options.get("access") == "all" else "read_only"


def document_digest(type_: str, config: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a stored document, type included: a
    Toolbox connection's secrets are sealed to it."""
    canonical = json.dumps(
        {**config, "type": type_}, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _secret_bound(
    connection_id: UUID, type_: str, config: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "connection": str(connection_id),
        "document": document_digest(type_, config),
    }


def _admin_required(what: str) -> ApiError:
    return ApiError(403, "admin_required", f"Only an admin {what}")


def _refuse_admin_only(
    principal: Principal, type_: str, config: Mapping[str, Any], name: str
) -> None:
    """Refuse a non-admin a connection only an admin adds, changes, checks,
    explores or names: a SQLite file (403 ``sqlite_admin_only``), or one
    that signs in as the instance's own cloud identity
    (``toolbox.render.cloud_identity`` of its type and document; 403
    ``source_admin_only``)."""
    from toolbox.render import cloud_identity

    if principal.is_admin:
        return
    if type_ == SQLITE:
        raise ApiError(
            403,
            "sqlite_admin_only",
            f"Connection '{name}' is a SQLite file: only an admin adds, changes, "
            "checks or explores one. A SQLite file has no login, so a statement "
            "can create and write any file the instance can write.",
        )
    cloud = cloud_identity(type_, config)
    if cloud is not None:
        raise ApiError(
            403,
            "source_admin_only",
            f"Connection '{name}' is {cloud}: only an admin adds, "
            "changes, checks or explores one, because it signs in as the "
            "instance's own cloud identity.",
        )


_ROWS = select(
    connections,
    principals.c.name.label("owner"),
    principals.c.disabled_at.label("owner_disabled_at"),
).join(principals, connections.c.owner_id == principals.c.id)


def _visible(principal: Principal) -> ColumnElement[bool]:
    """The rows ``principal`` may read: every instance connection, and their
    own personal and agent-owned ones (an admin, everyone's)."""
    if principal.is_admin:
        return connections.c.id.is_not(None)
    return (connections.c.scope == "instance") | (
        connections.c.owner_id == principal.id
    )


def _matching(principal: Principal, ref: str, scope: str | None) -> ColumnElement[bool]:
    """The rows ``ref`` may name for ``principal``: an id (any row they may
    read), ``<owner>/<name>`` (a personal connection; another owner's for an
    admin only), or a name among the connections that are not agent-owned:
    their personal one, and the instance one. ``scope`` picks one of the two."""
    if _is_uuid(ref):
        return (connections.c.id == UUID(ref)) & _visible(principal)
    named = connections.c.agent_id.is_(None)
    if "/" in ref:
        owner_name, name = ref.split("/", 1)
        clause = (
            named
            & (connections.c.scope == "personal")
            & (principals.c.name == owner_name)
            & (connections.c.name == name)
        )
        if not principal.is_admin:
            clause = clause & (connections.c.owner_id == principal.id)
        return clause
    personal = (connections.c.scope == "personal") & (
        connections.c.owner_id == principal.id
    )
    instance = connections.c.scope == "instance"
    candidates = {"personal": personal, "instance": instance}.get(
        scope or "", or_(personal, instance)
    )
    return named & (connections.c.name == ref) & candidates


def _name_taken(exc: IntegrityError, name: str, scope: str) -> Exception:
    if violates_constraint(exc, "connections_personal_name_key"):
        return ConnectionNameTaken(f"You already have a connection named '{name}'")
    if violates_constraint(exc, "connections_instance_name_key"):
        return ConnectionNameTaken(f"An instance connection named '{name}' exists")
    return exc


def _refuse_missing_sqlite(
    config: Mapping[str, Any], values: Mapping[str, SecretStr]
) -> None:
    """Toolbox creates a missing SQLite file when the source may write, so a
    typo would make a new empty database: refuse a path with no file."""
    database = config.get("database")
    if not isinstance(database, str):
        return
    whole = re.fullmatch(r"\$\{([A-Z][A-Z0-9_]*)\}", database)
    if whole is not None and whole.group(1) in values:
        database = values[whole.group(1)].get_secret_value()
    if database == ":memory:" or database.startswith("file:") or "${" in database:
        return
    if not os.path.isfile(database):
        raise ApiError(
            422,
            "toolbox_rejected",
            "No SQLite file at that database path in the instance; Ixora does "
            "not create one",
        )


def _secrets_of(row: Row[Any]) -> builtins.list[UUID]:
    """The vault secrets a connection row holds: its password, its values."""
    ids = [UUID(str(i)) for i in (row.secret_ids or {}).values()]
    if row.password_secret_id is not None:
        ids.append(row.password_secret_id)
    return ids


def _delete_secret(
    vault: Vault, secret_id: UUID, actor: Principal | None, tx: DbConnection
) -> None:
    try:
        vault.delete(
            secret_id,
            actor=None if actor is None else actor.name,
            via=None if actor is None else actor.via,
            conn=tx,
        )
    except SecretNotFound:
        pass


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class ConnectionsService:
    def __init__(
        self, engine: Engine | None = None, vault: Vault | None = None
    ) -> None:
        self._engine = engine
        self._vault = vault
        # connection id → the target built for its current credential version
        self._targets: dict[UUID, ConnectionTarget] = {}
        # Sign-on holds (SIGN_ON_HOLD). A profile on a system is keyed by
        # (pinned fingerprint, user): a host has many names (case, address,
        # alias) but one certificate, checked before the pair is counted.
        self._signing = threading.Lock()
        # pair -> (rejections in a row, when the last one was recorded)
        self._in_a_row: dict[tuple[str, str], tuple[int, float]] = {}
        # pair -> its sign-ons in flight, the pin checked
        self._pending: Counter[tuple[str, str]] = Counter()
        self._signing_for: set[UUID] = set()
        self._rejections = RateLimiter(SIGN_ON_REJECTIONS, SIGN_ON_REJECTION_WINDOW)

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def _secrets(self) -> Vault:
        return self._vault or get_vault()

    def _row(self, where: ColumnElement[bool]) -> Row[Any] | None:
        with self._db().connect() as db:
            return db.execute(_ROWS.where(where)).one_or_none()

    def _by_id(self, connection_id: UUID) -> Row[Any]:
        row = self._row(connections.c.id == connection_id)
        if row is None:
            raise ConnectionNotFound(f"Connection '{connection_id}' not found")
        return row

    @staticmethod
    def _by_id_in(tx: DbConnection, connection_id: UUID) -> Connection:
        return _to_connection(
            tx.execute(_ROWS.where(connections.c.id == connection_id)).one()
        )

    def _reveal(
        self,
        row: Row[Any],
        *,
        purpose: str,
        actor: Principal | None,
        agent_id: str | None = None,
        run_id: str | None = None,
    ) -> SecretStr:
        password = self._secrets().reveal(
            row.password_secret_id,
            purpose=purpose,
            actor=None if actor is None else actor.name,
            via=None if actor is None else actor.via,
            agent_id=agent_id,
            run_id=run_id,
            bound=_row_bound(row),
        )
        # The vault masks the password; mask the Basic-auth value each job's
        # upgrade request carries too (DaemonServer.auth_header).
        basic = f"{row.user_profile}:{password.get_secret_value()}".encode()
        redact.register(
            base64.b64encode(basic).decode("ascii"), owner=row.password_secret_id
        )
        return password

    def _admit(self, actor: Principal) -> None:
        """Hold ``actor``'s one sign-on at a time, or refuse it."""
        with self._signing:
            if actor.id in self._signing_for:
                raise SignOnThrottled(
                    "Another sign-on of yours is in progress. Try again when it ends"
                )
            if self._rejections.full(str(actor.id)):
                raise SignOnThrottled(
                    f"{SIGN_ON_REJECTIONS} of your sign-ons were rejected in "
                    f"the last {SIGN_ON_REJECTION_WINDOW // 60} minutes. Try "
                    "again later"
                )
            self._signing_for.add(actor.id)

    def _rejections_in_a_row(self, pair: tuple[str, str], now: float) -> int:
        count, at = self._in_a_row.get(pair, (0, now))
        return count if at + SIGN_ON_HOLD > now else 0

    def _hold(self, pair: tuple[str, str]) -> float:
        """Count a sign-on as ``pair`` (pin, user) in flight and return when it
        began, or refuse it: even if every sign-on in flight is rejected, the
        pair stays within :data:`SIGN_ON_REJECTIONS_IN_A_ROW`.

        One message for every cause, so that it tells no one when someone
        else's sign-on was rejected, or that one is in progress.
        """
        user = pair[1]
        with self._signing:
            now = time.monotonic()
            if (
                self._rejections_in_a_row(pair, now) + self._pending[pair]
                >= SIGN_ON_REJECTIONS_IN_A_ROW
            ):
                raise SignOnThrottled(
                    f"Sign-ons as {user} to this IBM i are on hold: the IBM i "
                    "disables a profile after a few rejected sign-ons in a row "
                    "(QMAXSIGN). If the password is right, confirm it by signing "
                    "on another way (for example 5250 or ACS), then try again "
                    f"later. The hold ends when a sign-on as {user} succeeds "
                    f"through ixora, or within {SIGN_ON_HOLD // 3600} hours"
                )
            self._pending[pair] += 1
            return now

    def _settle(
        self,
        actor: Principal,
        pair: tuple[str, str],
        began: float,
        signed_on: bool | None,
    ) -> None:
        """End a sign-on :meth:`_hold` counted: ``False``, the IBM i rejected
        it; ``True``, it accepted it; ``None``, neither is known."""
        with self._signing:
            self._pending[pair] -= 1
            if not self._pending[pair]:
                del self._pending[pair]
            if signed_on:
                self._clear(pair, began)
            elif signed_on is False:
                now = time.monotonic()
                count = self._rejections_in_a_row(pair, now)
                # Bounded: a record lasts SIGN_ON_HOLD, and a principal adds
                # at most SIGN_ON_REJECTIONS per SIGN_ON_REJECTION_WINDOW.
                self._in_a_row = {
                    k: v for k, v in self._in_a_row.items() if v[1] + SIGN_ON_HOLD > now
                }
                self._in_a_row[pair] = (count + 1, now)
                self._rejections.check(str(actor.id))

    def _clear(self, pair: tuple[str, str], began: float) -> None:
        """A sign-on as ``pair`` that began at ``began`` succeeded, which resets
        the IBM i's count: forget the rejections recorded by then. One recorded
        later may have reached the IBM i after it, so it stays."""
        recorded = self._in_a_row.get(pair)
        if recorded is not None and recorded[1] <= began:
            del self._in_a_row[pair]

    def signed_on(self, server: DaemonServer, began: float) -> None:
        """A pool's job signed on to ``server`` (``mapepire.pool.on_sign_on``),
        in a sign-on that began at ``began``: lift its pair's hold. Runs on the
        event loop, so it only takes the lock that guards a few dict updates."""
        if server.fingerprint:
            with self._signing:
                self._clear((server.fingerprint, server.user), began)

    def _sign_on(
        self, actor: Principal, server: DaemonServer, options: dict[str, str]
    ) -> SignOn:
        """Sign on for ``actor``, held as :data:`SIGN_ON_HOLD` says.

        The daemon must present the pinned certificate before the sign-on
        counts toward the profile's hold: a host that does not present it holds
        no one else's sign-on. The host is looked up once, for ``actor``, and
        the sign-on goes to the address that presented the certificate.

        Any principal names any host and port here, so a failure says no more
        than :meth:`probe_certificate` would about the network: the
        certificate presented when it is not the pinned one (the probe shows
        it too), a rejection once the pin matched, and otherwise one message.
        The daemon's own text goes to the server log.
        """
        where = f"{server.host}:{server.port}"
        pin = server.fingerprint or ""
        self._admit(actor)
        try:
            try:
                presented, address = _run(_presented, server, actor.name)
            except MapepireError as exc:
                logger.info(
                    "sign-on to %s as %s for %s failed: no certificate: %.300r",
                    where,
                    server.user,
                    actor.name,
                    str(exc),
                )
                if isinstance(exc, MapepireLookupBusy):
                    raise SignOnFailed(
                        f"Could not sign on at {where}: {LOOKUP_BUSY}"
                    ) from None
                raise SignOnFailed(_unreachable(where)) from None
            if presented != pin:
                logger.info(
                    "sign-on to %s as %s for %s refused: it presents %s, not %s",
                    where,
                    server.user,
                    actor.name,
                    presented,
                    pin,
                )
                raise CertificateMismatch(pin, presented)
            pair = (pin, server.user)
            began = self._hold(pair)
            signed_on: bool | None = None
            try:
                info = _run(sign_on, server, options, address)
                signed_on = True
                return info
            except MapepireError as exc:
                rejected = isinstance(exc, MapepireAuthError)
                logger.log(
                    logging.WARNING if rejected else logging.INFO,
                    "sign-on to %s as %s for %s failed: %.300r",
                    where,
                    server.user,
                    actor.name,
                    str(exc),
                )
                if isinstance(exc, MapepireCertificateError) and exc.actual:
                    raise CertificateMismatch(exc.expected, exc.actual) from None
                if rejected:
                    signed_on = False
                    raise SignOnFailed(
                        f"{where} rejected the sign-on as {server.user}: a wrong or "
                        "expired password, or an unknown or disabled user profile"
                    ) from None
                if isinstance(exc, MapepireQueryError):
                    signed_on = True  # the IBM i took the sign-on, not its query
                    raise SignOnFailed(
                        f"Signed on to {where} as {server.user}, but the sign-on "
                        "query failed (the server log has the reason)"
                    ) from None
                raise SignOnFailed(_unreachable(where)) from None
            finally:
                self._settle(actor, pair, began, signed_on)
        finally:
            with self._signing:
                self._signing_for.discard(actor.id)

    def retire(self, connection_id: UUID, version: int) -> None:
        """Forget the target of ``version`` and close its pools (agent runs and
        exploration)."""
        self._targets.pop(connection_id, None)
        _run(close_pool, _pool_key(connection_id, version))
        _run(close_pool, _read_only_pool_key(connection_id, version))
        _run(close_pool, _explore_pool_key(connection_id, version))

    # -- documents and secrets ----------------------------------------------

    @staticmethod
    def _normalized(document: Any) -> tuple[dict[str, Any], list[str]]:
        """A request's document, checked as a manifest source is
        (:func:`app.manifest.v3.source_document`), with ``access`` (Toolbox)
        or ``port`` (ibmi) filled in, and the warnings it carries. An ibmi
        document also needs its ``fingerprint``, and writes ``host`` and
        ``user`` out: only the password is a reference. 422
        ``invalid_connection`` otherwise."""
        from app.manifest.schema import ManifestError
        from app.manifest.v3 import REF, source_document

        if not isinstance(document, Mapping):
            raise InvalidConnection("document: must be an object")
        try:
            doc, warnings = source_document("document", document)
        except ManifestError as exc:
            raise InvalidConnection(str(exc)) from None
        if doc["type"] != IBMI:
            return doc, warnings
        if "fingerprint" not in doc:
            raise InvalidConnection(
                "document.fingerprint: an IBM i connection needs the TLS "
                "certificate it trusts, as POST /connections/probe returns it"
            )
        for key in ("host", "user"):
            if REF.search(doc[key]):
                raise InvalidConnection(
                    f"document.{key}: write the value itself; only the password "
                    "is a reference"
                )
        return {
            **doc,
            "host": normalize_host(doc["host"]),
            "user": normalize_user(doc["user"]),
            "options": merged_options({}, doc.get("options")),
        }, warnings

    @staticmethod
    def _values(
        type_: str,
        refs: Sequence[str],
        sent: Mapping[str, SecretStr],
        stored: Mapping[str, SecretStr],
    ) -> dict[str, SecretStr]:
        """The value of each reference: the one sent, else the stored one.
        Refuses a value the document does not reference (422), a missing one
        (400 ``secret_missing``) and one that cannot reach the database
        unchanged (400 ``secret_invalid``)."""
        from toolbox.service import secret_value_ok

        extra = sorted(set(sent) - set(refs))
        if extra:
            raise InvalidConnection(
                f"secrets: the document does not reference {', '.join(extra)}"
            )
        missing = [n for n in refs if n not in sent and n not in stored]
        if missing:
            raise ApiError(
                400,
                "secret_missing",
                f"No value for {', '.join(missing)}: send "
                f"{'it' if len(missing) == 1 else 'them'} in secrets. A stored "
                "value is reused only while the document is unchanged.",
                names=missing,
            )
        values = {n: sent.get(n) or stored[n] for n in refs}
        reasons = {
            n: reason
            for n, v in values.items()
            if (
                reason := (
                    ("is empty" if not v.get_secret_value() else None)
                    if type_ == IBMI
                    else secret_value_ok(v.get_secret_value())
                )
            )
            is not None
        }
        if reasons:
            raise ApiError(
                400,
                "secret_invalid",
                "; ".join(f"{n} {reason}" for n, reason in reasons.items()),
                names=list(reasons),
            )
        return values

    @staticmethod
    def _check_document(
        principal: Principal,
        scope: str,
        doc: Mapping[str, Any],
        values: Mapping[str, SecretStr],
    ) -> None:
        """The host check (:func:`sources.service.check_document`)."""
        from sources.service import check_document

        check_document(str(doc["type"]), doc, principal, scope, values=values)

    def _reveal_values(
        self,
        row: Row[Any],
        *,
        purpose: str,
        actor: Principal | None,
        via: str | None = None,
        agent_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, SecretStr]:
        """A Toolbox connection's stored values, by name. A value of a
        connection someone added is revealed with the row's own document
        digest, so a document changed outside this service fails here.
        ``via``, ``agent_id`` and ``run_id`` replace the audit row's own
        (the actor's ``via``, the row's agent)."""
        bound = (
            _secret_bound(row.id, row.type, row.config)
            if row.agent_id is None
            else None
        )
        return {
            name: self._secrets().reveal(
                UUID(str(secret_id)),
                purpose=purpose,
                actor=None if actor is None else actor.name,
                via=via or (None if actor is None else actor.via),
                agent_id=agent_id or row.agent_id,
                run_id=run_id,
                bound=bound,
            )
            for name, secret_id in (row.secret_ids or {}).items()
        }

    def _toolbox_sign_on(
        self,
        actor: Principal,
        name: str,
        type_: str,
        config: Mapping[str, Any],
        access: str,
        values: Mapping[str, SecretStr],
    ) -> None:
        """Load the one source in a one-off Toolbox process
        (``toolbox.service.validate``), which connects it on most types; a
        type that connects only at its first call is checked as far as
        Toolbox loads it. 422 ``toolbox_rejected`` with
        Toolbox's text, masked and shortened, when it does not. Counts as a
        sign-on of ``actor``: one at a time, and a rejection toward their
        limit (429 ``rate_limited``)."""
        import toolbox.service as toolbox

        if not toolbox.available():
            raise ApiError(
                501,
                "toolbox_not_installed",
                f"This instance has no MCP Toolbox binary, so it cannot connect "
                f"a {type_} connection.",
            )
        if type_ == SQLITE:
            _refuse_missing_sqlite(config, values)
        from sources.service import child_env_names, original_names

        # As apply and a run render it: under the connection's name, with
        # each reference as its child name (IXS0_NAME), so a reference named
        # after a driver's own variable (PGSSLMODE) reaches no driver here
        # either.
        rendered, env = child_env_names(
            {name: {"type": type_, **config, "access": access}}, {name: dict(values)}
        )
        with self.toolbox_sign_on(actor):
            try:
                toolbox.validate(rendered, {}, [], env)
            except toolbox.ToolboxNotInstalled as exc:
                raise ApiError(501, "toolbox_not_installed", exc.detail) from None
            except toolbox.ToolboxRejected as exc:
                raise ApiError(
                    422, "toolbox_rejected", original_names(exc.detail)
                ) from None
            except toolbox.SourceInvalid as exc:
                raise InvalidConnection(f"document: {exc}") from None

    @contextmanager
    def toolbox_sign_on(self, actor: Principal) -> Iterator[None]:
        """Hold the body as one sign-on of ``actor`` that loads Toolbox
        sources: one at a time, and refused (``SignOnThrottled``) once their
        rejections reach the limit. The body raising
        ``toolbox.service.ToolboxRejected``, or the 422 ``toolbox_rejected``
        made of one, counts as a rejection, unless it is a
        ``toolbox.service.ToolboxParseError`` (Toolbox could not parse the
        document, so it reached no database). Only the exception's type
        decides, never its text, which a source can echo."""
        import toolbox.service as toolbox

        self._admit(actor)
        rejected = False
        try:
            yield
        except Exception as exc:
            cause: BaseException | None = None
            if isinstance(exc, toolbox.ToolboxRejected):
                cause = exc
            elif isinstance(exc, ApiError) and exc.error_id == "toolbox_rejected":
                # The 422 is raised from the rejection (``from None`` keeps
                # it as the context); one made of nothing counts.
                cause = exc.__context__ or exc
            rejected = cause is not None and not isinstance(
                cause, toolbox.ToolboxParseError
            )
            raise
        finally:
            with self._signing:
                self._signing_for.discard(actor.id)
            if rejected:
                self._rejections.check(str(actor.id))

    # -- finding and permissions ---------------------------------------------

    def _find(
        self, principal: Principal, ref: str, scope: str | None = None
    ) -> Row[Any]:
        """The row ``ref`` names for ``principal`` (:func:`_matching`): their
        personal connection before the instance one of the same name."""
        if scope is not None and scope not in SCOPES:
            raise InvalidConnection(f"scope must be one of {', '.join(SCOPES)}")
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(_matching(principal, ref, scope))).all()
        if not rows:
            raise ConnectionNotFound(f"Connection '{ref}' not found")
        return next((r for r in rows if r.scope == "personal"), rows[0])

    @staticmethod
    def _may_change(principal: Principal, row: Row[Any], ref: str) -> None:
        """Update and remove: an agent-owned connection changes only through
        apply (409), an instance one by an admin (403), a personal one by its
        owner (403, admins included)."""
        if row.agent_id is not None:
            raise ConnectionManaged(row.name, row.agent_id)
        if row.scope == "instance":
            if not principal.is_admin:
                raise _admin_required("changes or removes an instance connection")
        elif row.owner_id != principal.id:
            raise ConnectionNotOwned(
                f"Connection '{ref}' belongs to {row.owner}; only its owner changes it"
            )
        _refuse_admin_only(principal, row.type, row.config, row.name)

    @staticmethod
    def _may_use(principal: Principal, row: Row[Any], ref: str, verb: str) -> None:
        """Check and explore: a personal or agent-owned connection by its
        owner only (admins included), an instance one by every member; a
        SQLite one or one of a cloud-identity type by admins only."""
        if row.scope != "instance" and row.owner_id != principal.id:
            raise ConnectionNotOwned(
                f"Connection '{ref}' belongs to {row.owner}; only its owner {verb}s it"
            )
        _refuse_admin_only(principal, row.type, row.config, row.name)

    # -- public API ----------------------------------------------------------

    async def probe_certificate(
        self, host: str, port: int = DEFAULT_PORT, *, person: str
    ) -> CertificateInfo:
        """The certificate the Mapepire daemon at ``host:port`` presents, unverified.

        Any principal may probe any host, so a failure says only that no
        certificate could be read, never why (refused, timed out, not TLS, a
        lookup refused): the answer is not a map of the network the API sits
        in. ``person`` is who probes; the host is looked up for them.
        """
        host, port = normalize_host(host), normalize_port(port)
        try:
            addresses = await resolve(host, port, person)
            der, _ = await fetch_certificate(host, port, addresses=addresses)
        except MapepireError as exc:
            logger.info("certificate probe of %s:%s failed: %s", host, port, exc)
            if isinstance(exc, MapepireLookupBusy):
                raise SignOnFailed(
                    f"Could not read a TLS certificate from {host}:{port}: "
                    f"{LOOKUP_BUSY}"
                ) from None
            raise SignOnFailed(
                f"Could not read a TLS certificate from {host}:{port}: the host "
                "is unreachable or does not speak TLS on that port"
            ) from None
        return certificate_info(der)

    def add(
        self,
        owner: Principal,
        *,
        name: str,
        document: Mapping[str, Any],
        secrets: Mapping[str, SecretStr] | None = None,
        scope: str = "personal",
    ) -> Connection:
        """Check the document, sign on with it, then store the connection.

        ``scope: instance`` is for admins (403 ``admin_required``), a SQLite
        document too (403 ``sqlite_admin_only``), and a document of a
        cloud-identity type (403 ``source_admin_only``). Every reference needs its
        value in ``secrets``.
        """
        validate_name(name)
        if scope not in SCOPES:
            raise InvalidConnection(f"scope must be one of {', '.join(SCOPES)}")
        if scope == "instance" and not owner.is_admin:
            raise _admin_required("adds an instance connection")
        doc, warnings = self._normalized(document)
        type_ = str(doc["type"])
        _refuse_admin_only(owner, type_, doc, name)
        values = self._values(type_, _references(doc), secrets or {}, {})
        self._check_document(owner, scope, doc, values)
        if type_ == IBMI:
            added = self._add_ibmi(owner, name, scope, doc, values)
        else:
            added = self._add_toolbox(owner, name, scope, doc, values)
        return dataclasses.replace(added, warnings=warnings)

    def _add_ibmi(
        self,
        owner: Principal,
        name: str,
        scope: str,
        doc: Mapping[str, Any],
        values: Mapping[str, SecretStr],
    ) -> Connection:
        host, port, user = doc["host"], doc["port"], doc["user"]
        pin = str(doc["fingerprint"])
        options: dict[str, str] = dict(doc["options"])
        [password] = values.values()
        vault = self._secrets()  # unavailable: refuse before signing on
        server = DaemonServer(
            host=host, port=port, user=user, password=password, fingerprint=pin
        )
        info = self._sign_on(owner, server, options)
        connection_id = uuid4()
        try:
            with self._db().begin() as tx:
                secret = vault.put(
                    owner_id=owner.id,
                    kind=PASSWORD_KIND,
                    # The id, not the name: renaming must not change the
                    # ciphertext's associated data.
                    name=str(connection_id),
                    value=password,
                    bound=_bound(host, port, user, pin),
                    actor=owner.name,
                    via=owner.via,
                    conn=tx,
                )
                tx.execute(
                    insert(connections).values(
                        id=connection_id,
                        type=IBMI,
                        scope=scope,
                        owner_id=owner.id,
                        name=name,
                        access=ibmi_access(options),
                        host=host,
                        port=port,
                        user_profile=user,
                        options=options,
                        tls_fingerprint=pin,
                        password_secret_id=secret.id,
                        **_profile(info),
                    )
                )
        except IntegrityError as exc:
            raise _name_taken(exc, name, scope) from None
        return self.by_id(connection_id)

    def _add_toolbox(
        self,
        owner: Principal,
        name: str,
        scope: str,
        doc: Mapping[str, Any],
        values: Mapping[str, SecretStr],
    ) -> Connection:
        type_ = str(doc["type"])
        access = str(doc["access"])
        config = {k: v for k, v in doc.items() if k not in ("type", "access")}
        vault = self._secrets()  # unavailable: refuse before signing on
        self._toolbox_sign_on(owner, name, type_, config, access, values)
        connection_id = uuid4()
        bound = _secret_bound(connection_id, type_, config)
        try:
            with self._db().begin() as tx:
                ids = {
                    n: vault.put(
                        owner_id=owner.id,
                        kind=SECRET_KIND,
                        name=f"{connection_id}/{n}",
                        value=value,
                        bound=bound,
                        actor=owner.name,
                        via=owner.via,
                        conn=tx,
                    ).id
                    for n, value in values.items()
                }
                tx.execute(
                    insert(connections).values(
                        id=connection_id,
                        type=type_,
                        scope=scope,
                        owner_id=owner.id,
                        name=name,
                        access=access,
                        config=config,
                        secret_ids={n: str(i) for n, i in ids.items()},
                        last_checked_at=func.now(),
                    )
                )
        except IntegrityError as exc:
            raise _name_taken(exc, name, scope) from None
        return self.by_id(connection_id)

    def list(
        self,
        principal: Principal,
        *,
        all_owners: bool = False,
        type: str | None = None,
        scope: str | None = None,
    ) -> builtins.list[Connection]:
        """The caller's personal connections and every instance one; with
        ``all_owners`` (callers check the admin role), everyone's,
        agent-owned ones included. ``type`` and ``scope`` narrow it."""
        query = _ROWS.order_by(
            connections.c.scope, principals.c.name, connections.c.name
        )
        if not all_owners:
            query = query.where(
                connections.c.agent_id.is_(None),
                (connections.c.scope == "instance")
                | (connections.c.owner_id == principal.id),
            )
        if type is not None:
            query = query.where(connections.c.type == type)
        if scope is not None:
            query = query.where(connections.c.scope == scope)
        with self._db().connect() as db:
            return [_to_connection(row) for row in db.execute(query)]

    def get(
        self, principal: Principal, ref: str, scope: str | None = None
    ) -> Connection:
        """``ref`` is an id, a name (the caller's personal connection, else
        the instance one; ``scope`` picks), or ``<owner>/<name>`` (admins)."""
        return _to_connection(self._find(principal, ref, scope))

    def by_id(self, connection_id: UUID) -> Connection:
        """The connection with this id, whoever owns it: for wiring that holds
        the id (an agent's sources), never for a caller's reference."""
        return _to_connection(self._by_id(connection_id))

    def by_ids(self, connection_ids: Iterable[UUID]) -> dict[UUID, Connection]:
        """:meth:`by_id` for many, in one query; ids with no row are left out."""
        wanted = set(connection_ids)
        if not wanted:
            return {}
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(connections.c.id.in_(wanted)))
            return {row.id: _to_connection(row) for row in rows}

    def used_by(self, connection_id: UUID) -> builtins.list[str]:
        """The agents whose sources hold the connection."""
        with self._db().connect() as db:
            sourced = db.execute(
                select(agent_sources.c.agent_id)
                .where(agent_sources.c.connection_id == connection_id)
                .distinct()
            ).scalars()
            return sorted(set(sourced))

    def check(
        self, principal: Principal, ref: str, scope: str | None = None
    ) -> Connection:
        """Sign on again with the stored values (whoever may explore the
        connection); an IBM i sign-on refreshes what the IBM i reports."""
        row = self._find(principal, ref, scope)
        self._may_use(principal, row, ref, "check")
        return self._check(principal, row)

    def resolve(self, principal: Principal, name: str) -> Connection:
        """The stored connection a manifest source's ``connection: <name>``
        names for ``principal``, who applies it: their personal connection of
        that name, else the instance one. Never another person's personal
        connection and never an agent-owned one (admins included), and only a
        plain name: no id, no ``<owner>/<name>``. 400
        ``source_connection_not_found`` otherwise; 403 ``sqlite_admin_only``
        for a SQLite connection named by a member, 403 ``source_admin_only``
        for one of a cloud-identity type."""
        rows: Sequence[Row[Any]] = []
        if _NAME.fullmatch(name) and not _is_uuid(name):
            with self._db().connect() as db:
                rows = db.execute(_ROWS.where(_matching(principal, name, None))).all()
        if not rows:
            raise ApiError(
                400,
                "source_connection_not_found",
                f"No connection named {name!r} that you may name: neither a "
                "personal connection of yours nor an instance connection.",
                connection=name,
            )
        row = next((r for r in rows if r.scope == "personal"), rows[0])
        _refuse_admin_only(principal, row.type, row.config, row.name)
        return _to_connection(row)

    def source_values(
        self,
        connection_id: UUID,
        *,
        purpose: str,
        actor: Principal | None,
        via: str | None = None,
        agent_id: str | None = None,
        run_id: str | None = None,
    ) -> tuple[Connection, dict[str, SecretStr]]:
        """A stored Toolbox connection that an agent's source names, and its
        values by name (revealed with its document digest; :meth:`_reveal_values`
        for the audit fields)."""
        row = self._by_id(connection_id)
        return _to_connection(row), self._reveal_values(
            row,
            purpose=purpose,
            actor=actor,
            via=via,
            agent_id=agent_id,
            run_id=run_id,
        )

    def check_source(self, actor: Principal, connection_id: UUID) -> Connection:
        """:meth:`check` of the connection an agent's source names, by id: the
        caller may change the agent (its owner or an admin), which is the
        check ``sources:check`` already made."""
        return self._check(actor, self._by_id(connection_id))

    def check_agent_owned(
        self, actor: Principal, agent_id: str, source: str
    ) -> Connection:
        """:meth:`check` of the agent's ``source`` connection (the caller may
        change the agent: its owner or an admin)."""
        row = self._row(
            (connections.c.agent_id == agent_id)
            & (connections.c.agent_source == source)
        )
        if row is None:
            raise ConnectionNotFound(f"Agent {agent_id} has no connection for {source}")
        return self._check(actor, row)

    def _check(self, actor: Principal, row: Row[Any]) -> Connection:
        if row.type != IBMI:
            values = self._reveal_values(row, purpose="connection.check", actor=actor)
            self._toolbox_sign_on(
                actor, row.name, row.type, row.config, row.access, values
            )
            with self._db().begin() as tx:
                tx.execute(
                    update(connections)
                    .where(connections.c.id == row.id)
                    .values(
                        updated_at=connections.c.updated_at, last_checked_at=func.now()
                    )
                )
            return self.by_id(row.id)
        password = self._reveal(row, purpose="connection.check", actor=actor)
        info = self._sign_on(
            actor, _server(row, password, row.tls_fingerprint), dict(row.options)
        )
        with self._db().begin() as tx:
            tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                # A check changes nothing the owner set: keep updated_at.
                .values(updated_at=connections.c.updated_at, **_profile(info))
            )
        # A cached target carries the system name the check may have refreshed.
        self._targets.pop(row.id, None)
        return self.by_id(row.id)

    def update(
        self,
        principal: Principal,
        ref: str,
        *,
        document: Mapping[str, Any] | None = None,
        secrets: Mapping[str, SecretStr] | None = None,
        scope: str | None = None,
    ) -> Updated:
        """Replace the whole document, or only rotate the values in
        ``secrets``.

        A personal connection is changed by its owner (admins included), an
        instance one by an admin, an agent-owned one only by apply. The type
        never changes. A document that changes must come with every value it
        references, so a stored value never follows a document that moved.
        The new settings sign on before they are stored, and every change
        raises ``credential_version`` (an IBM i connection's old pools close).
        """
        row = self._find(principal, ref, scope)
        self._may_change(principal, row, ref)
        sent = dict(secrets or {})
        if document is None and not sent:
            return Updated(_to_connection(row))
        doc, warnings = (
            (_to_connection(row).document(), [])
            if document is None
            else self._normalized(document)
        )
        if doc["type"] != row.type:
            raise InvalidConnection(
                f"document.type: connection '{row.name}' is {row.type}; a "
                "connection's type cannot change. Add a new connection."
            )
        if row.type == IBMI:
            connection = self._update_ibmi(principal, row, doc, sent)
        else:
            connection = self._update_toolbox(principal, row, doc, sent)
        connection = dataclasses.replace(connection, warnings=warnings)
        if connection.credential_version == row.credential_version:
            return Updated(connection)
        return self._replaced(connection)

    def _replaced(self, connection: Connection) -> Updated:
        """After a change: drain the Toolbox processes that hold the
        connection (an IBM i connection's pools closed with its old version),
        and name the agents kept at a narrower access."""
        with self._db().connect() as db:
            sourced = db.execute(
                select(agent_sources.c.agent_id, agent_sources.c.access).where(
                    agent_sources.c.connection_id == connection.id
                )
            ).all()
        processes = 0
        if connection.type != IBMI:
            processes = drain_connection(connection.id)
        narrow = sorted(
            {
                r.agent_id
                for r in sourced
                if r.access == "read_only" and connection.access == "read_write"
            }
        )
        return Updated(
            connection,
            agents=self.used_by(connection.id),
            processes=processes,
            agents_kept_narrow=narrow,
        )

    def _update_ibmi(
        self,
        principal: Principal,
        row: Row[Any],
        doc: Mapping[str, Any],
        sent: Mapping[str, SecretStr],
    ) -> Connection:
        host, port, user = doc["host"], doc["port"], doc["user"]
        pin = str(doc["fingerprint"])
        options: dict[str, str] = dict(doc["options"])
        moved = (host, port, user, pin, options) != (
            row.host,
            row.port,
            row.user_profile,
            row.tls_fingerprint,
            dict(row.options),
        )
        refs = _references(doc)
        # The stored value stands in for a document that did not move.
        stored = {} if moved else {n: SecretStr("stored") for n in refs}
        self._values(IBMI, refs, sent, stored)
        self._check_document(principal, row.scope, doc, sent)
        new = sent.get(refs[0])
        if not moved and new is None:
            return _to_connection(row)
        # Also when a new password is given: a row edited outside ixora fails
        # here, before the new password is sent to where the row now points.
        current = self._reveal(row, purpose="connection.update", actor=principal)
        password = new or current
        info = self._sign_on(
            principal,
            DaemonServer(
                host=host, port=port, user=user, password=password, fingerprint=pin
            ),
            options,
        )
        with self._db().begin() as tx:
            self._secrets().put(
                owner_id=row.owner_id,
                kind=PASSWORD_KIND,
                name=str(row.id),
                value=password,
                bound=_bound(host, port, user, pin),
                secret_id=row.password_secret_id,
                actor=principal.name,
                via=principal.via,
                conn=tx,
            )
            version = tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                .values(
                    host=host,
                    port=port,
                    user_profile=user,
                    options=options,
                    access=ibmi_access(options),
                    tls_fingerprint=pin,
                    credential_version=connections.c.credential_version + 1,
                    **_profile(info),
                )
                .returning(connections.c.credential_version)
            ).scalar_one()
        self.retire(row.id, version - 1)
        return self.by_id(row.id)

    def _update_toolbox(
        self,
        principal: Principal,
        row: Row[Any],
        doc: Mapping[str, Any],
        sent: Mapping[str, SecretStr],
    ) -> Connection:
        access = str(doc["access"])
        config = {k: v for k, v in doc.items() if k not in ("type", "access")}
        moved = (config, access) != (dict(row.config), row.access)
        refs = _references(config)
        stored = (
            {}
            if moved
            else {
                n: v
                for n, v in self._reveal_values(
                    row, purpose="connection.update", actor=principal
                ).items()
                if n not in sent
            }
        )
        values = self._values(row.type, refs, sent, stored)
        self._check_document(principal, row.scope, doc, values)
        self._toolbox_sign_on(principal, row.name, row.type, config, access, values)
        old = {n: UUID(str(i)) for n, i in (row.secret_ids or {}).items()}
        bound = _secret_bound(row.id, row.type, config)
        vault = self._secrets()
        with self._db().begin() as tx:
            ids: dict[str, UUID] = {}
            for name in refs:
                if moved or name in sent:
                    ids[name] = vault.put(
                        owner_id=row.owner_id,
                        kind=SECRET_KIND,
                        name=f"{row.id}/{name}",
                        value=values[name],
                        bound=bound,
                        secret_id=old.get(name),
                        actor=principal.name,
                        via=principal.via,
                        conn=tx,
                    ).id
                else:
                    ids[name] = old[name]
            for name, secret_id in old.items():
                if name not in ids:
                    _delete_secret(vault, secret_id, principal, tx)
            tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                .values(
                    config=config,
                    access=access,
                    secret_ids={n: str(i) for n, i in ids.items()},
                    credential_version=connections.c.credential_version + 1,
                    last_checked_at=func.now(),
                )
            )
        return self.by_id(row.id)

    def remove(self, principal: Principal, ref: str, scope: str | None = None) -> None:
        """Delete the connection and its stored values; refused while an
        agent's source holds it."""
        row = self._find(principal, ref, scope)
        self._may_change(principal, row, ref)
        agents = self.used_by(row.id)
        if agents:
            raise ConnectionInUse(agents)
        vault = self._secrets()
        try:
            with self._db().begin() as tx:
                # The row references the password: it goes first.
                tx.execute(delete(connections).where(connections.c.id == row.id))
                for secret_id in _secrets_of(row):
                    _delete_secret(vault, secret_id, principal, tx)
        except IntegrityError as exc:
            # An apply landed after the check above.
            if violates_constraint(exc, "agent_sources_connection_id_fkey"):
                raise ConnectionInUse(self.used_by(row.id)) from None
            raise
        if row.type == IBMI:
            self.retire(row.id, row.credential_version)
        else:
            drain_connection(row.id)

    # -- agent-owned connections (ixora/v3 inline sources) -------------------

    def agent_owned(self, agent_id: str) -> dict[str, Connection]:
        """The agent's agent-owned connections, by source."""
        return self.agent_owned_of([agent_id]).get(agent_id, {})

    def agent_owned_of(
        self, agent_ids: Iterable[str]
    ) -> dict[str, dict[str, Connection]]:
        """Each agent's agent-owned connections by source, in one query."""
        wanted = builtins.list(agent_ids)
        if not wanted:
            return {}
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(connections.c.agent_id.in_(wanted))).all()
        found: dict[str, dict[str, Connection]] = {}
        for row in rows:
            found.setdefault(row.agent_id, {})[row.agent_source] = _to_connection(row)
        return found

    def sign_on_agent_owned(
        self,
        actor: Principal,
        agent_id: str,
        source: str,
        *,
        host: str,
        port: int,
        user: str,
        password: SecretStr,
        fingerprint: str,
        options: Mapping[str, str] | None = None,
    ) -> tuple[Connection, Literal["created", "updated", "unchanged"]]:
        """Create or change the IBM i connection of the agent's ibmi
        ``source`` (apply's first step, before the version is written).

        Signs on through the pin before anything is stored, and only when
        something changed: the host, port, user, pin, options, or the password
        (compared with the stored one). A new connection is ``actor``'s; a new
        host, port or user changes it in place (the password is sealed to the
        new ones, and the old pools close), so the agent's rows stay.
        :meth:`put_agent_owned` then stores the document and moves it to the
        applier.
        """
        host, port = normalize_host(host), normalize_port(port)
        user = normalize_user(user)
        pin = normalize_fingerprint(fingerprint)
        jdbc_options = merged_options({}, options)
        vault = self._secrets()  # unavailable: refuse before signing on
        row = self._row(
            (connections.c.agent_id == agent_id)
            & (connections.c.agent_source == source)
        )
        server = DaemonServer(
            host=host, port=port, user=user, password=password, fingerprint=pin
        )
        if row is not None and (
            row.host,
            row.port,
            row.user_profile,
            row.tls_fingerprint,
            row.options,
        ) == (host, port, user, pin, jdbc_options):
            try:
                current = self._reveal(row, purpose="agent.apply", actor=actor)
            except VaultError:
                current = None  # stored again below
            if (
                current is not None
                and current.get_secret_value() == password.get_secret_value()
            ):
                return _to_connection(row), "unchanged"
        info = self._sign_on(actor, server, jdbc_options)
        if row is None:
            connection_id = uuid4()
            with self._db().begin() as tx:
                secret = vault.put(
                    owner_id=actor.id,
                    kind=PASSWORD_KIND,
                    name=str(connection_id),
                    value=password,
                    bound=_bound(host, port, user, pin),
                    actor=actor.name,
                    via=actor.via,
                    conn=tx,
                )
                tx.execute(
                    insert(connections).values(
                        id=connection_id,
                        type=IBMI,
                        scope="personal",
                        owner_id=actor.id,
                        name=managed_name(agent_id, source),
                        access=ibmi_access(jdbc_options),
                        host=host,
                        port=port,
                        user_profile=user,
                        options=jdbc_options,
                        tls_fingerprint=pin,
                        password_secret_id=secret.id,
                        agent_id=agent_id,
                        agent_source=source,
                        **_profile(info),
                    )
                )
            return self.by_id(connection_id), "created"
        with self._db().begin() as tx:
            vault.put(
                owner_id=row.owner_id,
                kind=PASSWORD_KIND,
                name=str(row.id),
                value=password,
                bound=_bound(host, port, user, pin),
                secret_id=row.password_secret_id,
                actor=actor.name,
                via=actor.via,
                conn=tx,
            )
            version = tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                .values(
                    host=host,
                    port=port,
                    user_profile=user,
                    options=jdbc_options,
                    access=ibmi_access(jdbc_options),
                    tls_fingerprint=pin,
                    credential_version=connections.c.credential_version + 1,
                    **_profile(info),
                )
                .returning(connections.c.credential_version)
            ).scalar_one()
        self.retire(row.id, version - 1)
        return self.by_id(row.id), "updated"

    def put_agent_owned(
        self,
        actor: Principal,
        agent_id: str,
        source: str,
        *,
        type_: str,
        config: Mapping[str, Any],
        secret_ids: Mapping[str, UUID],
        access: str,
        connection_id: UUID | None = None,
    ) -> Connection:
        """Store an inline source's document and secret ids on its agent-owned
        connection (created here for a Toolbox source, with ``connection_id``
        when given; an ibmi source's comes from :meth:`sign_on_agent_owned`),
        and make ``actor``, who applied the
        agent, its owner: an ibmi password moves to them (the same secret id).
        The source's own values move in :meth:`sources.service.SourcesService.
        store`. A change to the document, its secrets or its access raises
        ``credential_version``."""
        ids = {n: str(i) for n, i in secret_ids.items()}
        doc = dict(config)
        with self._db().begin() as tx:
            row = tx.execute(
                _ROWS.where(
                    connections.c.agent_id == agent_id,
                    connections.c.agent_source == source,
                ).with_for_update(of=connections)
            ).one_or_none()
            if row is None:
                if type_ == IBMI:
                    raise ConnectionNotFound(
                        f"Agent {agent_id} has no connection for {source}"
                    )
                connection_id = connection_id or uuid4()
                tx.execute(
                    insert(connections).values(
                        id=connection_id,
                        type=type_,
                        scope="personal",
                        owner_id=actor.id,
                        name=managed_name(agent_id, source),
                        agent_id=agent_id,
                        agent_source=source,
                        access=access,
                        config=doc,
                        secret_ids=ids,
                    )
                )
                return self._by_id_in(tx, connection_id)
            if row.owner_id != actor.id and row.password_secret_id is not None:
                password = self._reveal(row, purpose="agent.apply", actor=actor)
                self._secrets().put(
                    owner_id=actor.id,
                    kind=PASSWORD_KIND,
                    name=str(row.id),
                    value=password,
                    bound=_row_bound(row),
                    secret_id=row.password_secret_id,
                    actor=actor.name,
                    via=actor.via,
                    conn=tx,
                )
            values: dict[str, Any] = {
                "owner_id": actor.id,
                "config": doc,
                "secret_ids": ids,
            }
            if row.type != IBMI:  # an ibmi row's access mirrors its options
                values["access"] = access
            changed = (dict(row.config), dict(row.secret_ids or {})) != (doc, ids) or (
                row.type != IBMI and row.access != access
            )
            values["updated_at"] = func.now() if changed else connections.c.updated_at
            if changed and row.type != IBMI:
                values["credential_version"] = connections.c.credential_version + 1
            tx.execute(
                update(connections).where(connections.c.id == row.id).values(**values)
            )
            return self._by_id_in(tx, row.id)

    def remove_agent_owned(
        self,
        agent_id: str,
        source: str | None = None,
        *,
        actor: Principal | None = None,
    ) -> builtins.list[str]:
        """Delete the agent's agent-owned connections (one ``source``'s, or
        all) with the ``agent_sources`` rows that hold them (first: the
        foreign key restricts), their password, and each
        source value no other agent-owned connection of the agent lists (two
        inline sources share a name's value). Returns their names."""
        where = connections.c.agent_id == agent_id
        if source is not None:
            where = where & (connections.c.agent_source == source)
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(where)).all()
        vault = self._secrets()
        for row in rows:
            with self._db().begin() as tx:
                tx.execute(
                    delete(agent_sources).where(agent_sources.c.connection_id == row.id)
                )
                tx.execute(delete(connections).where(connections.c.id == row.id))
                kept = {
                    str(i)
                    for ids in tx.execute(
                        select(connections.c.secret_ids).where(
                            connections.c.agent_id == agent_id
                        )
                    ).scalars()
                    for i in (ids or {}).values()
                }
                for secret_id in _secrets_of(row):
                    if str(secret_id) not in kept:
                        _delete_secret(vault, secret_id, actor, tx)
            if row.type == IBMI:
                self.retire(row.id, row.credential_version)
        return [row.name for row in rows]

    def target(
        self,
        connection_id: UUID,
        *,
        agent_id: str | None = None,
        run_id: str | None = None,
        actor: Principal | None = None,
    ) -> ConnectionTarget:
        """How to run a call on an IBM i connection: pinned server, password,
        options.

        Cached per credential version; building one reveals the password, which
        the vault audits with ``agent_id``, ``run_id`` and ``actor`` (else the
        request's principal). Raises :class:`OwnerDisabled` when a personal or
        agent-owned connection's owner is disabled; an instance connection
        outlives the admin who added it.
        """
        row = self._by_id(connection_id)
        if row.type != IBMI:
            raise InvalidConnection(
                f"Connection '{row.name}' is a {row.type} connection, not an IBM i one"
            )
        if row.scope != "instance" and row.owner_disabled_at is not None:
            raise OwnerDisabled(row.owner, row.name)
        pool_key = _pool_key(row.id, row.credential_version)
        cached = self._targets.get(row.id)
        if cached is not None and cached.pool_key == pool_key:
            return cached
        password = self._reveal(
            row,
            purpose="tool.call",
            actor=actor if actor is not None else current_principal.get(),
            agent_id=agent_id,
            run_id=run_id,
        )
        target = _target(row, password, dict(row.options), pool_key)
        self._targets[row.id] = target
        return target

    def explore_connection(self, principal: Principal, ref: str) -> Connection:
        """A connection the caller may explore: their own personal or
        agent-owned one (admins included), or any instance one (SQLite:
        admins only)."""
        row = self._find(principal, ref)
        self._may_use(principal, row, ref, "explore")
        return _to_connection(row)

    def explore_target(self, principal: Principal, ref: str) -> ConnectionTarget:
        """How to explore an IBM i connection (:meth:`explore_connection`).

        The target keeps the connection's JDBC options except ``access``,
        which is at most ``read call``, and has its own pool key. Every call
        reveals the password (vault audit purpose ``explore``); nothing is
        cached. A Toolbox connection is explored by
        :mod:`connections.explore_toolbox`.
        """
        row = self._find(principal, ref)
        self._may_use(principal, row, ref, "explore")
        if row.type != IBMI:
            raise ApiError(
                400,
                "explore_op_unsupported",
                f"{row.name} is a {row.type} connection, not an ibmi one",
            )
        password = self._reveal(row, purpose="explore", actor=principal)
        options = dict(row.options)
        if options["access"] == "all":
            options["access"] = "read call"
        return _target(
            row, password, options, _explore_pool_key(row.id, row.credential_version)
        )

    async def query(
        self, target: ConnectionTarget, sql: str, params: Sequence[Any] = ()
    ) -> builtins.list[dict[str, Any]]:
        """Run one statement on the connection's pool; rows as dicts."""
        pool = get_pool(
            target.server,
            jdbc_options=target.jdbc_options,
            key=target.pool_key,
            lookup_as=target.owner,
        )
        result = await pool.execute(
            sql, list(params) or None, max_result_bytes=CHECK_RESULT_BYTES
        )
        return [dict(row) for row in result.data]


@cache
def get_connections_service() -> ConnectionsService:
    """The process service (it caches connection targets, and lifts its
    sign-on holds when a pool signs on)."""
    service = ConnectionsService()
    mapepire_pool.on_sign_on = service.signed_on
    return service


def drain_connection(connection_id: UUID | str) -> int:
    """Drain every Toolbox process that holds the connection (an update or
    a removal): runs that hold one keep it, new runs start on a new key.
    Returns how many."""
    from toolbox.service import get_supervisor

    wanted = str(connection_id)
    return int(get_supervisor().drain(lambda key: wanted in key.connection_ids()))


def stop_connections(connection_ids: Iterable[UUID | str]) -> int:
    """Stop at once every Toolbox process that holds one of the connections
    (their owner is disabled or removed). Returns how many."""
    from toolbox.service import get_supervisor

    wanted = {str(c) for c in connection_ids}
    if not wanted:
        return 0
    return int(get_supervisor().stop(lambda key: bool(wanted & key.connection_ids())))
