"""Stored IBM i sign-ons: one system, one user profile, its password (in the
vault), JDBC options, and a pinned TLS certificate, owned by a principal.

Trust on first use: :meth:`ConnectionsService.probe_certificate` shows the
certificate the Mapepire daemon presents; the caller confirms it and passes its
fingerprint to :meth:`~ConnectionsService.add`, which signs on through that pin
before anything is stored. Every job opened on a connection afterwards checks
the same pin before sending the password.

The password is sealed in the vault (kind ``connection.password``, named by the
connection id) bound to the host, port, user, and pinned certificate, and
revealed with the connection row's own copy of them: an edit to the row that
redirects the password to another system, or swaps the pin for an attacker's
certificate, makes it fail to decrypt.

Each owner has at most one *default* connection. It runs the owner's own
agents, and the code-defined ones, on profile slots no binding fills
(:mod:`runtime.resolve`); it is never shared. The first connection an owner
adds while they have none becomes it.

A *managed* connection belongs to an ixora/v3 agent's manifest: one per
``type: ibmi`` source, named ``<agent>.<source>``, owned by whoever applied it
first, and never a default. Manifest apply creates, changes and removes it
(:meth:`ConnectionsService.put_managed`, :meth:`~ConnectionsService.
remove_managed`); update, remove and set-default refuse it
(:class:`ConnectionManaged`).

Synchronous methods that sign on or close pools run the Mapepire coroutines on
the application's event loop (where the pools live) when called from a request
worker thread, and on a fresh loop otherwise. Do not call them from a coroutine.
"""

from __future__ import annotations

import asyncio
import base64
import builtins
import hashlib
import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Literal, TypeVar, cast, get_args
from uuid import UUID, uuid4

import anyio
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from pydantic import SecretStr
from sqlalchemy import ColumnElement, Row, delete, func, insert, select, update
from sqlalchemy.engine import Connection as DbConnection
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from auth.context import current_principal
from auth.principals import Principal
from auth.rate_limit import RateLimiter
from connections.signon import SignOn, sign_on
from db.engine import get_engine, violates_constraint
from db.tables import agent_bindings, connections, principals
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

Access = Literal["read only", "read call", "all"]
ACCESS_LEVELS: tuple[str, ...] = get_args(Access)
DEFAULT_ACCESS: Access = "read call"
DEFAULT_PORT = 8076
PASSWORD_KIND = "connection.password"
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
    """Agents are bound to the connection (HTTP 409 ``{"agents": [...]}``)."""

    def __init__(self, agent_ids: Sequence[str]) -> None:
        self.agent_ids = list(agent_ids)
        super().__init__(
            f"Connection is bound to agent(s): {', '.join(self.agent_ids)}"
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
    """Only the owner may change a connection, use it as their default, or
    explore with it (HTTP 403)."""


class OwnerDisabled(ConnectionsError):
    """The connection's owner is disabled: nothing runs on it until the
    owner is enabled again (a binding refuses at tool-call time)."""

    def __init__(self, owner: str, name: str) -> None:
        self.owner = owner
        self.name = name
        super().__init__(f"Connection {owner}/{name} is unusable: {owner} is disabled")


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
    """A connection as callers may see it: no secrets."""

    id: UUID
    owner: str
    name: str
    host: str
    port: int
    user: str
    system_name: str | None
    release: str | None
    special_authorities: list[str]
    group_profile: str | None
    options: dict[str, str]
    tls_fingerprint: str
    credential_version: int
    created_at: datetime
    updated_at: datetime
    last_checked_at: datetime | None
    last_used_at: datetime | None
    # Whether this is its owner's default connection.
    is_default: bool
    # The ixora/v3 agent, and its source, whose manifest declares this
    # connection; None for a connection someone added.
    managed_by: str | None = None
    managed_source: str | None = None

    @property
    def access(self) -> str:
        return self.options["access"]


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
        is_default=row.is_default,
        managed_by=row.managed_agent_id,
        managed_source=row.managed_source,
    )


