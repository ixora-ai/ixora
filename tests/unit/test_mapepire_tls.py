"""TLS certificate pinning in the Mapepire client, against a local TLS daemon.

The daemon serves ``wss://`` with a self-signed certificate made per test
session and records the ``Authorization`` header of every upgrade request, so
each test can show whether credentials left the client. A pin that does not
match must stop the connection after the TLS handshake and before the upgrade.
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
import ssl
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve

from mapepire import (
    DaemonServer,
    MapepireCertificateError,
    MapepireConnection,
    MapepireConnectionError,
    MapepirePool,
    certificate_fingerprint,
    fetch_certificate,
)
from tests.fakes.mapepire_daemon import SelfSigned, make_self_signed
import hostlookup
from tests.fixtures.dns import DEADLINE, silent_dns

WRONG_PIN = "sha256:" + "0" * 64


@pytest.fixture(scope="session")
def self_signed(tmp_path_factory: pytest.TempPathFactory) -> SelfSigned:
    return make_self_signed(tmp_path_factory.mktemp("tls"))


@dataclass
class Daemon:
    """Answers ``connect`` with a job and any statement with one row."""

    port: int = 0
    upgrades: list[str | None] = field(default_factory=list)

    def process_request(self, ws: ServerConnection, request: Any) -> None:
        self.upgrades.append(request.headers.get("Authorization"))

    async def handler(self, ws: ServerConnection) -> None:
        async for raw in ws:
            msg = json.loads(raw)
            if msg["type"] == "exit":
                return
            reply: dict[str, Any] = {"id": msg["id"], "success": True}
            if msg["type"] == "connect":
                reply["job"] = "1/QUSER/QZDASOINIT"
            else:
                reply |= {"has_results": True, "data": [{"N": 1}], "is_done": True}
            await ws.send(json.dumps(reply))


async def _serve(ssl_context: ssl.SSLContext | None) -> AsyncIterator[Daemon]:
    daemon = Daemon()
    async with serve(
        daemon.handler,
        "127.0.0.1",
        0,
        ssl=ssl_context,
        process_request=daemon.process_request,
    ) as server:
        daemon.port = next(iter(server.sockets)).getsockname()[1]
        yield daemon


@pytest.fixture
async def tls_daemon(self_signed: SelfSigned) -> AsyncIterator[Daemon]:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(self_signed.certfile, self_signed.keyfile)
    async for daemon in _serve(ctx):
        yield daemon


@pytest.fixture
async def plain_daemon() -> AsyncIterator[Daemon]:
    async for daemon in _serve(None):
        yield daemon


def _server(daemon: Daemon, pin: str | None, **kwargs: Any) -> DaemonServer:
    return DaemonServer(
        host="127.0.0.1",
        port=daemon.port,
        user="alice",
        password="s3cret",
        fingerprint=pin,
        **kwargs,
    )


async def test_fetch_certificate_returns_what_the_daemon_presents(
    tls_daemon: Daemon, self_signed: SelfSigned
) -> None:
    der, address = await fetch_certificate(
        "127.0.0.1", tls_daemon.port, addresses=["127.0.0.1"]
    )

    assert (der, address) == (self_signed.der, "127.0.0.1")
    assert certificate_fingerprint(der) == self_signed.pin
    assert tls_daemon.upgrades == []  # a probe sends nothing past the handshake


async def test_matching_pin_connects(
    tls_daemon: Daemon, self_signed: SelfSigned
) -> None:
    async with MapepireConnection(
        _server(tls_daemon, self_signed.pin), lookup_as="test"
    ) as conn:
        assert (await conn.query_all("VALUES 1")).data == [{"N": 1}]

    assert len(tls_daemon.upgrades) == 1
    assert tls_daemon.upgrades[0] is not None
    assert tls_daemon.upgrades[0].startswith("Basic ")


async def test_wrong_pin_stops_before_the_credentials_are_sent(
    tls_daemon: Daemon, self_signed: SelfSigned
) -> None:
    conn = MapepireConnection(_server(tls_daemon, WRONG_PIN), lookup_as="test")

    with pytest.raises(MapepireCertificateError) as info:
        await conn.connect()

    assert isinstance(info.value, MapepireConnectionError)
    assert info.value.expected == WRONG_PIN
    assert info.value.actual == self_signed.pin
    assert self_signed.pin in str(info.value)
    assert tls_daemon.upgrades == []
    assert conn.closed


async def test_pin_on_a_plain_socket_is_refused(plain_daemon: Daemon) -> None:
    server = _server(plain_daemon, WRONG_PIN, tls=False)

    with pytest.raises(MapepireCertificateError) as info:
        await MapepireConnection(server, lookup_as="test").connect()

    assert info.value.actual is None
    assert "no certificate" in str(info.value)
    assert plain_daemon.upgrades == []


async def test_pool_opens_jobs_through_the_pin(
    tls_daemon: Daemon, self_signed: SelfSigned
) -> None:
    good = MapepirePool(
        _server(tls_daemon, self_signed.pin), max_size=1, lookup_as="test"
    )
    assert (await good.execute("VALUES 1")).data == [{"N": 1}]
    await good.close()

    bad = MapepirePool(_server(tls_daemon, WRONG_PIN), max_size=1, lookup_as="test")
    with pytest.raises(MapepireCertificateError):
        await bad.execute("VALUES 1")
    assert bad.size == 0
    await bad.close()
    assert len(tls_daemon.upgrades) == 1


@pytest.mark.parametrize("pinned", [True, False])
async def test_the_proxy_environment_is_ignored(
    tls_daemon: Daemon,
    self_signed: SelfSigned,
    monkeypatch: pytest.MonkeyPatch,
    pinned: bool,
) -> None:
    """A proxy that refuses CONNECT to the daemon port, as Squid does for any
    port but 443, must not stand between sign-on and a daemon the certificate
    probe reached directly."""
    contacted: list[bool] = []

    async def refuse(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        contacted.append(True)
        writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()

    proxy = await asyncio.start_server(refuse, "127.0.0.1", 0)
    proxy_url = f"http://127.0.0.1:{proxy.sockets[0].getsockname()[1]}"
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, proxy_url)
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    try:
        await fetch_certificate("127.0.0.1", tls_daemon.port, addresses=["127.0.0.1"])
        server = (
            _server(tls_daemon, self_signed.pin)
            if pinned
            else _server(tls_daemon, None, ignore_unauthorized=True)
        )
        async with MapepireConnection(server, lookup_as="test") as conn:
            assert (await conn.query_all("VALUES 1")).data == [{"N": 1}]
    finally:
        proxy.close()
    assert contacted == []


async def test_without_a_pin_or_a_ca_nothing_is_sent(tls_daemon: Daemon) -> None:
    """Fail closed: no trust decision, no connection, no credentials."""
    with pytest.raises(MapepireConnectionError, match="no pinned certificate") as info:
        await MapepireConnection(_server(tls_daemon, None), lookup_as="test").connect()
    assert not isinstance(info.value, MapepireCertificateError)
    assert tls_daemon.upgrades == []


async def test_without_a_pin_a_ca_is_the_trust_decision(
    tls_daemon: Daemon, self_signed: SelfSigned
) -> None:
    server = _server(tls_daemon, None, ca=self_signed.certfile.read_text())
    async with MapepireConnection(server, lookup_as="test") as conn:
        assert (await conn.query_all("VALUES 1")).data == [{"N": 1}]


def test_an_empty_pin_is_refused() -> None:
    with pytest.raises(ValueError, match="empty fingerprint"):
        DaemonServer(host="h", user="u", password="p", fingerprint="")


def test_the_pool_key_digest_is_keyed_per_process() -> None:
    import hashlib

    server = DaemonServer(host="h", user="u", password="p")
    plain = hashlib.sha256(b"h:8076:u:p:").hexdigest()[:16]

    assert server.key().startswith("u@h:8076#")
    assert server.key() == DaemonServer(host="h", user="u", password="p").key()
    assert plain not in server.key()


def test_pinned_context_replaces_ca_and_hostname_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded: list[str | None] = []
    monkeypatch.setattr(
        ssl.SSLContext,
        "load_verify_locations",
        lambda self, cafile=None, capath=None, cadata=None: loaded.append(cadata),
    )
    server = DaemonServer(
        host="h",
        user="u",
        password="p",
        fingerprint=WRONG_PIN,
        ca="PEM",
        ignore_unauthorized=False,
    )

    ctx = server.ssl_context()

    assert ctx is not None
    assert ctx.verify_mode == ssl.CERT_NONE
    assert not ctx.check_hostname
    assert loaded == []


def test_pinned_context_is_shared_and_loads_no_ca_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CA store costs ~13 ms per load and a pin never consults it."""
    from mapepire.connection import _unverified_context

    def no_store(*_: Any, **__: Any) -> None:
        raise AssertionError("a pinned context loaded the CA store")

    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", no_store)
    monkeypatch.setattr(ssl.SSLContext, "set_default_verify_paths", no_store)
    _unverified_context.cache_clear()
    one = DaemonServer(host="h", user="u", password="p", fingerprint=WRONG_PIN)
    two = DaemonServer(
        host="g", user="v", password="q", fingerprint="sha256:" + "1" * 64
    )

    ctx = one.ssl_context()

    assert ctx is not None and ctx is two.ssl_context()
    assert ctx.verify_mode == ssl.CERT_NONE and not ctx.check_hostname
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_pool_identity_includes_the_pin() -> None:
    plain = DaemonServer(host="h", user="u", password="p")
    pinned = DaemonServer(host="h", user="u", password="p", fingerprint=WRONG_PIN)

    assert plain.key() != pinned.key()
    assert plain.key().split("#")[0] == pinned.key().split("#")[0] == "u@h:8076"


