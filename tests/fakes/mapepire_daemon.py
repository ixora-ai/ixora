"""A fast fake Mapepire daemon: the wire protocol, instant answers, fault knobs.

It speaks the subset of the Mapepire WebSocket protocol the client in
:mod:`mapepire` uses (``connect``, ``sql``, ``prepare_sql_execute``,
``sqlmore``, ``sqlclose``, ``cl``, ``ping``, ``exit``) over ``ws://`` or, with
``tls=True``, ``wss://`` with a self-signed certificate whose pin is
:attr:`FakeMapepire.pin`. Result pages are pre-serialized, so the daemon's own
cost per request stays small and a benchmark measures the client.

Statements pick the result (the first word decides; anything else is a
five-row catalog-like result):

- ``ROWS n`` — ``n`` rows (~200 bytes each), paged by the request's ``rows``
- ``BYTES n`` — about ``n`` bytes of rows
- any statement with ``FETCH FIRST n ROWS`` — ``n`` rows (passes read-only gates)
- ``SLEEP s`` — answer one row after ``s`` seconds
- ``FAIL`` — ``success: false`` with an SQL error (the job stays usable)
- ``DROP`` — close the WebSocket (code 1011) instead of answering
- ``RESET`` — abort the TCP connection, no close frame
- ``HANG`` — never answer (a stuck job or a half-open socket)

Knobs on the instance (change them at any time): ``sign_on_delay`` and
``sql_delay`` (seconds a sign-on and each statement take, to model a real
job's costs; a job runs one statement at a time),
``reject_upgrade`` (HTTP 401), ``reject_connect`` (the JT400 bad-password
message), ``hang_connect``, ``ping_delay``, ``fail_ping``, ``hang_all`` (stop
answering requests). :meth:`freeze` stops reading every socket, close frames
included (a half-open peer: the host vanished, the TCP state did not).
:meth:`drop_all` aborts every open socket (a daemon restart as the client
sees it).

Run standalone (a benchmark's out-of-process server)::

    uv run python -m tests.fakes.mapepire_daemon [--tls] [--port N]
        [--sign-on-delay S] [--sql-delay S]

prints one JSON line ``{"port": ..., "pin": ...}`` and serves until killed.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import ipaddress
import json
import re
import ssl
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.protocol import State

# Mirrors the daemon's MAX_WS_MESSAGE_SIZE default (50 MB).
MAX_MESSAGE_BYTES = 50 * 1024 * 1024

_COLUMNS = [
    ("TABLE_SCHEMA", "VARCHAR"),
    ("TABLE_NAME", "VARCHAR"),
    ("TABLE_TYPE", "CHAR"),
    ("TABLE_TEXT", "VARGRAPHIC"),
    ("NUMBER_ROWS", "BIGINT"),
    ("COLUMN_COUNT", "INTEGER"),
    ("LAST_ALTERED", "TIMESTAMP"),
    ("OWNER", "VARCHAR"),
]
_METADATA = json.dumps(
    {
        "column_count": len(_COLUMNS),
        "job": "000000/QUSER/QZDASOINIT",
        "columns": [
            {
                "name": name,
                "type": kind,
                "display_size": 128,
                "label": name,
                "precision": 128,
                "scale": 0,
            }
            for name, kind in _COLUMNS
        ],
    },
    separators=(",", ":"),
)
_ROW_BYTES = 200  # about, serialized
_FETCH_FIRST = re.compile(r"FETCH\s+FIRST\s+(\d+)\s+ROWS", re.IGNORECASE)


def _row(i: int) -> str:
    return json.dumps(
        {
            "TABLE_SCHEMA": "ACMEDEV",
            "TABLE_NAME": f"ORDERS{i:06d}",
            "TABLE_TYPE": "T",
            "TABLE_TEXT": f"Order header file, partition {i}",
            "NUMBER_ROWS": 1000 + i,
            "COLUMN_COUNT": 17,
            "LAST_ALTERED": "2026-09-01 10:00:00.000000",
            "OWNER": None if i % 7 == 0 else "QPGMR",
        },
        separators=(",", ":"),
    )


class _Rows:
    """Serialized rows, grown on demand, and joined pages, cached."""

    def __init__(self) -> None:
        self._rows: list[str] = []
        self._pages: dict[tuple[int, int], str] = {}

    def page(self, start: int, end: int) -> str:
        key = (start, end)
        cached = self._pages.get(key)
        if cached is None:
            while len(self._rows) < end:
                self._rows.append(_row(len(self._rows)))
            cached = ",".join(self._rows[start:end])
            if len(self._pages) < 4096:
                self._pages[key] = cached
        return cached


_ROWS = _Rows()


@dataclass(frozen=True)
class SelfSigned:
    der: bytes
    certfile: Path
    keyfile: Path

    @property
    def pin(self) -> str:
        return "sha256:" + hashlib.sha256(self.der).hexdigest()


def make_self_signed(folder: Path) -> SelfSigned:
    """A self-signed EC certificate for 127.0.0.1 and ``mapepire.test``,
    written to ``folder``."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mapepire.test")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                    x509.DNSName("mapepire.test"),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    certfile, keyfile = folder / "cert.pem", folder / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return SelfSigned(cert.public_bytes(serialization.Encoding.DER), certfile, keyfile)