def managed_name(agent_id: str, source: str) -> str:
    """``<agent>.<source>``; ``agent-<hash>.<source>`` when the agent id makes
    no valid connection name (a character it refuses, or past 64)."""
    name = f"{agent_id}.{source}"
    if _NAME.fullmatch(name) and not _is_uuid(name):
        return name
    digest = hashlib.sha256(agent_id.encode()).hexdigest()[:12]
    return f"agent-{digest}.{source}"


def _refuse_managed(row: Row[Any]) -> None:
    if row.managed_agent_id is not None:
        raise ConnectionManaged(row.name, row.managed_agent_id)


_ROWS = select(
    connections,
    principals.c.name.label("owner"),
    principals.c.disabled_at.label("owner_disabled_at"),
).join(principals, connections.c.owner_id == principals.c.id)


def _lock_owner(tx: DbConnection, owner_id: UUID) -> None:
    """Serialize changes to one owner's default connection until ``tx`` ends."""
    tx.execute(
        select(principals.c.id).where(principals.c.id == owner_id).with_for_update()
    )


def _matching(owner: Principal, ref: str) -> ColumnElement[bool]:
    """The rows ``ref`` names for ``owner``: a name or id of the caller's own,
    or ``<owner>/<name>``. Admins reach every owner's rows."""
    clause: ColumnElement[bool]
    if "/" in ref:
        owner_name, name = ref.split("/", 1)
        clause = (principals.c.name == owner_name) & (connections.c.name == name)
    elif _is_uuid(ref):
        clause = connections.c.id == UUID(ref)
    else:
        return (connections.c.owner_id == owner.id) & (connections.c.name == ref)
    return clause if owner.is_admin else clause & (connections.c.owner_id == owner.id)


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

    def _find(self, owner: Principal, ref: str) -> Row[Any]:
        row = self._row(_matching(owner, ref))
        if row is None:
            raise ConnectionNotFound(f"Connection '{ref}' not found")
        return row

    def _by_id(self, connection_id: UUID) -> Row[Any]:
        row = self._row(connections.c.id == connection_id)
        if row is None:
            raise ConnectionNotFound(f"Connection '{connection_id}' not found")
        return row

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
                    f"The IBM i rejected {SIGN_ON_REJECTIONS} of your sign-ons in "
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
        _run(close_pool, _explore_pool_key(connection_id, version))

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
        host: str,
        user: str,
        password: SecretStr,
        fingerprint: str,
        port: int = DEFAULT_PORT,
        name: str | None = None,
        options: Mapping[str, str] | None = None,
    ) -> Connection:
        """Sign on through the pinned certificate, then store the connection.

        The default name is ``<user>@<system>``, as the IBM i reports its name.
        While the owner has no default connection, this one becomes it.
        """
        host, port = normalize_host(host), normalize_port(port)
        user = normalize_user(user)
        pin = normalize_fingerprint(fingerprint)
        jdbc_options = merged_options({}, options)
        if name is not None:
            validate_name(name)
        vault = self._secrets()  # unavailable: refuse before signing on
        server = DaemonServer(
            host=host, port=port, user=user, password=password, fingerprint=pin
        )
        info = self._sign_on(owner, server, jdbc_options)
        name = name or validate_name(f"{user.lower()}@{info.system_name.lower()}")

        connection_id = uuid4()
        try:
            with self._db().begin() as tx:
                _lock_owner(tx, owner.id)
                first = self._default_row(tx, owner.id) is None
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
                        owner_id=owner.id,
                        name=name,
                        host=host,
                        port=port,
                        user_profile=user,
                        options=jdbc_options,
                        tls_fingerprint=pin,
                        password_secret_id=secret.id,
                        is_default=first,
                        **_profile(info),
                    )
                )
        except IntegrityError as exc:
            if violates_constraint(exc, "connections_owner_name_key"):
                raise ConnectionNameTaken(
                    f"You already have a connection named '{name}'"
                ) from None
            raise
        return self.by_id(connection_id)

    def list(
        self, owner: Principal, *, all_owners: bool = False
    ) -> builtins.list[Connection]:
        """The owner's connections; with ``all_owners``, everyone's (callers
        check the admin role)."""
        query = _ROWS.order_by(principals.c.name, connections.c.name)
        if not all_owners:
            query = query.where(connections.c.owner_id == owner.id)
        with self._db().connect() as db:
            return [_to_connection(row) for row in db.execute(query)]

    def get(self, owner: Principal, ref: str) -> Connection:
        """``ref`` is a name or id of the owner's; admins may pass ``<owner>/<name>``."""
        return _to_connection(self._find(owner, ref))

    def by_id(self, connection_id: UUID) -> Connection:
        """The connection with this id, whoever owns it: for wiring that holds
        the id (bindings), never for a caller's reference."""
        return _to_connection(self._by_id(connection_id))

    def by_ids(self, connection_ids: Iterable[UUID]) -> dict[UUID, Connection]:
        """:meth:`by_id` for many, in one query; ids with no row are left out."""
        wanted = set(connection_ids)
        if not wanted:
            return {}
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(connections.c.id.in_(wanted)))
            return {row.id: _to_connection(row) for row in rows}

    @staticmethod
    def _default_row(db: DbConnection, owner_id: UUID) -> Row[Any] | None:
        return db.execute(
            _ROWS.where(connections.c.owner_id == owner_id, connections.c.is_default)
        ).one_or_none()

    def default(self, owner: Principal) -> Connection | None:
        """The owner's default connection, if they have one."""
        with self._db().connect() as db:
            row = self._default_row(db, owner.id)
        return None if row is None else _to_connection(row)

    def set_default(self, owner: Principal, ref: str) -> Connection:
        """Make one of the owner's own connections their default.

        ``ref`` resolves as for :meth:`get`; an admin who names another
        owner's connection is refused: a default is never shared.
        """
        row = self._find(owner, ref)
        _refuse_managed(row)
        if row.owner_id != owner.id:
            raise ConnectionNotOwned(
                f"Connection '{ref}' belongs to {row.owner}; your default "
                "connection must be one of your own"
            )
        with self._db().begin() as tx:
            _lock_owner(tx, owner.id)
            # The owner's preference, not a change to the sign-on: keep updated_at.
            tx.execute(
                update(connections)
                .where(connections.c.owner_id == owner.id, connections.c.is_default)
                .values(is_default=False, updated_at=connections.c.updated_at)
            )
            chosen = tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                .values(is_default=True, updated_at=connections.c.updated_at)
            )
            if chosen.rowcount != 1:
                # Removed since it was found: keep the current default.
                raise ConnectionNotFound(f"Connection '{ref}' not found")
        return self.by_id(row.id)

    def clear_default(self, owner: Principal) -> None:
        """The owner has no default connection afterwards (idempotent)."""
        with self._db().begin() as tx:
            tx.execute(
                update(connections)
                .where(connections.c.owner_id == owner.id, connections.c.is_default)
                .values(is_default=False, updated_at=connections.c.updated_at)
            )

    def check(self, owner: Principal, ref: str) -> Connection:
        """Sign on again with the stored password; refresh what the IBM i reports."""
        return self._check(owner, self._find(owner, ref))

    def check_managed(self, actor: Principal, agent_id: str, source: str) -> Connection:
        """:meth:`check` of the connection the agent's ibmi ``source`` declares
        (the caller may change the agent: its owner or an admin)."""
        row = self._row(
            (connections.c.managed_agent_id == agent_id)
            & (connections.c.managed_source == source)
        )
        if row is None:
            raise ConnectionNotFound(f"Agent {agent_id} has no connection for {source}")
        return self._check(actor, row)

    def _check(self, actor: Principal, row: Row[Any]) -> Connection:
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
        owner: Principal,
        ref: str,
        *,
        password: SecretStr | None = None,
        options: Mapping[str, str] | None = None,
        unset_options: Sequence[str] = (),
        fingerprint: str | None = None,
    ) -> Connection:
        """Change the stored password, JDBC options, or pinned certificate.

        Only the owner may, admins included: a new pin decides where the
        stored password is sent, and the options loosen what the owner's
        bindings run with. The stored password must still decrypt, and the new
        settings sign on before they are stored. Every change alters how jobs
        are opened, so it bumps ``credential_version`` (the pool key) and
        closes the pool of the old version.
        """
        row = self._find(owner, ref)
        _refuse_managed(row)
        if row.owner_id != owner.id:
            raise ConnectionNotOwned(
                f"Connection '{ref}' belongs to {row.owner}; only its owner changes it"
            )
        jdbc_options = merged_options(row.options, options, unset_options)
        pin = (
            row.tls_fingerprint
            if fingerprint is None
            else normalize_fingerprint(fingerprint)
        )
        if (
            password is None
            and jdbc_options == row.options
            and pin == row.tls_fingerprint
        ):
            return _to_connection(row)
        # Also when a new password is given: a row edited outside ixora fails
        # here, before the new password is sent to where the row now points.
        current = self._reveal(row, purpose="connection.update", actor=owner)
        info = self._sign_on(
            owner, _server(row, password or current, pin), jdbc_options
        )

        with self._db().begin() as tx:
            # A new pin is sealed into the password's associated data too.
            if password is not None or pin != row.tls_fingerprint:
                self._secrets().put(
                    owner_id=row.owner_id,
                    kind=PASSWORD_KIND,
                    name=str(row.id),
                    value=password or current,
                    bound=_bound(row.host, row.port, row.user_profile, pin),
                    secret_id=row.password_secret_id,
                    actor=owner.name,
                    via=owner.via,
                    conn=tx,
                )
            version = tx.execute(
                update(connections)
                .where(connections.c.id == row.id)
                .values(
                    options=jdbc_options,
                    tls_fingerprint=pin,
                    credential_version=connections.c.credential_version + 1,
                    **_profile(info),
                )
                .returning(connections.c.credential_version)
            ).scalar_one()
        self.retire(row.id, version - 1)
        return self.by_id(row.id)

    def remove(self, owner: Principal, ref: str) -> None:
        """Delete the connection and its stored password; refused while an
        agent runs on it.

        Bindings that run nothing — of an agent that no longer exists, or one
        whose tools changed since it was bound — are deleted with it. Removing
        the owner's default leaves them without one.
        """
        from runtime.bindings import get_bindings_service

        row = self._find(owner, ref)
        _refuse_managed(row)
        bindings = get_bindings_service()
        agents = bindings.agents_bound_to(row.id)
        if agents:
            raise ConnectionInUse(agents)
        try:
            with self._db().begin() as tx:
                bindings.release_idle(row.id, tx)
                # The row references the secret: it goes first.
                tx.execute(delete(connections).where(connections.c.id == row.id))
                self._secrets().delete(
                    row.password_secret_id, actor=owner.name, via=owner.via, conn=tx
                )
        except IntegrityError as exc:
            # A bind landed after the check above.
            if violates_constraint(exc, "agent_bindings_connection_id_fkey"):
                raise ConnectionInUse(bindings.agents_bound_to(row.id)) from None
            raise
        self.retire(row.id, row.credential_version)

    # -- managed connections (ixora/v3 ibmi sources) -------------------------

    def managed(self, agent_id: str) -> dict[str, Connection]:
        """The agent's managed connections, by source."""
        return self.managed_of([agent_id]).get(agent_id, {})

    def managed_of(self, agent_ids: Iterable[str]) -> dict[str, dict[str, Connection]]:
        """Each agent's managed connections by source, in one query."""
        wanted = list(agent_ids)
        if not wanted:
            return {}
        with self._db().connect() as db:
            rows = db.execute(
                _ROWS.where(connections.c.managed_agent_id.in_(wanted))
            ).all()
        found: dict[str, dict[str, Connection]] = {}
        for row in rows:
            found.setdefault(row.managed_agent_id, {})[row.managed_source] = (
                _to_connection(row)
            )
        return found

    def put_managed(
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
        """Create or change the connection the agent's ibmi ``source`` declares.

        Signs on through the pin before anything is stored, and only when
        something changed: the host, port, user, pin, options, or the password
        (compared with the stored one). A new connection is ``actor``'s, never
        a default; an existing one keeps its owner, and a new host, port or
        user changes it in place (the password is sealed to the new ones, and
        the old pools close), so its bindings stay.
        """
        host, port = normalize_host(host), normalize_port(port)
        user = normalize_user(user)
        pin = normalize_fingerprint(fingerprint)
        jdbc_options = merged_options({}, options)
        vault = self._secrets()  # unavailable: refuse before signing on
        row = self._row(
            (connections.c.managed_agent_id == agent_id)
            & (connections.c.managed_source == source)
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
            name = managed_name(agent_id, source)
            try:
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
                            owner_id=actor.id,
                            name=name,
                            host=host,
                            port=port,
                            user_profile=user,
                            options=jdbc_options,
                            tls_fingerprint=pin,
                            password_secret_id=secret.id,
                            is_default=False,
                            managed_agent_id=agent_id,
                            managed_source=source,
                            **_profile(info),
                        )
                    )
            except IntegrityError as exc:
                if violates_constraint(exc, "connections_owner_name_key"):
                    raise ConnectionNameTaken(
                        f"You already have a connection named '{name}'; rename "
                        "it, so the agent's source can take the name"
                    ) from None
                raise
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
                    tls_fingerprint=pin,
                    credential_version=connections.c.credential_version + 1,
                    **_profile(info),
                )
                .returning(connections.c.credential_version)
            ).scalar_one()
        self.retire(row.id, version - 1)
        return self.by_id(row.id), "updated"

    def remove_managed(
        self,
        agent_id: str,
        source: str | None = None,
        *,
        actor: Principal | None = None,
    ) -> builtins.list[str]:
        """Delete the agent's managed connections (one ``source``'s, or all),
        their bindings and their stored passwords; returns their names."""
        where = connections.c.managed_agent_id == agent_id
        if source is not None:
            where = where & (connections.c.managed_source == source)
        with self._db().connect() as db:
            rows = db.execute(_ROWS.where(where)).all()
        for row in rows:
            with self._db().begin() as tx:
                tx.execute(
                    delete(agent_bindings).where(
                        agent_bindings.c.connection_id == row.id
                    )
                )
                tx.execute(delete(connections).where(connections.c.id == row.id))
                self._secrets().delete(
                    row.password_secret_id,
                    actor=None if actor is None else actor.name,
                    via=None if actor is None else actor.via,
                    conn=tx,
                )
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
        """How to run a call on the connection: pinned server, password, options.

        Cached per credential version; building one reveals the password, which
        the vault audits with ``agent_id``, ``run_id`` and ``actor`` (else the
        request's principal). Raises :class:`OwnerDisabled` when the
        connection's owner is disabled.
        """
        row = self._by_id(connection_id)
        if row.owner_disabled_at is not None:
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

    def explore_target(self, owner: Principal, ref: str) -> ConnectionTarget:
        """How to explore as one of the owner's own connections.

        ``ref`` resolves as for :meth:`get`; another owner's connection is refused,
        admins included. The target keeps the connection's JDBC options except
        ``access``, which is at most ``read call``, and has its own pool key. Every
        call reveals the password (vault audit purpose ``explore``); nothing is cached.
        """
        row = self._find(owner, ref)
        if row.owner_id != owner.id:
            raise ConnectionNotOwned(
                f"Connection '{ref}' belongs to {row.owner}; you explore only as "
                "your own connections"
            )
        password = self._reveal(row, purpose="explore", actor=owner)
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