def test_an_ipv6_literal_is_bracketed_in_the_uri() -> None:
    assert (
        DaemonServer(host="::1", user="u", password="p").uri == "wss://[::1]:8076/db/"
    )
    assert DaemonServer(host="h", user="u", password="p").uri == "wss://h:8076/db/"


async def test_fetch_certificate_from_a_closed_port_is_a_connection_error() -> None:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    with pytest.raises(MapepireConnectionError, match=f"127.0.0.1:{port}"):
        await fetch_certificate("127.0.0.1", port, addresses=["127.0.0.1"], timeout=2.0)


async def test_fetch_certificate_from_a_plain_socket_is_a_connection_error(
    plain_daemon: Daemon,
) -> None:
    with pytest.raises(MapepireConnectionError):
        await fetch_certificate("127.0.0.1", plain_daemon.port, addresses=["127.0.0.1"])


async def test_a_peer_that_trickles_bytes_cannot_hold_the_probe_open() -> None:
    """The deadline covers the whole handshake, not each read: a peer sending
    a byte at a time used to keep a request worker thread for good."""
    stop = asyncio.Event()

    async def trickle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        # A handshake record header announcing 16 KiB, then its body a byte
        # every 50 ms: the record never completes.
        writer.write(b"\x16\x03\x03\x40\x00")
        while not stop.is_set():
            writer.write(b"\x00")
            await writer.drain()
            await asyncio.sleep(0.05)
        writer.close()

    server = await asyncio.start_server(trickle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    started = time.monotonic()
    try:
        with pytest.raises(MapepireConnectionError, match="timed out"):
            await fetch_certificate(
                "127.0.0.1", port, addresses=["127.0.0.1"], timeout=0.5
            )
    finally:
        stop.set()
        server.close()
    assert time.monotonic() - started < 2.0


# ---------------------------------------------------------------------
# F22  a host given by name
# ---------------------------------------------------------------------


def _names(monkeypatch: pytest.MonkeyPatch, table: dict[str, list[str]]) -> list[str]:
    """Resolve the names in ``table`` (after 20 ms, like a real resolver);
    the names looked up, in order."""
    real = socket.getaddrinfo
    asked: list[str] = []

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in table:
            return real(host, port, *args, **kwargs)
        asked.append(host)
        time.sleep(0.02)
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (a, port, 0, 0))
            if ":" in a
            else (socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port))
            for a in table[host]
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return asked


