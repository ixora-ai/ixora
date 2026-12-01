"""One Mapepire job: a WebSocket, a reader task, and futures keyed by request id.

The protocol multiplexes on a correlation ``id``, so a single reader task
demultiplexes every inbound frame to the future that is waiting for it. The
server executes requests on a job sequentially, so concurrency comes from
:class:`~mapepire.pool.MapepirePool` (N jobs), not from interleaving on one
socket.

A server with a ``fingerprint`` is pinned: once the TLS handshake completes,
the SHA-256 of the daemon's certificate must equal the pin before the upgrade
request — which carries the credentials — is sent.

A member chooses a connection's host, so its name is looked up with a bound
(:func:`resolve`), never on the event loop's resolver, and each address it has
is tried in turn. The name stays the TLS server name: SNI, the CA and hostname
check, and the ``Host`` header.

Failure model (every public method raises one of these, never a raw
``websockets`` exception):

- :class:`MapepireConnectionError` — the transport failed (handshake, TCP,
  socket closed mid-request, a certificate that does not match the pin). The
  connection is unusable afterwards.
- :class:`MapepireProtocolError` (a :class:`MapepireConnectionError`) — the
  daemon broke the protocol (a reply that does not parse, a frame no request
  is waiting for, a result that does not progress), so the job was closed. A
  member may store a connection to a host they run, so no daemon reply is
  trusted to end a call.
- :class:`MapepireTimeoutError` — no response within the deadline. The server
  may still be running the statement, so the pool discards the connection.
- :class:`MapepireQueryError` — the server answered ``success: false``
  (SQL error, bad CL command), or, as :class:`MapepireResultTooLarge`, a
  reply was refused before it was parsed because the result would take too
  much memory. The connection stays usable.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
from contextvars import ContextVar
import functools
import hashlib
import hmac
import ipaddress
import itertools
import logging
import math
import secrets
import ssl
import threading
import time
import weakref
from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import Any, NoReturn, TypeVar

import websockets
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator
from pydantic_core import from_json
from websockets.asyncio.client import ClientConnection
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK
from websockets.protocol import State

import hostlookup

from .protocol import (
    ClRequest,
    ConnectRequest,
    ConnectResponse,
    ExitRequest,
    PingRequest,
    PingResponse,
    PrepareSqlExecuteRequest,
    QueryResult,
    Request,
    Response,
    SqlCloseRequest,
    SqlMoreRequest,
    SqlRequest,
    reply_text,
    sql_rc,
    sql_state,
)

logger = logging.getLogger(__name__)

_R = TypeVar("_R", bound=Response)
_T = TypeVar("_T")

# Keys the pool identity's digest (DaemonServer.key), which covers the
# password: per process, so a digest in a log or a dump cannot be checked
# against a guessed password.
_KEY_SALT = secrets.token_bytes(32)

# Largest frame the client takes. The largest legitimate pages are a
# 1,000-row page of ``SELECT * FROM QSYS2.SYSROUTINES`` (routine bodies, about
# 7.2 MiB) or of ``QSYS2.USER_INFO`` (2.5 MiB), both estimated from IBM i 7.4
# rows.
MAX_MESSAGE_BYTES = 16 * 1024 * 1024
# The memory one result may take once parsed, estimated before each reply is
# parsed (:func:`_parsed_bound`): a daemon a member runs may send anything,
# and a reply of tiny objects takes up to about 72 times its size. A call (a
# ``query_all``, or one request outside one) holds RESULT_ALLOWANCE_BYTES on
# its own and never more than MAX_RESULT_BYTES. Past the allowance it borrows
# from its person's share (RESULT_SHARE_BYTES, keyed by RESULT_OWNER), which
# is drawn from RESULT_BUDGET_BYTES, the process's backstop: one person's
# results alone never get another person's refused (four people at their full
# share fill it, and then a fifth is refused). A reply that does not fit is
# refused unparsed (:class:`MapepireResultTooLarge`). Legitimate results are
# estimated at about 41 MiB (that SYSROUTINES page), 39 MiB (``describe``'s
# 20,001 DDL lines), 27 MiB (that USER_INFO page), 10.5 MiB (1,000 rows of
# QSYS2.SYSTABLES), 2.7 MiB (100 rows of USER_INFO) and 0.2 MiB (100 rows of 5
# columns): a share holds three of the largest at once.
MAX_RESULT_BYTES = 64 * 1024 * 1024
RESULT_ALLOWANCE_BYTES = 1024 * 1024
RESULT_SHARE_BYTES = 128 * 1024 * 1024
RESULT_BUDGET_BYTES = 512 * 1024 * 1024
# The person a call's results are charged to: the human whose request runs it,
# or who owns the schedule, Company Task or Routine that started the run (a
# service account counts as its owner). The callers set it; ``None`` is one
# more share, which every run that no active person owns uses.
RESULT_OWNER: ContextVar[str | None] = ContextVar("mapepire_result_owner", default=None)
# How long closing a job waits for the daemon's close frame before it drops the
# socket (websockets' default is 10 s): a daemon that vanished answers nothing,
# and shutdown closes every job at once.
CLOSE_TIMEOUT = 2.0
# A job that read a reply frame larger than this is closed, not kept idle in a
# pool: websockets keeps the buffer of a large frame for as long as the socket
# is open, and pooled jobs stay open up to the idle timeout. Ordinary replies
# are well under it (100 rows of 81 columns: 254 KB); 1,000-row pages of wide
# catalog views are above it (2.5 to 7.2 MiB).
MAX_IDLE_FRAME_BYTES = 1024 * 1024


class MapepireError(Exception):
    """Base class for every error raised by this package."""


class MapepireConnectionError(MapepireError):
    """The WebSocket transport failed; the connection is dead."""


class MapepireAuthError(MapepireConnectionError):
    """The daemon refused the credentials.

    On a real daemon, a ``connect`` answered "The application server rejected
    the connection. (...)": a wrong password, or an unknown, disabled or
    expired profile. mapepire-server sends no SQLSTATE for it (it drops
    JT400's 08004), so that English text is the only marker: a daemon whose
    Toolbox messages are translated is not recognised, and its rejections
    neither start the pool's back-off nor count as rejected sign-ons.

    Also HTTP 401/403 on the WebSocket upgrade, which mapepire-server answers
    to a malformed Authorization header (a password containing ``:``, an
    empty password), never to a wrong password.
    """


class MapepireCertificateError(MapepireConnectionError):
    """The daemon's TLS certificate is not the pinned one; no credentials were sent.

    ``actual`` is ``None`` when the daemon presented no certificate at all
    (a plain ``ws://`` socket).
    """

    def __init__(self, host: str, port: int, expected: str, actual: str | None) -> None:
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"TLS certificate of {host}:{port} does not match the pinned "
            f"{expected}: it presented {actual or 'no certificate'}"
        )


class MapepireProtocolError(MapepireConnectionError):
    """The daemon broke the protocol (for example, a result that does not
    progress); the job was closed."""


class MapepireLookupBusy(MapepireConnectionError):
    """The host was not looked up because too many lookups were running (the
    person's own, or in all); a moment later it may be. Its text names the
    host and the person, so a caller who may not learn them (a binding's user
    is not the connection's owner) says :data:`LOOKUP_BUSY` instead."""


LOOKUP_BUSY = "the server is busy looking up other addresses; try again in a moment"


class MapepireTimeoutError(MapepireError):
    """No response within the deadline; the job may still be busy."""


class MapepireQueryError(MapepireError):
    """The server reported ``success: false`` for a request, or its result is
    too large to hold (:class:`MapepireResultTooLarge`); either way the job
    stays usable."""

    def __init__(
        self,
        message: str,
        *,
        sql_rc: int | None = None,
        sql_state: str | None = None,
        response: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.sql_rc = sql_rc
        self.sql_state = sql_state
        self.response = response or {}


class MapepireResultTooLarge(MapepireQueryError):
    """A reply refused before it was parsed: its result would take more than
    :data:`MAX_RESULT_BYTES` (narrow the query), or, ``busy``, more memory than
    the person's share or the process can lend it now (try again). The reply
    was read, so the job stays in step and usable; ``request_id`` is the
    request it answered."""

    def __init__(self, message: str, *, request_id: str, busy: bool = False) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.busy = busy


class DaemonServer(BaseModel):
    """Where and how to reach one Mapepire daemon (one IBM i, one profile)."""

    model_config = ConfigDict(frozen=True)

    host: str
    port: int = 8076
    user: str
    password: SecretStr
    # The daemon's certificate, pinned as ``sha256:<hex>`` of its DER form
    # (see :func:`certificate_fingerprint`). When set it is the trust decision:
    # it replaces CA and hostname verification.
    fingerprint: str | None = None
    # ``ca`` is a PEM bundle to verify the daemon against when there is no
    # pin. With neither, :meth:`MapepireConnection.connect` refuses to send the
    # credentials, unless ``ignore_unauthorized`` (tests only) skips
    # verification.
    ca: str | None = None
    ignore_unauthorized: bool = False
    # The daemon serves ``ws://`` when started with MP_UNSECURE=true.
    tls: bool = True

    @field_validator("fingerprint")
    @classmethod
    def _pin_not_empty(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("an empty fingerprint pins nothing: pass None or a pin")
        return value

    @property
    def uri(self) -> str:
        scheme = "wss" if self.tls else "ws"
        # An IPv6 literal is bracketed in a URI (RFC 3986).
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{scheme}://{host}:{self.port}/db/"

    def auth_header(self) -> str:
        raw = f"{self.user}:{self.password.get_secret_value()}".encode()
        return "Basic " + base64.b64encode(raw).decode("ascii")

    def ssl_context(self) -> ssl.SSLContext | None:
        if not self.tls:
            return None
        # A supplied CA bundle wins over ``ignore_unauthorized``: trusting a CA
        # and then skipping verification would silently accept any peer.
        if self.fingerprint or (self.ignore_unauthorized and not self.ca):
            # A pin is verified once the handshake completes
            # (:class:`MapepireConnection`), before any credential is sent.
            return _unverified_context()
        ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
        if self.ca:
            ctx.load_verify_locations(cadata=self.ca)
        return ctx

    def key(self) -> str:
        """Identity for pool sharing within this process: ``user@host:port``
        and a keyed digest of the credentials (never the password itself)."""
        digest = hmac.new(
            _KEY_SALT,
            f"{self.host}:{self.port}:{self.user}:{self.password.get_secret_value()}"
            f":{self.fingerprint or ''}".encode(),
            hashlib.sha256,
        ).hexdigest()[:16]
        return f"{self.user}@{self.host}:{self.port}#{digest}"


@functools.cache
def _unverified_context() -> ssl.SSLContext:
    """The TLS context of a pinned (or ``ignore_unauthorized``) daemon, shared.

    No CA verification, so no CA store: loading the system's
    (``create_default_context``) costs ~13 ms of CPU on the event loop, and a
    pinned job would pay it on every connect for certificates it never
    consults. ``PROTOCOL_TLS_CLIENT`` keeps the defaults otherwise (TLS 1.2
    minimum, no compression). One context serves every connection; nothing
    mutates it after this.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


# UTF-8 bytes below 0xC4 encode U+0000-U+00FF (and ASCII): a string of those
# characters is one byte a character in Python.
_BELOW_U0100 = bytes(range(0xC4))
# A minimal reply's models measure at most 3.5 KB.
_FRAME_OVERHEAD = 4096


def _parsed_bound(raw: bytes) -> int:
    """An upper bound on the memory that parsing ``raw`` and validating it as
    a reply takes, from the characters a daemon must send.

    Every object starts at a structural character: a dict, or a reply model
    with its dicts and extras, at ``{``; a list at ``[``; an element or a
    member, with its value, at ``,`` or ``:``. Containers are charged far
    above their size, so that what the budget admits is few enough for the
    cyclic GC to walk quickly; legitimate replies hold few. Strings take their
    own bytes: at most two per wire byte while decoding when every character
    is below U+0100 (three for Latin-1 in UTF-8), and up to eight with wider
    characters, which CPython stores four bytes each. The weights cover the
    measured peak of every reply shape found, with room to spare (worst: 1.3
    times, column metadata whose entries just grew their hash table); the
    tests pin them.
    """
    wide = raw.count(b"\\u") != raw.count(b"\\u00") or (
        not raw.isascii() and bool(raw.translate(None, _BELOW_U0100))
    )
    per_byte = 8 if wide else 2 if raw.isascii() else 3
    return (
        per_byte * len(raw)
        + 1024 * (raw.count(b"{") + raw.count(b"["))
        + 128 * (raw.count(b",") + raw.count(b":"))
        + _FRAME_OVERHEAD
    )


_budget_lock = threading.Lock()
_budget_used = 0  # what every live result and call borrowed past its allowance
_share_used: dict[str | None, int] = {}  # the same, per RESULT_OWNER


def _give_back(owner: str | None, size: int) -> None:
    global _budget_used
    with _budget_lock:
        _budget_used -= size
        left = _share_used.pop(owner, 0) - size
        if left:
            _share_used[owner] = left


class ResultHold:
    """The shared budget a parsed result still holds.

    Whatever keeps the rows keeps this object: the result, then the envelope
    the toolkit builds from it. The budget comes back when the last of them
    is freed, so it bounds every live parsed result in the process, however
    long a caller (agno, for every tool call of a model turn) keeps it.
    """

    __slots__ = ("__weakref__",)

    def __init__(self, owner: str | None, size: int) -> None:
        weakref.finalize(self, _give_back, owner, size)


class _ResultCharge:
    """The estimated memory one call's replies take (see MAX_RESULT_BYTES)."""

    def __init__(self, cap: int) -> None:
        self.cap = cap
        self.owner = RESULT_OWNER.get()
        self.used = 0
        self.borrowed = 0

    def take(self, size: int) -> tuple[str, bool] | None:
        """Charge ``size`` more bytes; else say why not, and whether trying
        again later can help (``busy``), charging nothing."""
        global _budget_used
        used = self.used + size
        if used > self.cap:
            return (
                "the result is too large: it would take more than "
                f"{self.cap / 2**20:g} MiB of memory",
                False,
            )
        borrow = max(0, used - RESULT_ALLOWANCE_BYTES - self.borrowed)
        if borrow:
            with _budget_lock:
                mine = _share_used.get(self.owner, 0)
                if mine + borrow > RESULT_SHARE_BYTES:
                    share = f"{RESULT_SHARE_BYTES / 2**20:g} MiB"
                    if self.owner is None:
                        return (
                            "the result cannot be held now: runs that no person "
                            f"owns are holding the {share} of memory they share "
                            "for results",
                            True,
                        )
                    return (
                        "the result cannot be held now: your other queries are "
                        f"holding your {share} share of memory for results",
                        True,
                    )
                if _budget_used + borrow > RESULT_BUDGET_BYTES:
                    return (
                        "the result cannot be held now: the API is holding too "
                        "many large results right now",
                        True,
                    )
                _share_used[self.owner] = mine + borrow
                _budget_used += borrow
            self.borrowed += borrow
        self.used = used
        return None

    def keep(self) -> ResultHold | None:
        """Hand what this call borrowed to a hold that lives with its result."""
        if not self.borrowed:
            return None
        hold, self.borrowed = ResultHold(self.owner, self.borrowed), 0
        return hold

    def release(self) -> None:
        if self.borrowed:
            _give_back(self.owner, self.borrowed)
            self.borrowed = 0


def _loads(raw: bytes | str) -> Any:
    """Parse one frame with pydantic-core's parser (1.3-1.7x ``json`` on
    result pages). Only keys (column names) go into its process-wide string
    cache: row values from IBM i are not kept there.

    What it refuses (a lone surrogate escape, nesting deeper than 200) raises
    ``ValueError``, and the job ends: mapepire-server never sends either (Gson
    escapes no surrogate, and its UTF-8 encoding turns a lone one into ``?``),
    and parsing it again with ``json`` would let a daemon hold the event loop
    for twice the parse.
    """
    return from_json(raw, cache_strings="keys")


def certificate_fingerprint(der: bytes) -> str:
    """``sha256:<hex>`` of a DER-encoded certificate: the form a pin takes."""
    return "sha256:" + hashlib.sha256(der).hexdigest()


async def resolve(host: str, port: int, person: str) -> list[str]:
    """``host``'s addresses, in the resolver's order: ``host`` itself when it
    is an IP address, else looked up for ``person``, who chose the host (the
    connection's owner, or the caller), with :mod:`hostlookup`'s bound. The
    wait takes a thread of the loop's default executor for at most 3 s; the
    lookup keeps its own thread. Raises :class:`MapepireConnectionError`."""
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(hostlookup.getaddrinfo, host, port, person)
    except hostlookup.LookupBusy as exc:
        raise MapepireLookupBusy(str(exc)) from exc
    except hostlookup.LookupRefused as exc:
        raise MapepireConnectionError(str(exc)) from exc
    except (OSError, UnicodeError) as exc:
        raise MapepireConnectionError(f"{host} does not resolve: {exc}") from exc
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise MapepireConnectionError(f"{host} does not resolve")
    return addresses


async def _each_address(
    addresses: Sequence[str], connect: Callable[[str], Awaitable[_T]]
) -> tuple[_T, str]:
    """``connect`` to each address in turn, as asyncio does for a host name:
    the next one only when a connect is refused or the address unreachable. A
    TLS failure or a timeout ends it there. The caller bounds the whole."""
    for n, address in enumerate(addresses, 1):
        try:
            return await connect(address), address
        except OSError as exc:
            if n == len(addresses) or isinstance(exc, (ssl.SSLError, TimeoutError)):
                raise
    raise MapepireConnectionError("no address to connect to")


async def fetch_certificate(
    host: str, port: int = 8076, *, addresses: Sequence[str], timeout: float = 10.0
) -> tuple[bytes, str]:
    """The DER certificate the daemon at ``host:port`` presents, unverified,
    and the address of ``addresses`` (``host``'s, from :func:`resolve`) that
    presented it.

    For trust on first use: the caller shows the certificate to a person, who
    decides whether to pin its fingerprint. Nothing is sent after the TLS
    handshake. ``timeout`` bounds the connects and the handshake together, so
    a peer that answers a byte at a time cannot hold the probe open.
    """
    ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        async with asyncio.timeout(timeout):
            (_, writer), address = await _each_address(
                addresses,
                lambda address: asyncio.open_connection(
                    address, port, ssl=ctx, server_hostname=host
                ),
            )
    except (OSError, TimeoutError) as exc:  # also ssl.SSLError
        raise MapepireConnectionError(
            f"TLS connect to {host}:{port} failed: {str(exc) or 'timed out'}"
        ) from exc
    tls = writer.get_extra_info("ssl_object")
    der = tls.getpeercert(binary_form=True) if tls is not None else None
    writer.transport.abort()  # nothing to say: no close_notify to wait for
    if not der:
        raise MapepireConnectionError(f"{host}:{port} presented no TLS certificate")
    return der, address


def _pinned_connection(host: str, port: int, pin: str) -> type[ClientConnection]:
    """A websockets connection class that checks the peer certificate against
    ``pin`` between the TLS handshake and the upgrade request, which carries
    the credentials."""

    class PinnedConnection(ClientConnection):
        async def handshake(self, *args: Any, **kwargs: Any) -> None:
            tls = self.transport.get_extra_info("ssl_object")
            der = tls.getpeercert(binary_form=True) if tls is not None else None
            actual = certificate_fingerprint(der) if der else None
            if actual != pin:
                raise MapepireCertificateError(host, port, pin, actual)
            await super().handshake(*args, **kwargs)

    return PinnedConnection


def jdbc_props(options: dict[str, Any] | None) -> str | None:
    """Render JDBC options as the ``props`` string the ``connect`` message takes.

    List values join with ``,`` (``libraries=A,B``) as mapepire-js does. A
    ``;`` or ``=`` inside a key or value would corrupt the wire string, so it
    is rejected rather than escaped.
    """
    if not options:
        return None
    parts: list[str] = []
    for key, value in options.items():
        rendered = (
            ",".join(str(v) for v in value) if isinstance(value, list) else str(value)
        )
        if any(ch in key for ch in ";=") or ";" in rendered or "=" in rendered:
            raise ValueError(f"JDBC option {key!r} contains ';' or '='")
        parts.append(f"{key}={rendered}")
    return ";".join(parts)


class MapepireConnection:
    """A single authenticated job on a Mapepire daemon."""

    def __init__(
        self,
        server: DaemonServer,
        *,
        jdbc_options: dict[str, Any] | None = None,
        application: str = "ixora",
        request_timeout: float = 30.0,
        open_timeout: float = 10.0,
        addresses: Sequence[str] | None = None,
        lookup_as: str | None,
    ) -> None:
        self._server = server
        # Where to connect: ``addresses`` (a sign-on goes where the
        # certificate was read), else the host looked up for ``lookup_as``,
        # who chose it (None only with ``addresses``).
        if addresses is None and lookup_as is None:
            raise ValueError("pass lookup_as (who chose the host) or addresses")
        if addresses is not None and not addresses:
            # connect() would otherwise look the host up for no one.
            raise ValueError("addresses is empty: pass one, or None to look it up")
        self._addresses = addresses
        self._lookup_as = lookup_as
        self._props = jdbc_props(jdbc_options)
        self._application = application
        self._request_timeout = request_timeout
        self._open_timeout = open_timeout
        self._ws: ClientConnection | None = None
        self._reader: asyncio.Task[None] | None = None
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        # Requests that stopped waiting (timeout, cancellation): the daemon
        # may still send each one reply.
        self._abandoned: set[str] = set()
        self._ids = itertools.count(1)
        self._closed = False
        self._charge: _ResultCharge | None = None  # the call in progress
        self.job: str | None = None
        # Read a frame over MAX_IDLE_FRAME_BYTES: not to be kept idle.
        self.read_large_frame = False
        self.last_used = time.monotonic()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    @property
    def closed(self) -> bool:
        return self._closed or self._ws is None

    async def __aenter__(self) -> MapepireConnection:
        return await self.connect()

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def connect(self) -> MapepireConnection:
        """Open the WebSocket (Basic auth on the upgrade) and send ``connect``.

        A pinned server whose certificate does not match raises
        :class:`MapepireCertificateError` before the credentials are sent. A
        TLS server with no pin and no CA raises :class:`MapepireConnectionError`
        before anything is sent (fail closed), unless it ignores verification.
        """
        pin = self._server.fingerprint
        if (
            self._server.tls
            and not pin
            and not self._server.ca
            and not self._server.ignore_unauthorized
        ):
            raise MapepireConnectionError(
                f"Mapepire at {self._server.host}:{self._server.port}: no pinned "
                "certificate and no CA to verify it against; the credentials "
                "are not sent"
            )
        addresses = self._addresses or await resolve(
            self._server.host, self._server.port, self._lookup_as or ""
        )
        try:
            async with asyncio.timeout(self._open_timeout):
                self._ws, _ = await _each_address(
                    addresses,
                    lambda address: ws_connect(
                        self._server.uri,
                        additional_headers={
                            "Authorization": self._server.auth_header()
                        },
                        ssl=self._server.ssl_context(),
                        open_timeout=self._open_timeout,
                        max_size=MAX_MESSAGE_BYTES,
                        # No permessage-deflate: with it, about 16 KB on the
                        # wire expands to a full frame parsed on the event
                        # loop. Without it, the daemon sends every byte the
                        # client parses.
                        compression=None,
                        close_timeout=CLOSE_TIMEOUT,
                        # Direct, like fetch_certificate: HTTP(S)_PROXY is for
                        # HTTP egress, and a proxy that refuses CONNECT to the
                        # daemon port would fail sign-on after the certificate
                        # probe succeeded.
                        proxy=None,
                        create_connection=(
                            _pinned_connection(
                                self._server.host, self._server.port, pin
                            )
                            if pin
                            else None
                        ),
                        # TCP to the address; the URI's host stays the TLS
                        # server name and the Host header, and websockets
                        # follows no redirect to another origin.
                        host=address,
                    ),
                )
        except websockets.InvalidStatus as exc:
            if exc.response.status_code in (401, 403):
                raise MapepireAuthError(
                    f"Mapepire at {self._server.host}:{self._server.port} rejected "
                    f"the credentials for {self._server.user} "
                    f"(HTTP {exc.response.status_code})"
                ) from exc
            raise MapepireConnectionError(
                f"WebSocket connect to {self._server.host}:{self._server.port} failed: {exc}"
            ) from exc
        except (
            OSError,
            TimeoutError,
            websockets.InvalidURI,
            websockets.InvalidHandshake,
        ) as exc:
            raise MapepireConnectionError(
                f"WebSocket connect to {self._server.host}:{self._server.port} failed: {exc}"
            ) from exc
        self._closed = False
        self._reader = asyncio.create_task(
            self._read_loop(), name=f"mapepire-reader:{self._server.host}"
        )
        try:
            connected = await self._call(
                ConnectRequest(
                    id=self._next_id(), props=self._props, application=self._application
                ),
                ConnectResponse,
            )
        except MapepireQueryError as exc:
            # The socket is up but the daemon could not open the JDBC job: a
            # connection failure, not a statement failure. A real daemon
            # reports every credential problem (wrong password, unknown,
            # disabled or expired profile) as "java.sql.SQLException: The
            # application server rejected the connection. (...)" with
            # sql_state null and sql_rc 0: mapepire-server wraps JT400's
            # exception and drops its SQLSTATE (08004). That English text is
            # the only marker; a translated Toolbox is not recognised
            # (MapepireAuthError). The HTTP 401/403 branch above never means a
            # wrong password.
            await self.close()
            if "rejected the connection" in str(exc):
                raise MapepireAuthError(
                    f"Mapepire at {self._server.host}:{self._server.port} rejected "
                    f"the credentials for {self._server.user}: {exc}"
                ) from exc
            raise MapepireConnectionError(f"connect rejected by daemon: {exc}") from exc
        except MapepireTimeoutError as exc:
            await self.close()
            raise MapepireConnectionError(
                f"connect to {self._server.host}:{self._server.port} timed out: {exc}"
            ) from exc
        except BaseException:
            # Transport failure, a reply that does not parse, or cancellation
            # mid-handshake: never leak the socket and reader task behind a
            # connection nobody holds.
            await self.close()
            raise
        self.job = connected.job
        return self

    async def close(self) -> None:
        """Best-effort ``exit`` then close the socket and stop the reader.

        Cancelled midway (a caller's deadline), it still drops the socket and
        stops the reader: nothing else would.
        """
        ws, self._ws = self._ws, None
        self._closed = True
        try:
            if ws is not None:
                try:
                    await asyncio.wait_for(
                        ws.send(ExitRequest(id=self._next_id()).model_dump_json()),
                        2.0,
                    )
                except Exception:  # noqa: BLE001 — closing; nothing to recover
                    pass
                try:
                    await ws.close()
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if ws is not None and ws.state is not State.CLOSED:
                ws.transport.abort()
            if self._reader is not None:
                self._reader.cancel()
                await asyncio.gather(self._reader, return_exceptions=True)
                self._reader = None
            self._fail_pending(MapepireConnectionError("connection closed"))

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------
    def _next_id(self) -> str:
        return str(next(self._ids))

    async def _read_loop(self) -> None:
        assert self._ws is not None
        ws = self._ws
        try:
            while True:
                # Bytes: the parser reads UTF-8 itself, so a page is not
                # decoded to str first.
                raw = await ws.recv(decode=False)
                if len(raw) > MAX_IDLE_FRAME_BYTES:
                    self.read_large_frame = True
                if self._closed:
                    continue  # closing: the ``exit`` reply goes unread
                delivered = self._deliver(raw)
                del raw  # an idle job keeps no copy of its last reply
                if not delivered:
                    logger.warning(
                        "mapepire: %s:%s sent a frame no request asked for; "
                        "closing the job",
                        self._server.host,
                        self._server.port,
                    )
                    self._fail_pending(self._broken("a frame no request asked for"))
                    return
        except ConnectionClosedOK:
            self._fail_pending(MapepireConnectionError("connection closed by server"))
        except ConnectionClosed as exc:
            self._fail_pending(MapepireConnectionError(f"connection closed: {exc}"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — surface as a transport failure
            self._fail_pending(MapepireConnectionError(f"reader failed: {exc}"))
        finally:
            self._closed = True
            # No one reads this socket again, so drop it: a closed job the
            # pool forgets holds no socket, and the daemon cannot fill its
            # receive buffer.
            if ws.state is not State.CLOSED:
                ws.transport.abort()

    def _deliver(self, raw: bytes) -> bool:
        """Hand a frame to the request waiting for it, or drop the one late
        reply of a request that stopped waiting.

        ``False`` for a frame no request asked for, or one that does not
        parse. The daemon sends exactly one reply per request
        (mapepire-server ``ClientRequest.run``), so such a frame ends the job.
        With no request waiting and no late reply owed, it is not even parsed.
        """
        if not self._pending and not self._abandoned:
            return False
        size = _parsed_bound(raw)
        if self._charge is None:
            # A late reply, and no call in progress to own it: it may take no
            # more than one call's allowance.
            if size > RESULT_ALLOWANCE_BYTES:
                return False
        else:
            refused = self._charge.take(size)
            if refused is not None:
                self._refuse(*refused)
                return True
        try:
            msg = _loads(raw)
        except ValueError:
            return False
        if not isinstance(msg, dict):
            return False
        key = str(msg.get("id"))
        fut = self._pending.pop(key, None)
        if fut is not None:
            if not fut.done():
                fut.set_result(msg)
            return True
        if key in self._abandoned:
            self._abandoned.discard(key)
            logger.debug("mapepire: dropped the late reply to request %s", key)
            return True
        return False

    def _broken(self, what: str) -> MapepireProtocolError:
        return MapepireProtocolError(
            f"Mapepire at {self._server.host}:{self._server.port} broke the "
            f"protocol ({what}); the job is closed"
        )

    async def _protocol_error(self, what: str) -> NoReturn:
        """Close the job of a daemon that broke the protocol, and say so."""
        await self.close()
        raise self._broken(what)

    def _refuse(self, message: str, busy: bool) -> None:
        """Answer the waiting request with :class:`MapepireResultTooLarge`:
        its reply was read but not parsed."""
        for key, fut in self._pending.items():
            if not fut.done():
                fut.set_exception(
                    MapepireResultTooLarge(message, request_id=key, busy=busy)
                )
        self._pending.clear()

    @contextlib.contextmanager
    def _charged(self, cap: int | None = None) -> Iterator[None]:
        """Charge the replies of the call that starts here, up to ``cap``
        (default :data:`MAX_RESULT_BYTES`; none when a call is already in
        progress), and give back what it borrowed however it ends."""
        if self._charge is not None:
            yield
            return
        charge = self._charge = _ResultCharge(MAX_RESULT_BYTES if cap is None else cap)
        try:
            yield
        finally:
            self._charge = None
            charge.release()

    def _fail_pending(self, exc: MapepireError) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def request(
        self, req: Request, *, timeout: float | None = None
    ) -> dict[str, Any]:
        """Send one request and return the raw response dict.

        Raises :class:`MapepireQueryError` when the server answers
        ``success: false``; transport and deadline failures raise their own
        classes. The raw dict is returned (not a model) so callers pick the
        response model that matches the request.
        """
        if self.closed or self._ws is None:
            raise MapepireConnectionError("connection is closed")
        ws = self._ws
        deadline = timeout if timeout is not None else self._request_timeout
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        with self._charged():
            self._pending[req.id] = fut
            try:
                await ws.send(req.model_dump_json(exclude_none=True))
                msg = await asyncio.wait_for(fut, deadline)
            except ConnectionClosed as exc:
                raise MapepireConnectionError(
                    f"connection closed during {req.kind}: {exc}"
                ) from exc
            except TimeoutError:
                raise MapepireTimeoutError(
                    f"{req.kind} request {req.id} timed out after {deadline}s"
                ) from None
            finally:
                # On success the reader already popped it. On timeout,
                # transport failure, or cancellation the entry must not
                # outlive the request, and the daemon may still send its one
                # reply.
                if self._pending.pop(req.id, None) is not None:
                    self._abandoned.add(req.id)
                self.last_used = time.monotonic()
        if not msg.get("success", False):
            # Only short, typed fields of the reply outlive it (MAX_REPLY_TEXT).
            error = msg.get("error")
            raise MapepireQueryError(
                reply_text(error)
                if isinstance(error, str) and error
                else f"{req.kind} failed",
                sql_rc=sql_rc(msg.get("sql_rc")),
                sql_state=sql_state(msg.get("sql_state")),
            )
        return msg

    async def _call(
        self, req: Request, model: type[_R], *, timeout: float | None = None
    ) -> _R:
        """:meth:`request`, with the reply read as ``model``. A reply that does
        not fit it closes the job (:class:`MapepireProtocolError`)."""
        with self._charged():  # the models are part of what the reply takes
            raw = await self.request(req, timeout=timeout)
            try:
                return model.model_validate(raw)
            except ValidationError:
                # Not the error's text: it quotes what the daemon sent.
                await self._protocol_error(
                    f"a {req.kind} reply that is not a {model.__name__}"
                )

    # ------------------------------------------------------------------
    # Protocol operations
    # ------------------------------------------------------------------
    async def sql(
        self, sql: str, *, rows: int | None = None, timeout: float | None = None
    ) -> QueryResult:
        req = SqlRequest(id=self._next_id(), sql=sql, rows=rows)
        return await self._call(req, QueryResult, timeout=timeout)

    async def execute(
        self,
        sql: str,
        parameters: list[Any],
        *,
        rows: int | None = None,
        timeout: float | None = None,
    ) -> QueryResult:
        req = PrepareSqlExecuteRequest(
            id=self._next_id(), sql=sql, parameters=parameters, rows=rows
        )
        return await self._call(req, QueryResult, timeout=timeout)

    async def fetch_more(
        self, cont_id: str, *, rows: int | None = None, timeout: float | None = None
    ) -> QueryResult:
        req = SqlMoreRequest(id=self._next_id(), cont_id=cont_id, rows=rows)
        return await self._call(req, QueryResult, timeout=timeout)

    async def close_cursor(self, cont_id: str) -> None:
        await self.request(SqlCloseRequest(id=self._next_id(), cont_id=cont_id))

    async def cl(self, cmd: str) -> QueryResult:
        req = ClRequest(id=self._next_id(), cmd=cmd)
        return await self._call(req, QueryResult)

    async def ping(self, *, timeout: float = 5.0) -> PingResponse:
        return await self._call(
            PingRequest(id=self._next_id()), PingResponse, timeout=timeout
        )

    async def query_all(
        self,
        sql: str,
        parameters: list[Any] | None = None,
        *,
        page_size: int = 1000,
        max_rows: int = 10_000,
        timeout: float | None = None,
        max_result_bytes: int | None = None,
    ) -> QueryResult:
        """Run a statement and page through the cursor up to ``max_rows``.

        Uses ``sql`` when there are no binds and ``prepare_sql_execute``
        otherwise, then ``sqlmore`` until ``is_done``. A cursor left open by the
        row cap (or by a mid-pagination SQL error) is closed with ``sqlclose``;
        ``is_done`` on the returned result is ``False`` when rows were capped
        so callers can flag truncation. After a timeout or transport failure
        the cursor is *not* closed: the pool discards the connection and the
        daemon ends the job with it. ``timeout`` applies to each page (``None``
        = the connection's ``request_timeout``).

        The daemon stops a page short of the rows asked for only at the end of
        the cursor, so a result takes at most ``ceil(max_rows / page_size)``
        pages (one more is allowed as slack), and the call ends within that
        many timeouts. A page with no rows that is not the last, or one page
        past that budget, raises :class:`MapepireProtocolError`. A reply that
        would take the result past :data:`MAX_RESULT_BYTES`, or past what the
        process can lend it, raises :class:`MapepireResultTooLarge` before it
        is parsed; the cursor is closed and the job stays usable. What the
        result borrowed from the shared budget stays borrowed until the last
        object keeping its rows is freed (:attr:`QueryResult.hold`), so a
        caller that copies rows out of the result and drops it must ask for no
        more than :data:`RESULT_ALLOWANCE_BYTES` (``max_result_bytes``; default
        :data:`MAX_RESULT_BYTES`), which borrows nothing.
        """
        with self._charged(max_result_bytes):
            first_page = min(page_size, max_rows)
            page_budget = math.ceil(max_rows / page_size) + 1
            try:
                if parameters:
                    result = await self.execute(
                        sql, parameters, rows=first_page, timeout=timeout
                    )
                else:
                    result = await self.sql(sql, rows=first_page, timeout=timeout)
            except MapepireResultTooLarge as exc:
                # The cursor is the statement's request id.
                await self._close_cursor_quietly(exc.request_id)
                raise
            rows: list[Any] = list(result.data)
            done = self._is_done(result)
            last, pages = result, 1
            try:
                while not done and len(rows) < max_rows:
                    if not last.data:
                        await self._protocol_error(
                            "a page with no rows that is not the last"
                        )
                    if pages >= page_budget:
                        await self._protocol_error(
                            f"more pages than {max_rows} rows take"
                        )
                    last = await self.fetch_more(
                        result.id,
                        rows=min(page_size, max_rows - len(rows)),
                        timeout=timeout,
                    )
                    pages += 1
                    rows.extend(last.data)
                    done = self._is_done(last)
            except MapepireQueryError:
                # The job is still healthy; release the server-side cursor.
                await self._close_cursor_quietly(result.id)
                raise
            if len(rows) > max_rows:
                rows = rows[:max_rows]
                done = False
            if not done:
                await self._close_cursor_quietly(result.id)
            result.data = rows
            result.is_done = done
            # What the call borrowed stays borrowed while its rows live.
            assert self._charge is not None
            result._hold = self._charge.keep()
            return result

    @staticmethod
    def _is_done(result: QueryResult) -> bool:
        if result.is_done is None:
            logger.debug(
                "mapepire: response %s carried no is_done; assuming done", result.id
            )
            return True
        return result.is_done

    async def _close_cursor_quietly(self, cont_id: str) -> None:
        try:
            await asyncio.wait_for(self.close_cursor(cont_id), 2.0)
        except (MapepireError, TimeoutError):
            logger.debug("mapepire: sqlclose failed for %s", cont_id, exc_info=True)