@dataclass
class FakeMapepire:
    """The daemon. ``async with FakeMapepire() as fake:`` serves on a free port."""

    tls: bool = False
    host: str = "127.0.0.1"
    port: int = 0
    sign_on_delay: float = 0.0
    sql_delay: float = 0.0
    reject_upgrade: bool = False
    reject_connect: bool = False
    hang_connect: bool = False
    ping_delay: float = 0.0
    fail_ping: bool = False
    hang_all: bool = False
    frozen: bool = False
    # Observations.
    upgrades: int = 0
    sign_ons: int = 0
    peak_open: int = 0
    requests: Counter[str] = field(default_factory=Counter)
    closed_cursors: list[str] = field(default_factory=list)
    _open: set[ServerConnection] = field(default_factory=set)
    _server: Server | None = None
    _cert: SelfSigned | None = None
    _tmp: tempfile.TemporaryDirectory[str] | None = None

    # -- lifecycle -----------------------------------------------------------
    @property
    def pin(self) -> str | None:
        return self._cert.pin if self._cert else None

    @property
    def open_sockets(self) -> int:
        """Sockets not closed yet (a handler may outlive its socket)."""
        return sum(1 for ws in self._open if ws.state is not State.CLOSED)

    async def start(self) -> FakeMapepire:
        ctx = None
        if self.tls:
            if self._cert is None:
                self._tmp = tempfile.TemporaryDirectory(prefix="fake-mapepire-")
                self._cert = make_self_signed(Path(self._tmp.name))
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(self._cert.certfile, self._cert.keyfile)
        self._server = await serve(
            self._handler,
            self.host,
            self.port,
            ssl=ctx,
            process_request=self._process_request,
            max_size=MAX_MESSAGE_BYTES,
            compression=None,
        )
        self.port = next(iter(self._server.sockets)).getsockname()[1]
        return self

    async def stop(self) -> None:
        if self.frozen:
            self.drop_all()  # a frozen socket would hold the close handshake
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def restart(self) -> None:
        """Stop and serve again on the same port: every open socket dies."""
        self.drop_all()
        await self.stop()
        await self.start()

    def freeze(self) -> None:
        """Stop reading every socket, now and new: nothing is answered, not
        even a WebSocket ping or close frame."""
        self.frozen = True
        for ws in list(self._open):
            ws.transport.pause_reading()

    def drop_all(self) -> None:
        """Abort every open socket without a close frame (a crashed daemon)."""
        for ws in list(self._open):
            ws.transport.abort()

    async def __aenter__(self) -> FakeMapepire:
        return await self.start()

    async def __aexit__(self, *_: Any) -> None:
        await self.stop()
        if self._tmp is not None:
            self._tmp.cleanup()

    # -- protocol ------------------------------------------------------------
    def _process_request(self, ws: ServerConnection, request: Any) -> Any:
        self.upgrades += 1
        if self.reject_upgrade:
            return ws.respond(HTTPStatus.UNAUTHORIZED, "bad credentials\n")
        return None

    async def _handler(self, ws: ServerConnection) -> None:
        self._open.add(ws)
        if self.frozen:
            ws.transport.pause_reading()
        self.peak_open = max(self.peak_open, len(self._open))
        cursors: dict[str, tuple[int, int]] = {}  # id -> (next row, total)
        try:
            async for raw in ws:
                msg = json.loads(raw)
                kind = msg["type"]
                self.requests[kind] += 1
                if self.hang_all:
                    continue
                answer = await self._answer(ws, msg, kind, cursors)
                if answer is None:
                    continue
                if answer is _CLOSED:
                    return
                await ws.send(answer)
        except Exception:  # noqa: BLE001 — a dead client is not a daemon error
            pass
        finally:
            self._open.discard(ws)

    async def _answer(
        self,
        ws: ServerConnection,
        msg: dict[str, Any],
        kind: str,
        cursors: dict[str, tuple[int, int]],
    ) -> Any:
        rid = json.dumps(msg["id"])
        if kind == "connect":
            if self.hang_connect:
                return None
            if self.sign_on_delay:
                await asyncio.sleep(self.sign_on_delay)
            if self.reject_connect:
                return _error(
                    rid,
                    "java.sql.SQLNonTransientConnectionException: The application "
                    "server rejected the connection. (Password is incorrect.)",
                )
            self.sign_ons += 1
            return (
                f'{{"id":{rid},"success":true,"execution_time":40,'
                f'"job":"{self.sign_ons:06d}/QUSER/QZDASOINIT"}}'
            )
        if kind in ("sql", "prepare_sql_execute"):
            if self.sql_delay:
                await asyncio.sleep(self.sql_delay)
            words = msg["sql"].split()
            verb = words[0].upper() if words else ""
            if verb == "SLEEP":
                await asyncio.sleep(float(words[1]))
                total = 1
            elif verb == "FAIL":
                return _error(rid, "SQL0204 FAIL in *LIBL type *FILE not found.")
            elif verb == "DROP":
                await ws.close(code=1011, reason="daemon crashed")
                return _CLOSED
            elif verb == "RESET":
                ws.transport.abort()
                return _CLOSED
            elif verb == "HANG":
                return None
            elif verb == "ROWS":
                total = int(words[1])
            elif verb == "BYTES":
                total = max(1, int(words[1]) // _ROW_BYTES)
            elif fetch := _FETCH_FIRST.search(msg["sql"]):
                total = int(fetch.group(1))
            else:
                total = 5
            page = int(msg.get("rows") or 100)
            end = min(page, total)
            if end < total:
                cursors[msg["id"]] = (end, total)
            return _result(rid, 0, end, total, metadata=True)
        if kind == "sqlmore":
            cont = msg["cont_id"]
            start, total = cursors.get(cont, (0, 0))
            end = min(start + int(msg.get("rows") or 100), total)
            if end < total:
                cursors[cont] = (end, total)
            else:
                cursors.pop(cont, None)
            return _result(rid, start, end, total, metadata=False)
        if kind == "sqlclose":
            cursors.pop(msg["cont_id"], None)
            self.closed_cursors.append(msg["cont_id"])
            return f'{{"id":{rid},"success":true,"execution_time":0}}'
        if kind == "cl":
            return (
                f'{{"id":{rid},"success":true,"execution_time":1,"has_results":true,'
                '"is_done":true,"data":[{"MESSAGE_ID":"CPC2191"}]}'
            )
        if kind == "ping":
            if self.ping_delay:
                await asyncio.sleep(self.ping_delay)
            if self.fail_ping:
                return _error(rid, "job ended")
            return f'{{"id":{rid},"success":true,"alive":true,"db_alive":true}}'
        if kind == "exit":
            await ws.send(f'{{"id":{rid},"success":true}}')
            await ws.close()
            return _CLOSED
        return _error(rid, f"unknown request type {kind}")


_CLOSED = object()


def _error(rid: str, message: str) -> str:
    return (
        f'{{"id":{rid},"success":false,"execution_time":1,"error":'
        f'{json.dumps(message)},"sql_rc":-204,"sql_state":"42704"}}'
    )


def _result(rid: str, start: int, end: int, total: int, *, metadata: bool) -> str:
    done = "true" if end >= total else "false"
    meta = f',"metadata":{_METADATA}' if metadata else ""
    return (
        f'{{"id":{rid},"success":true,"execution_time":2,"has_results":true,'
        f'"update_count":-1,"is_done":{done},"parameter_count":0{meta},'
        f'"data":[{_ROWS.page(start, end)}]}}'
    )


async def _serve_forever(args: argparse.Namespace) -> None:
    fake = FakeMapepire(
        tls=args.tls,
        port=args.port,
        sign_on_delay=args.sign_on_delay,
        sql_delay=args.sql_delay,
    )
    await fake.start()
    print(json.dumps({"port": fake.port, "pin": fake.pin}), flush=True)
    await asyncio.Event().wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--tls", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--sign-on-delay", type=float, default=0.0)
    parser.add_argument("--sql-delay", type=float, default=0.0)
    args = parser.parse_args()
    try:
        import uvloop

        uvloop.run(_serve_forever(args))
    except ImportError:  # pragma: no cover
        asyncio.run(_serve_forever(args))
    except KeyboardInterrupt:  # pragma: no cover
        sys.exit(0)


if __name__ == "__main__":
    main()