def _named(daemon: Daemon, host: str, pin: str | None, **kwargs: Any) -> DaemonServer:
    return _server(daemon, pin, **kwargs).model_copy(update={"host": host})


async def test_a_pinned_host_name_connects_to_its_address(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _names(monkeypatch, {"ibmi.example": ["127.0.0.1"]})
    server = _named(tls_daemon, "ibmi.example", self_signed.pin)
    async with MapepireConnection(server, lookup_as="adam") as conn:
        assert (await conn.query_all("VALUES 1")).data == [{"N": 1}]
    assert asked == ["ibmi.example"]


async def test_a_ca_checks_the_name_not_the_address(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name stays the TLS server name: the certificate names
    mapepire.test, so another name for the same address is refused before
    any credential is sent."""
    _names(monkeypatch, {"mapepire.test": ["127.0.0.1"], "other.test": ["127.0.0.1"]})
    ca = self_signed.certfile.read_text()
    async with MapepireConnection(
        _named(tls_daemon, "mapepire.test", None, ca=ca), lookup_as="test"
    ):
        pass
    with pytest.raises(MapepireConnectionError, match="CERTIFICATE_VERIFY_FAILED"):
        await MapepireConnection(
            _named(tls_daemon, "other.test", None, ca=ca), lookup_as="test"
        ).connect()
    assert tls_daemon.upgrades == ["Basic YWxpY2U6czNjcmV0"]


async def test_each_address_is_tried_in_turn(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing listens on ::1 at the daemon's port: the next address is used."""
    _names(monkeypatch, {"ibmi.example": ["::1", "127.0.0.1"]})
    server = _named(tls_daemon, "ibmi.example", self_signed.pin)
    async with MapepireConnection(server, lookup_as="test") as conn:
        assert (await conn.query_all("VALUES 1")).data == [{"N": 1}]


def test_an_empty_address_list_is_refused() -> None:
    """Connecting to no address would look the host up for no one: an empty
    list is refused at once, with or without lookup_as."""
    server = DaemonServer(
        host="ibmi.example", user="alice", password="s3cret", fingerprint=WRONG_PIN
    )
    for lookup_as in (None, "adam"):
        with pytest.raises(ValueError, match="addresses is empty"):
            MapepireConnection(server, addresses=[], lookup_as=lookup_as)


async def test_jobs_that_open_at_once_share_their_lookup(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pool's jobs open at once on its owner's name: they share the lookup,
    and none is refused as the owner's second lookup."""
    asked = _names(monkeypatch, {"ibmi.example": ["127.0.0.1"]})
    server = _named(tls_daemon, "ibmi.example", self_signed.pin)
    jobs = await asyncio.gather(
        *(MapepireConnection(server, lookup_as="adam").connect() for _ in range(4))
    )
    for job in jobs:
        await job.close()
    assert len(tls_daemon.upgrades) == 4
    assert len(asked) < 4  # shared


async def test_two_cold_pools_of_one_owner_open_at_once(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One owner's connections to two systems, both cold, in one model turn:
    the second host's lookup waits for the first's instead of being refused
    as the owner's second lookup."""
    _names(monkeypatch, {"a.example": ["127.0.0.1"], "b.example": ["127.0.0.1"]})
    pools = [
        MapepirePool(_named(tls_daemon, host, self_signed.pin), lookup_as="bob")
        for host in ("a.example", "b.example")
    ]
    try:
        results = await asyncio.gather(*(p.execute("VALUES 1") for p in pools))
    finally:
        for pool in pools:
            await pool.close()
    assert [r.data for r in results] == [[{"N": 1}]] * 2


async def test_one_owners_silent_dns_takes_no_other_owners_lookup(
    tls_daemon: Daemon, self_signed: SelfSigned, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pool's lookups count against its connection's owner: while Mallory's
    name never answers, her next pool is refused at once, and Adam's runs."""
    _names(monkeypatch, {"ibmi.example": ["127.0.0.1"]})
    with silent_dns(monkeypatch, "s0.attacker.example", "s1.attacker.example"):

        async def mallory(host: str) -> None:
            pool = MapepirePool(
                _named(tls_daemon, host, self_signed.pin), lookup_as="mallory"
            )
            try:
                await pool.execute("VALUES 1")
            finally:
                await pool.close()

        with pytest.raises(
            MapepireConnectionError, match=f"within {DEADLINE:g} seconds"
        ):
            await mallory("s0.attacker.example")
        started = time.monotonic()
        with pytest.raises(MapepireConnectionError, match="same person is running"):
            await mallory("s1.attacker.example")
        # It waited for her young lookup, half a second at most.
        assert time.monotonic() - started < hostlookup._JOIN_SECONDS + 0.1
        adam = MapepirePool(
            _named(tls_daemon, "ibmi.example", self_signed.pin), lookup_as="adam"
        )
        try:
            assert (await adam.execute("VALUES 1")).data == [{"N": 1}]
        finally:
            await adam.close()
