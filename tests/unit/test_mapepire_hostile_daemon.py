"""The Mapepire client against a daemon that breaks the protocol on purpose.

A member may store a connection to a host they run, so every daemon reply is
untrusted. Each test scripts one hostile daemon and checks that the call ends
promptly with a :class:`~mapepire.MapepireError` (the class the API maps to a
response), and that the job leaves no open socket, reader task, or unbounded
buffer behind. Real daemons send exactly one reply per request and stop a page
short only at the end of the cursor (``BlockRetrievableRequest`` in
mapepire-server), so none of these replies come from one.
"""

from __future__ import annotations

import asyncio
import gc
import json
import time
import tracemalloc
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, cast
from unittest import mock
from uuid import UUID, uuid4

import anyio
import pytest
from pydantic import ValidationError
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

import connections.service as service_mod
import connections.signon as signon
from auth.principals import Principal
import mapepire.connection as connection_mod
from connections.service import ConnectionsService, ConnectionTarget, SignOnFailed
from mapepire import (
    DaemonServer,
    close_pool,
    MapepireAuthError,
    MapepireConnection,
    MapepireConnectionError,
    MapepirePool,
    MapepireProtocolError,
    MapepireQueryError,
    MapepireTimeoutError,
)

Script = Callable[[ServerConnection, dict[str, Any]], Awaitable[None]]

SIGN_ON_ROW = {"SYSTEM_NAME": "ACMEDEV", "USER_NAME": "ALICE", "RELEASE": "7.5"}


@dataclass
class Daemon:
    """A scripted daemon on loopback ``ws://``.

    It answers ``connect`` with ``connect_reply`` (after ``connect_delay``
    seconds, then sends ``push`` frames no request asked for) and ``exit``
    like a real daemon, and hands every other request to ``script``.
    """

    script: Script
    connect_reply: dict[str, Any] = field(
        default_factory=lambda: {"success": True, "job": "1/QUSER/QZDASOINIT"}
    )
    connect_delay: float = 0.0
    push: list[str] = field(default_factory=list)
    port: int = 0
    requests: list[dict[str, Any]] = field(default_factory=list)
    sockets: list[ServerConnection] = field(default_factory=list)
    offered: list[str | None] = field(default_factory=list)

    @property
    def open_sockets(self) -> int:
        return sum(1 for ws in self.sockets if ws.state is not State.CLOSED)

    async def handler(self, ws: ServerConnection) -> None:
        self.sockets.append(ws)
        self.offered.append(
            ws.request.headers.get("Sec-WebSocket-Extensions") if ws.request else None
        )
        try:
            async for raw in ws:
                msg = json.loads(raw)
                self.requests.append(msg)
                if msg["type"] == "exit":
                    # As mapepire-server's Exit: a reply, then the close.
                    await ws.send(json.dumps({"id": msg["id"], "success": True}))
                    await ws.close()
                    return
                if msg["type"] == "connect":
                    await asyncio.sleep(self.connect_delay)
                    await ws.send(json.dumps({"id": msg["id"], **self.connect_reply}))
                    for frame in self.push:
                        await asyncio.sleep(0.02)
                        await ws.send(frame)
                    continue
                await self.script(ws, msg)
        except ConnectionClosed:
            pass


async def _reply(ws: ServerConnection, msg: dict[str, Any], **fields: Any) -> None:
    await ws.send(
        json.dumps({"id": msg["id"], "success": True, "execution_time": 1, **fields})
    )


async def _rows(ws: ServerConnection, msg: dict[str, Any]) -> None:
    """A well-behaved answer: the rows asked for, all of them, done."""
    if msg["type"] in ("sql", "prepare_sql_execute", "sqlmore"):
        await _reply(ws, msg, has_results=True, data=[SIGN_ON_ROW], is_done=True)
    else:
        await _reply(ws, msg, alive=True, db_alive=True)


@asynccontextmanager
async def _serve(script: Script = _rows, **knobs: Any) -> AsyncIterator[Daemon]:
    daemon = Daemon(script, **knobs)
    # Default compression ("deflate"), as Jetty offers it to a client that asks.
    async with serve(daemon.handler, "127.0.0.1", 0) as server:
        daemon.port = next(iter(server.sockets)).getsockname()[1]
        yield daemon


def _server(daemon: Daemon) -> DaemonServer:
    return DaemonServer(
        host="127.0.0.1", port=daemon.port, user="ALICE", password="pw", tls=False
    )


async def _settle() -> None:
    """Let both ends see a close the other just sent."""
    for _ in range(10):
        await asyncio.sleep(0.02)


async def _sign_on_from_a_request_thread(server: DaemonServer) -> Any:
    """``POST /connections`` as the API runs it: a sync route on a worker
    thread hands the sign-on to the app's event loop (``service._run``)."""
    service = ConnectionsService(vault=cast(Any, object()))
    alice = Principal(uuid4(), "alice", "member", False)

    async def presented(server: DaemonServer, person: str) -> tuple[str, str]:
        # These daemons serve plain ws://: no certificate to read.
        return server.fingerprint or "", server.host

    with mock.patch.object(service_mod, "_presented", presented):
        return await asyncio.wait_for(
            anyio.to_thread.run_sync(
                service._sign_on, alice, server, {}, abandon_on_cancel=True
            ),
            5,
        )


# ---------------------------------------------------------------------
# F4  a result that never ends
# ---------------------------------------------------------------------


async def _never_done(ws: ServerConnection, msg: dict[str, Any]) -> None:
    """Every page empty, every page "more to come"."""
    await _reply(ws, msg, has_results=True, data=[], is_done=False)


async def test_an_empty_page_that_is_not_done_ends_the_call() -> None:
    async with _serve(_never_done) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireConnectionError, match="no rows"):
            await asyncio.wait_for(conn.query_all("SELECT 1"), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0


async def test_a_daemon_that_trickles_rows_runs_out_of_pages() -> None:
    """One row per page while ten are asked for: a real daemon never stops a
    page short before the end, so the call ends after the pages a full result
    takes, not after ``max_rows`` pages of ``timeout`` each."""

    async def one_row(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await _reply(ws, msg, has_results=True, data=[{"N": 1}], is_done=False)

    async with _serve(one_row) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireConnectionError, match="pages"):
            await asyncio.wait_for(
                conn.query_all("SELECT 1", page_size=10, max_rows=30), 5
            )
        pages = [r for r in daemon.requests if r["type"] in ("sql", "sqlmore")]
        assert len(pages) <= 4  # ceil(30 / 10) + 1
        assert conn.closed


async def test_sign_on_to_a_daemon_that_never_finishes_fails() -> None:
    async with _serve(_never_done) as daemon:
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))
        await _settle()
        assert daemon.open_sockets == 0


async def test_sign_on_has_an_overall_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each step of a sign-on has its own deadline; the whole sign-on has one
    too, so a daemon that answers each step just in time cannot hold the
    request's worker thread for their sum."""
    monkeypatch.setattr(signon, "SIGN_ON_TIMEOUT", 0.3, raising=False)
    async with _serve(connect_delay=1.0) as daemon:
        with pytest.raises(MapepireTimeoutError):
            await asyncio.wait_for(signon.sign_on(_server(daemon), {}, "127.0.0.1"), 5)
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))
        await _settle()
        assert daemon.open_sockets == 0


# ---------------------------------------------------------------------
# F20  a result too large to hold
# ---------------------------------------------------------------------


async def test_a_result_past_the_byte_cap_ends_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connection_mod, "MAX_RESULT_BYTES", 64 * 1024, raising=False)
    wide = {"A": "x" * 16 * 1024}

    async def wide_rows(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sqlclose":
            await _reply(ws, msg)
        else:
            await _reply(ws, msg, has_results=True, data=[wide], is_done=False)

    async with _serve(wide_rows) as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            with pytest.raises(MapepireQueryError, match="too large"):
                await asyncio.wait_for(
                    conn.query_all("SELECT", page_size=1, max_rows=100), 5
                )
            sent = [r["type"] for r in daemon.requests]
            assert sent.count("sqlmore") < 10
            assert sent[-1] == "sqlclose"
            assert not conn.closed  # the job answered; it stays usable


async def test_the_client_does_not_offer_permessage_deflate() -> None:
    """Deflate lets about 16 KB on the wire expand to a full frame on the API's
    event loop; without it, the daemon pays for every byte the client parses."""
    async with _serve() as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test"):
            pass
    assert daemon.offered == [None]


async def test_a_frame_over_the_size_limit_closes_the_job() -> None:
    big = "x" * (16 * 1024 * 1024)  # was accepted (up to 50 MB)

    async def one_big_row(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await _reply(ws, msg, has_results=True, data=[{"A": big}], is_done=True)

    async with _serve(one_big_row) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireConnectionError, match="message too big"):
            await asyncio.wait_for(conn.sql("SELECT"), 5)
        assert conn.closed
        await conn.close()


async def test_a_wide_legitimate_result_is_not_refused() -> None:
    """The widest real page measured, 1,000 rows of ``SELECT * FROM
    QSYS2.SYSROUTINES`` (49 columns, routine bodies, Latin-1 text), is
    estimated at about 41 MiB; a page like it, with the extra row the toolkit
    asks for, still fits under MAX_RESULT_BYTES."""
    row: dict[str, str] = {f"C{i:02d}": "QSYS2" for i in range(48)}
    row["ROUTINE_DEFINITION"] = "\u00e9" + "x" * 9_000
    rows = [row] * 1_000

    def frame(msg: dict[str, Any], data: list[Any], done: bool) -> str:
        reply = {"id": msg["id"], "success": True, "has_results": True}
        return json.dumps({**reply, "is_done": done, "data": data}, ensure_ascii=False)

    page = frame({"id": "2"}, rows, False).encode()
    assert connection_mod._parsed_bound(page) > 40 * 2**20  # type: ignore[attr-defined]

    async def wide(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sqlmore":
            await ws.send(frame(msg, rows[:1], True))
        else:
            await ws.send(frame(msg, rows, False))

    async with _serve(wide) as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            result = await asyncio.wait_for(
                conn.query_all("SELECT", page_size=1_000, max_rows=1_001), 5
            )
    assert len(result.data) == 1_001


# ---------------------------------------------------------------------
# F21  a reply that does not parse
# ---------------------------------------------------------------------

# Passes request() (the id matches, success is true) and fails ConnectResponse:
# pydantic does not coerce an int to a str.
BAD_CONNECT = {"success": True, "job": 5}


async def test_a_connect_reply_that_does_not_parse_closes_the_socket() -> None:
    async with _serve(connect_reply=BAD_CONNECT) as daemon:
        conn = MapepireConnection(_server(daemon), lookup_as="test")
        with pytest.raises(MapepireProtocolError):
            await asyncio.wait_for(conn.connect(), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0


async def test_sign_on_to_a_daemon_whose_connect_reply_does_not_parse_fails() -> None:
    async with _serve(connect_reply=BAD_CONNECT) as daemon:
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))
        await _settle()
        assert daemon.open_sockets == 0


async def test_a_pool_stops_opening_jobs_whose_connect_reply_does_not_parse() -> None:
    """A failed open counts as a sign-on failure: the caller gets it at once,
    not after reopening (and leaking) jobs until its acquire deadline."""
    async with _serve(connect_reply=BAD_CONNECT) as daemon:
        pool = MapepirePool(
            _server(daemon), max_size=2, acquire_timeout=2.0, lookup_as="test"
        )
        with pytest.raises(MapepireConnectionError):
            await asyncio.wait_for(pool.execute("SELECT 1"), 5)
        await pool.close()
        await _settle()
        assert sum(1 for r in daemon.requests if r["type"] == "connect") == 1
        assert daemon.open_sockets == 0


async def _malformed(ws: ServerConnection, msg: dict[str, Any]) -> None:
    """A success with fields of the wrong type for every reply model."""
    await _reply(ws, msg, data=5, alive="maybe")


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.sql("SELECT 1"),
        lambda c: c.execute("SELECT ?", [1]),
        lambda c: c.fetch_more("2"),
        lambda c: c.cl("DSPLIBL"),
        lambda c: c.ping(),
    ],
    ids=["sql", "execute", "sqlmore", "cl", "ping"],
)
async def test_a_reply_that_does_not_parse_closes_the_job(
    call: Callable[[MapepireConnection], Awaitable[Any]],
) -> None:
    async with _serve(_malformed) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireProtocolError):
            await asyncio.wait_for(call(conn), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0


async def test_a_pooled_call_whose_reply_does_not_parse_fails_as_a_mapepire_error() -> (
    None
):
    async with _serve(_malformed) as daemon:
        pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
        with pytest.raises(MapepireConnectionError):
            await asyncio.wait_for(pool.execute("SELECT 1"), 5)
        await pool.close()
        await _settle()
        assert daemon.open_sockets == 0


@pytest.mark.parametrize("data", [[], [5], [{"USER_NAME": "ALICE"}]])
async def test_sign_on_whose_row_is_not_the_sign_on_row_fails(data: list[Any]) -> None:
    async def row(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await _reply(ws, msg, has_results=True, data=data, is_done=True)

    async with _serve(row) as daemon:
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))
        await _settle()
        assert daemon.open_sockets == 0


# ---------------------------------------------------------------------
# F26  a frame no request asked for
# ---------------------------------------------------------------------

STRAY = json.dumps({"id": "999", "success": True, "data": [{"A": "x" * 1024}]})


@pytest.fixture
def parsed(monkeypatch: pytest.MonkeyPatch) -> list[bytes | str]:
    """Every frame the client parses."""
    frames: list[bytes | str] = []
    real = connection_mod._loads

    def spy(raw: bytes | str) -> Any:
        frames.append(raw)
        return real(raw)

    monkeypatch.setattr(connection_mod, "_loads", spy)
    return frames


async def test_a_frame_to_an_idle_job_closes_it_unread(parsed: list[Any]) -> None:
    async with _serve(push=[STRAY]) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        await _settle()
        assert conn.closed
        assert daemon.open_sockets == 0
        assert len(parsed) == 1  # the connect reply only
        with pytest.raises(MapepireConnectionError):
            await conn.sql("SELECT 1")
        await conn.close()


async def test_a_frame_to_an_idle_pooled_job_closes_it(parsed: list[Any]) -> None:
    async def then_stray(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await _rows(ws, msg)
        await asyncio.sleep(0.05)
        await ws.send(STRAY)

    async with _serve(then_stray) as daemon:
        pool = MapepirePool(_server(daemon), max_size=1, min_idle=1, lookup_as="test")
        assert (await pool.execute("SELECT 1")).data == [SIGN_ON_ROW]
        await _settle()
        assert daemon.open_sockets == 0  # the idle job's socket is gone
        assert len(parsed) == 2  # connect and sql replies; the stray unread
        # The next call opens a new job.
        assert (await pool.execute("SELECT 1")).data == [SIGN_ON_ROW]
        await pool.close()
        assert sum(1 for r in daemon.requests if r["type"] == "connect") == 2


@pytest.mark.parametrize(
    "stray", [STRAY, "not json", "[1]"], ids=["id", "text", "list"]
)
async def test_a_frame_for_no_request_fails_the_call_in_flight(
    parsed: list[Any], stray: str
) -> None:
    """The client parses the frame to read its id, and the job ends there:
    the reply that follows is never parsed."""

    async def stray_first(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await ws.send(stray)
        await _rows(ws, msg)

    async with _serve(stray_first) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireProtocolError, match="no request asked for"):
            await asyncio.wait_for(conn.sql("SELECT 1"), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0
        assert len(parsed) == 2  # the connect reply and the stray frame
        await conn.close()


async def _until(done: Callable[[], bool]) -> None:
    for _ in range(200):
        if done():
            return
        await asyncio.sleep(0.01)


async def test_a_request_that_stopped_waiting_gets_one_late_reply(
    parsed: list[Any],
) -> None:
    """A reply after the caller's deadline is dropped and the job kept, as
    before; a second frame with the same id closes it."""
    timed_out, again = asyncio.Event(), asyncio.Event()

    async def late_twice(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await timed_out.wait()
        await _rows(ws, msg)
        await again.wait()
        await _rows(ws, msg)

    async with _serve(late_twice) as daemon:
        conn = await MapepireConnection(
            _server(daemon), request_timeout=0.1, lookup_as="test"
        ).connect()
        with pytest.raises(MapepireTimeoutError):
            await conn.sql("SELECT 1")
        timed_out.set()
        await _until(lambda: len(parsed) == 2)  # the connect and late replies
        assert len(parsed) == 2
        assert not conn.closed
        again.set()
        await _until(lambda: conn.closed)
        assert conn.closed
        await conn.close()


async def test_a_normal_close_reads_no_frame(parsed: list[Any]) -> None:
    """The daemon answers ``exit`` before it closes; closing does not parse
    that reply or count it as a protocol break."""
    async with _serve() as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            await conn.ping()
        assert len(parsed) == 2  # the connect and ping replies
        assert [r["type"] for r in daemon.requests] == ["connect", "ping", "exit"]


@pytest.mark.parametrize(
    "data",
    ['["\\ud800"]', "[" + "[" * 250 + "]" * 250 + "]"],
    ids=["lone-surrogate", "too-deep"],
)
async def test_a_reply_the_parser_refuses_closes_the_job(data: str) -> None:
    """mapepire-server never sends such a reply: Gson escapes no surrogate,
    its UTF-8 encoding turns a lone one into ``?``, and rows nest two levels.
    Parsing it a second time with ``json`` cost a hostile daemon's frame about
    0.8 s of the event loop."""

    async def refused(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await ws.send(
            '{"id":"%s","success":true,"has_results":true,"is_done":true,'
            '"data":%s}' % (msg["id"], data)
        )

    async with _serve(refused) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireProtocolError):
            await asyncio.wait_for(conn.sql("SELECT 1"), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0
        await conn.close()


# ---------------------------------------------------------------------
# F20  the memory a result takes once parsed
# ---------------------------------------------------------------------

# 1 MiB of column metadata in tiny entries: about 72 MiB once each entry is a
# ColumnMetaData model (the reviewer's worst shape).
COLUMNS_1MIB = ",".join(['{"name":""}'] * (2**20 // 12))
# One row holding 32,768 one-key objects: about 256 KiB on the wire,
# estimated at about 40 MiB.
WIDE_ROW = '[{"r":[' + ",".join(['{"A":1}'] * 32768) + "]}]"


def _page(msg: dict[str, Any], data: str, *, done: bool, extra: str = "") -> str:
    return '{"id":"%s","success":true,"has_results":true,"is_done":%s,%s"data":%s}' % (
        msg["id"],
        "true" if done else "false",
        extra,
        data,
    )


def _held() -> int:
    return int(connection_mod._budget_used)  # type: ignore[attr-defined]


async def test_a_reply_over_the_result_cap_is_refused_unparsed(
    parsed: list[Any],
) -> None:
    """Sign-on's shape (``max_rows=1``): the first page is refused before it is
    parsed, its cursor is closed by the ``sql`` request's id, and the job
    stays usable."""

    async def columns(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql":
            meta = '"metadata":{"columns":[%s]},' % COLUMNS_1MIB
            await ws.send(_page(msg, "[]", done=True, extra=meta))
        else:
            await _rows(ws, msg)

    async with _serve(columns) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireQueryError, match="too large") as info:
            await asyncio.wait_for(conn.query_all("SELECT", max_rows=1), 5)
        assert type(info.value).__name__ == "MapepireResultTooLarge"
        assert len(parsed) == 2  # the connect and sqlclose replies only
        sql_id = next(r["id"] for r in daemon.requests if r["type"] == "sql")
        assert {"type": "sqlclose", "cont_id": sql_id}.items() <= daemon.requests[
            -1
        ].items()
        assert not conn.closed
        assert (await conn.ping()).alive
        assert _held() == 0
        await conn.close()


async def test_one_call_never_holds_more_than_the_result_cap(
    parsed: list[Any],
) -> None:
    async def pages(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] in ("sql", "sqlmore"):
            await ws.send(_page(msg, WIDE_ROW, done=False))
        else:
            await _rows(ws, msg)

    async with _serve(pages) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireQueryError, match="too large"):
            await asyncio.wait_for(conn.query_all("SELECT", max_rows=1001), 5)
        assert sum(1 for f in parsed if len(f) > 100_000) == 1  # page 2 unread
        sent = [r["type"] for r in daemon.requests]
        assert sent.count("sqlmore") == 1
        assert sent[-1] == "sqlclose"
        assert not conn.closed
        assert _held() == 0
        await conn.close()


async def test_the_shared_budget_fails_fast_and_spares_small_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While one call holds most of the budget, another's large result is
    refused at once (it does not wait), and a small result still runs."""
    monkeypatch.setattr(connection_mod, "RESULT_BUDGET_BYTES", 48 * 2**20)
    release = asyncio.Event()

    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql" and msg["sql"] == "SMALL":
            await _rows(ws, msg)
        elif msg["type"] == "sql":
            await ws.send(_page(msg, WIDE_ROW, done=False))
        elif msg["type"] == "sqlmore":
            await release.wait()
            await _reply(ws, msg, has_results=True, data=[{"A": 1}], is_done=True)
        else:
            await _rows(ws, msg)

    async with _serve(script) as daemon:
        holder, other, small = [
            await MapepireConnection(_server(daemon), lookup_as="test").connect()
            for _ in range(3)
        ]
        held = asyncio.create_task(holder.query_all("HOLD", max_rows=1001))
        await _until(lambda: _held() > 0)
        start = time.monotonic()
        with pytest.raises(MapepireQueryError, match="too many large results"):
            await asyncio.wait_for(other.query_all("BIG", max_rows=1001), 5)
        assert time.monotonic() - start < 1
        assert (await small.query_all("SMALL")).data == [SIGN_ON_ROW]
        release.set()
        result = await held
        assert len(result.data) == 2
        assert _held() > 0  # the result keeps its share while it lives
        del result, held
        await asyncio.sleep(0)  # the task's done callbacks let go of it
        assert _held() == 0
        for conn in (holder, other, small):
            await conn.close()


@pytest.mark.parametrize("ending", ["error", "timeout", "cancel", "protocol"])
async def test_a_call_gives_back_what_it_borrowed_however_it_ends(
    ending: str,
) -> None:
    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql":
            await ws.send(_page(msg, WIDE_ROW, done=False))
        elif msg["type"] == "sqlmore" and ending == "error":
            await ws.send('{"id":"%s","success":false,"error":"boom"}' % msg["id"])
        elif msg["type"] == "sqlmore" and ending == "protocol":
            await ws.send(_page(msg, "[]", done=False))
        elif msg["type"] == "sqlmore":
            await ws.wait_closed()  # never answers
        else:
            await _rows(ws, msg)

    async with _serve(script) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        call = asyncio.create_task(conn.query_all("SELECT", max_rows=1001, timeout=0.3))
        await _until(lambda: _held() > 0)
        if ending == "cancel":
            call.cancel()
        with pytest.raises(
            asyncio.CancelledError
            if ending == "cancel"
            else connection_mod.MapepireError
        ):
            await call
        assert _held() == 0
        assert conn._charge is None  # type: ignore[attr-defined]
        await conn.close()


async def test_a_late_reply_over_the_allowance_closes_the_job_unread(
    parsed: list[Any],
) -> None:
    """No call owns a late reply, so it may be no larger than one call's
    allowance; a larger one closes the job before it is parsed."""
    timed_out = asyncio.Event()
    rows = "[" + ",".join(['{"A":1}'] * 8192) + "]"  # 64 KiB, about 10 MiB parsed

    async def late(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await timed_out.wait()
        await ws.send(_page(msg, rows, done=True))

    async with _serve(late) as daemon:
        conn = await MapepireConnection(
            _server(daemon), request_timeout=0.1, lookup_as="test"
        ).connect()
        with pytest.raises(MapepireTimeoutError):
            await conn.sql("SELECT 1")
        timed_out.set()
        await _until(lambda: conn.closed)
        assert conn.closed
        assert len(parsed) == 1  # the connect reply only
        await conn.close()


async def test_an_idle_job_keeps_no_copy_of_its_last_reply() -> None:
    """Review P4: the reader dropped its last frame only when the next one came."""
    big = "x" * (4 * 2**20)

    async def one_big(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql":
            await ws.send(_page(msg, '[{"A":"%s"}]' % big, done=True))
        else:
            await _rows(ws, msg)

    async with _serve(one_big) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        gc.collect()
        tracemalloc.start()
        try:
            result = await conn.query_all("SELECT")
            assert len(result.data[0]["A"]) == len(big)
            del result
            gc.collect()
            await _settle()
            held = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
        # websockets' read buffer may keep one copy; the reader keeps none.
        assert held < 1.5 * len(big)
        await conn.close()


@pytest.mark.parametrize(
    "extra",
    [
        '"metadata":{"columns":[%s]},' % ",".join(['{"name":"C"}'] * 8001),
        '"output_parms":[%s],' % ",".join(['{"index":1}'] * 2001),
    ],
    ids=["8001-columns", "2001-output-parms"],
)
async def test_lists_past_the_ibm_i_limits_close_the_job(extra: str) -> None:
    """IBM i allows 8,000 columns in a SELECT and 2,000 procedure parameters;
    a longer list is not held as models."""

    async def long_list(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await ws.send(_page(msg, "[]", done=True, extra=extra))

    async with _serve(long_list) as daemon:
        conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
        with pytest.raises(MapepireProtocolError):
            await asyncio.wait_for(conn.sql("SELECT"), 5)
        assert conn.closed
        await conn.close()


def _rows_of(unit: str, size: int = 2**18) -> str:
    return ",".join([unit] * max(1, size // (len(unit) + 1)))


def _members(count: int, value: str) -> str:
    return ",".join(f'"x{i}":{value}' for i in range(count))


_HEAD = '{"id":"2","success":true,"has_results":true,"is_done":true,'
_SHAPES = {
    "columns tiny": _HEAD
    + '"data":[],"metadata":{"columns":[%s]}}' % _rows_of('{"name":""}'),
    "columns 4 extras": _HEAD
    + '"data":[],"metadata":{"columns":[%s]}}'
    % _rows_of('{"name":"","a":0,"b":0,"c":0,"d":0}'),
    "columns 87 extras": _HEAD
    + '"data":[],"metadata":{"columns":[%s]}}'
    % _rows_of('{"name":"",%s}' % _members(86, '"ab"')),
    "columns 343 extras": _HEAD
    + '"data":[],"metadata":{"columns":[%s]}}'
    % _rows_of('{"name":"",%s}' % _members(342, '"ab"')),
    "metadata extras": _HEAD
    + '"data":[],"metadata":{%s,"columns":[]}}' % _members(2**18 // 8, "0"),
    "output_parms nested": _HEAD
    + '"data":[],"output_parms":[%s]}' % _rows_of('{"":{}}'),
    "output_parms empty": _HEAD + '"data":[],"output_parms":[%s]}' % _rows_of("{}"),
    "output_parms 43 members": _HEAD
    + '"data":[],"output_parms":[%s]}' % _rows_of("{%s}" % _members(43, '"ab"')),
    "rows nested": _HEAD + '"data":[%s]}' % _rows_of('{"":{}}'),
    "rows 43 members": _HEAD + '"data":[%s]}' % _rows_of("{%s}" % _members(43, '"ab"')),
    "rows dict chains": _HEAD
    + '"data":[%s]}' % _rows_of('{"":' * 195 + "0" + "}" * 195),
    "rows list chains": _HEAD + '"data":[%s]}' % _rows_of("[" * 196 + "]" * 196),
    "rows floats": _HEAD + '"data":[%s]}' % _rows_of("1.5"),
    "rows 4000-digit ints": _HEAD + '"data":[%s]}' % _rows_of("7" * 4000),
    "reply extras": _HEAD + '%s,"data":[]}' % _members(2**18 // 8, "{}"),
    "string ascii": _HEAD + '"data":["%s"]}' % ("x" * 2**18),
    "string latin-1": _HEAD + '"data":["%s"]}' % ("é" * 2**17),
    "string and an emoji": _HEAD + '"data":["%s\U0001f600"]}' % ("x" * 2**18),
    "string and an escaped emoji": _HEAD
    + '"data":["%s\\ud83d\\ude00"]}' % ("x" * 2**18),
}


@pytest.mark.parametrize("shape", list(_SHAPES))
def test_the_estimate_covers_what_parsing_takes(shape: str) -> None:
    """The weights in _parsed_bound, without the per-frame constant, cover the
    peak memory of parsing and validating every reply shape found: the worst
    is column metadata (each entry a ColumnMetaData model), and objects whose
    member count just grew their hash table."""
    raw = _SHAPES[shape].encode()
    bound = connection_mod._parsed_bound(raw)  # type: ignore[attr-defined]
    gc.collect()
    tracemalloc.start()
    try:
        try:
            msg = connection_mod._loads(raw)
            connection_mod.QueryResult.model_validate(msg)
        except ValidationError:
            pass  # past an IBM i list limit: refused, after the work was done
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert bound - connection_mod._FRAME_OVERHEAD >= peak  # type: ignore[attr-defined]


# ---------------------------------------------------------------------
# F14  a rejected sign-on
# ---------------------------------------------------------------------

# What mapepire-server sends for every rejected sign-on (wrong password;
# unknown, disabled or expired profile): it wraps JT400's exception in
# SystemConnection.reconnect, which drops the SQLSTATE (08004) and SQLCODE.
REJECTED = {
    "success": False,
    "error": "java.sql.SQLException: The application server rejected the "
    "connection. (Password is incorrect.)",
    "sql_state": None,
    "sql_rc": 0,
}


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (REJECTED, MapepireAuthError),
        (
            # The daemon cannot reach the IBM i: not the credentials.
            {
                **REJECTED,
                "error": "java.sql.SQLException: The application requester "
                "cannot establish the connection. (Connection refused)",
            },
            MapepireConnectionError,
        ),
        (
            # The known limit: a Toolbox with translated messages is not
            # recognised (docs/auth/connections.md).
            {
                **REJECTED,
                "error": "java.sql.SQLException: Der Anwendungsserver hat die "
                "Verbindung abgelehnt. (Kennwort ist nicht korrekt.)",
            },
            MapepireConnectionError,
        ),
    ],
    ids=["rejected", "unreachable", "translated"],
)
async def test_a_rejected_sign_on_is_an_auth_error(
    reply: dict[str, Any], error: type[Exception]
) -> None:
    async with _serve(connect_reply=reply) as daemon:
        with pytest.raises(error) as info:
            await asyncio.wait_for(
                MapepireConnection(_server(daemon), lookup_as="test").connect(), 5
            )
        assert (type(info.value) is MapepireAuthError) == (error is MapepireAuthError)
        await _settle()
        assert daemon.open_sockets == 0


async def test_the_pool_backs_off_after_a_rejected_sign_on() -> None:
    """Every rejected sign-on counts toward the profile's QMAXSIGN: after
    one, the pool does not sign on again until its back-off ends."""
    async with _serve(connect_reply=REJECTED) as daemon:
        pool = MapepirePool(_server(daemon), max_size=2, lookup_as="test")
        for _ in range(2):
            with pytest.raises(MapepireAuthError):
                await asyncio.wait_for(pool.execute("SELECT 1"), 5)
        await pool.close()
        assert sum(1 for r in daemon.requests if r["type"] == "connect") == 1


async def test_a_job_that_read_a_large_frame_is_not_kept_idle() -> None:
    """websockets keeps the buffer of a job's largest frame while its socket
    is open, and pooled jobs stay open up to the idle timeout (or for good,
    for ``min_idle``). A job that read a frame over 1 MiB is closed, not
    pooled; small replies keep pooling."""
    big = "x" * (2 * 2**20)

    async def sized(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql" and msg["sql"] == "BIG":
            await ws.send(_page(msg, '[{"A":"%s"}]' % big, done=True))
        else:
            await _rows(ws, msg)

    async with _serve(sized) as daemon:
        pool = MapepirePool(_server(daemon), max_size=1, min_idle=1, lookup_as="test")
        await pool.execute("SMALL")
        await pool.execute("SMALL")
        assert (pool.size, pool.idle) == (1, 1)  # small replies keep pooling
        result = await pool.execute(
            "BIG", max_result_bytes=connection_mod.MAX_RESULT_BYTES
        )
        assert len(result.data[0]["A"]) == len(big)
        del result
        await _settle()
        assert (pool.size, pool.idle) == (0, 0)
        assert daemon.open_sockets == 0  # its socket, and buffer, are gone
        await pool.execute("SMALL")  # the next call opens a new job
        assert sum(1 for r in daemon.requests if r["type"] == "connect") == 2
        await pool.close()


async def test_rows_a_caller_copies_never_borrow() -> None:
    """Review R1: ``ConnectionsService.query`` copies each row and drops the
    result, so its rows outlive any hold. Its callers (manifest checks,
    authority checks) want one-row answers, so the pool gives a call only the
    free allowance unless the caller asks for more and keeps the result."""
    rows = json.dumps(
        [{"NAME_TYPE": "TABLE", "SCHEMA": "S" * 12_000, "NAME": "T"}] * 1_000
    )

    async def big(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] in ("sql", "prepare_sql_execute"):
            await ws.send(_page(msg, rows, done=True))
        else:
            await _rows(ws, msg)

    async with _serve(big) as daemon:
        target = ConnectionTarget(
            connection_id=UUID(int=7),
            name="mallory@dev",
            user="MALLORY",
            system_name="DEV",
            server=_server(daemon),
            jdbc_options={"access": "read call"},
            access="read call",
            pool_key=f"conn:{UUID(int=7)}:v1",
            owner="test",
        )
        service = ConnectionsService()
        gc.collect()
        tracemalloc.start()
        try:
            results = await asyncio.gather(
                *(service.query(target, "SELECT", ["x"]) for _ in range(10)),
                return_exceptions=True,
            )
            gc.collect()
            live = tracemalloc.get_traced_memory()[0]
        finally:
            tracemalloc.stop()
            await close_pool(target.pool_key)
        names = {type(r).__name__ for r in results}
        assert names == {"MapepireResultTooLarge"}
        assert live < 10 * 2**20  # before: about 140 MiB, the budget at 0


# Review R2: a daemon's error text is kept outside any budget: in exceptions,
# error envelopes, and a pool's record of a failed open.
HUGE_TEXT = "E" * (6 * 2**20)
TEXT_LIMIT = 8 * 1024  # mapepire.connection.MAX_REPLY_TEXT


async def test_a_long_error_reply_is_cut_short() -> None:
    async def failing(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await ws.send(
            json.dumps(
                {
                    "id": msg["id"],
                    "success": False,
                    "error": HUGE_TEXT,
                    "sql_state": "S" * (6 * 2**20),
                    "sql_rc": -204,
                }
            )
        )

    async with _serve(failing) as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            with pytest.raises(MapepireQueryError) as info:
                await asyncio.wait_for(conn.sql("SELECT 1"), 5)
    exc = info.value
    assert len(str(exc)) <= TEXT_LIMIT + 32
    assert str(exc).endswith("[truncated]")
    assert exc.sql_state is None  # not a five-character SQLSTATE
    assert exc.sql_rc == -204
    assert not exc.response  # the reply itself is not kept


@pytest.mark.parametrize(
    "connect_reply",
    [
        {"success": False, "error": HUGE_TEXT},
        # A reply that does not parse: the job name is not text.
        {"success": True, "job": 5, "x": HUGE_TEXT},
    ],
    ids=["error-reply", "unparsable-reply"],
)
async def test_a_pool_keeps_a_short_record_of_a_failed_open(
    connect_reply: dict[str, Any],
) -> None:
    """The pool keeps its last sign-on failure for as long as it lives, so
    the record holds the capped text only: no traceback or chained error
    that still reaches the daemon's reply."""
    async with _serve(connect_reply=connect_reply) as daemon:
        pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
        tracemalloc.start()
        try:
            base = tracemalloc.get_traced_memory()[0]
            with pytest.raises(MapepireConnectionError) as info:
                await asyncio.wait_for(pool.execute("SELECT 1"), 5)
            assert len(str(info.value)) < 2 * TEXT_LIMIT
            del info  # the caller is done with its error
            gc.collect()
            kept = tracemalloc.get_traced_memory()[0] - base
        finally:
            tracemalloc.stop()
        for record in (pool._open_error, pool._probe_error):  # type: ignore[attr-defined]
            assert record is not None
            assert len(str(record)) < 2 * TEXT_LIMIT
        assert kept < 2**20, f"the pool keeps {kept / 2**20:.1f} MiB"
        await pool.close()


async def test_a_long_job_name_is_cut_short() -> None:
    reply = {"success": True, "job": "J" * 2**20}
    async with _serve(connect_reply=reply) as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            assert conn.job is not None
            assert len(conn.job) <= TEXT_LIMIT + 32


# Review R3: a connection stores what sign-on reads, so each field is held to
# what its IBM i column allows (QSYS2.SYSCOLUMNS2 on 7.4).
@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("SYSTEM_NAME", "S" * 256),  # HOST_NAME is VARCHAR(255)
        ("USER_NAME", "U" * 11),  # a profile name is at most 10
        ("GROUP_PROFILE", "G" * 11),
        ("RELEASE", "7." + "4" * 512),  # OS_VERSION and OS_RELEASE: 256 each
        ("SYSTEM_NAME", ["not", "text"]),
    ],
    ids=["system-name", "user", "group", "release", "not-text"],
)
async def test_sign_on_refuses_a_field_longer_than_ibm_i_allows(
    column: str, value: Any
) -> None:
    async def row(ws: ServerConnection, msg: dict[str, Any]) -> None:
        await _reply(
            ws,
            msg,
            has_results=True,
            data=[{**SIGN_ON_ROW, column: value}],
            is_done=True,
        )

    async with _serve(row) as daemon:
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))


def test_sign_on_takes_fields_as_long_as_ibm_i_allows() -> None:
    info = signon.parse_sign_on(
        {
            "SYSTEM_NAME": "S" * 255,
            "USER_NAME": "U" * 10,
            "GROUP_PROFILE": "G" * 10,
            "RELEASE": "7" * 256 + "." + "4" * 256,
        }
    )
    assert (len(info.system_name), len(info.user), len(info.release or "")) == (
        255,
        10,
        513,
    )


# Review R4: each person's results draw on their own share, so one member
# filling theirs never gets another person's ordinary query refused.


async def _as(person: str, call: Awaitable[Any]) -> Any:
    owner = getattr(connection_mod, "RESULT_OWNER", None)
    token = owner.set(person) if owner is not None else None
    try:
        return await call
    finally:
        if token is not None:
            owner.reset(token)  # type: ignore[union-attr]


def _cheap_page(msg: dict[str, Any], estimate: int) -> str:
    """One row of empty lists: about 1.2 KB of estimate per 3 wire bytes."""
    lists = ",".join(["[]"] * (estimate // (1024 + 128 + 6)))
    return _page(msg, "[[%s]]" % lists, done=False)


# 100 rows of 81 columns, as SELECT * FROM QSYS2.USER_INFO returns them:
# about 0.25 MiB on the wire, estimated at about 2.7 MiB.
USER_INFO_100 = json.dumps(
    [{f"COLUMN_{i:02d}": f"VALUE {i:02d} OF A ROW" for i in range(81)}] * 100
)


async def test_one_persons_results_never_refuse_anothers_ordinary_query() -> None:
    """The review's squat: nine of Mallory's calls hold pages sized to fill
    the whole budget (1.2 MiB on the wire). Alice's 100-row USER_INFO page
    still runs, and Mallory's calls past her own share are told to wait."""
    hold = asyncio.Event()
    page = (
        connection_mod.RESULT_BUDGET_BYTES // 9
        + connection_mod.RESULT_ALLOWANCE_BYTES
        - 16 * 1024
    )

    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql" and msg["sql"] == "ATTACK":
            await ws.send(_cheap_page(msg, page))
        elif msg["type"] == "sql":
            await ws.send(_page(msg, USER_INFO_100, done=True))
        elif msg["type"] == "sqlmore":
            await hold.wait()
            await _reply(ws, msg, has_results=True, data=[[1]], is_done=True)
        else:
            await _rows(ws, msg)

    async with _serve(script) as daemon:
        try:
            await _squat(daemon, hold)
        finally:
            hold.set()  # the daemon's handlers end, so the server can close


async def _squat(daemon: Daemon, hold: asyncio.Event) -> None:
    conns = [
        await MapepireConnection(_server(daemon), lookup_as="test").connect()
        for _ in range(10)
    ]
    attacks = [
        asyncio.create_task(_as("mallory", c.query_all("ATTACK", max_rows=1001)))
        for c in conns[:9]
    ]
    sent = lambda: sum(1 for r in daemon.requests if r["type"] == "sqlmore")  # noqa: E731
    await _until(lambda: sent() + sum(t.done() for t in attacks) >= 9)
    victim = await _as(
        "alice", conns[9].query_all("SELECT * FROM QSYS2.USER_INFO", max_rows=101)
    )
    assert len(victim.data) == 100
    del victim
    hold.set()
    outcomes = await asyncio.gather(*attacks, return_exceptions=True)
    refused = [o for o in outcomes if isinstance(o, MapepireQueryError)]
    assert refused
    assert all(o.busy and "your other queries" in str(o) for o in refused)  # type: ignore[attr-defined]
    del outcomes
    attacks.clear()  # finished tasks keep their results, and holds
    await asyncio.sleep(0)
    assert _held() == 0
    for conn in conns:
        await conn.close()


async def test_the_whole_budget_still_backs_every_share(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Shares are drawn from the process's budget, which stays a backstop."""
    monkeypatch.setattr(connection_mod, "RESULT_BUDGET_BYTES", 100 * 2**20)
    hold = asyncio.Event()

    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql" and msg["sql"] == "SMALL":
            await _rows(ws, msg)
        elif msg["type"] == "sql":
            await ws.send(_page(msg, WIDE_ROW, done=False))
        elif msg["type"] == "sqlmore":
            await hold.wait()
            await _reply(ws, msg, has_results=True, data=[[1]], is_done=True)
        else:
            await _rows(ws, msg)

    async with _serve(script) as daemon:
        try:
            await _backstop(daemon, hold)
        finally:
            hold.set()


async def _backstop(daemon: Daemon, hold: asyncio.Event) -> None:
    conns = [
        await MapepireConnection(_server(daemon), lookup_as="test").connect()
        for _ in range(4)
    ]
    held = [
        asyncio.create_task(_as(p, c.query_all("WIDE", max_rows=1001)))
        for p, c in (("mallory", conns[0]), ("eve", conns[1]))
    ]
    await _until(lambda: _held() > 70 * 2**20)
    with pytest.raises(MapepireQueryError, match="too many large results") as info:
        await _as("bob", conns[2].query_all("WIDE", max_rows=1001))
    assert info.value.busy  # type: ignore[attr-defined]
    assert (await _as("bob", conns[3].query_all("SMALL"))).data == [SIGN_ON_ROW]
    hold.set()
    await asyncio.gather(*held)
    del held
    await asyncio.sleep(0)
    assert _held() == 0
    for conn in conns:
        await conn.close()


async def test_runs_no_person_owns_share_one_share_and_are_told_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Third review T2: calls with no owner (``None``) draw on one share. The
    refusal says that share is full, not "your other queries"; a person's
    query still runs from their own share."""
    monkeypatch.setattr(connection_mod, "RESULT_SHARE_BYTES", 50 * 2**20)
    hold = asyncio.Event()

    async def script(ws: ServerConnection, msg: dict[str, Any]) -> None:
        if msg["type"] == "sql":
            await ws.send(_page(msg, WIDE_ROW, done=False))
        elif msg["type"] == "sqlmore":
            await hold.wait()
            await _reply(ws, msg, has_results=True, data=[[1]], is_done=True)
        else:
            await _rows(ws, msg)

    async with _serve(script) as daemon:
        try:
            await _unowned(daemon, hold)
        finally:
            hold.set()


async def _unowned(daemon: Daemon, hold: asyncio.Event) -> None:
    conns = [
        await MapepireConnection(_server(daemon), lookup_as="test").connect()
        for _ in range(3)
    ]
    unowned = asyncio.create_task(conns[0].query_all("WIDE", max_rows=1001))
    await _until(lambda: _held() > 30 * 2**20)
    with pytest.raises(MapepireQueryError, match="runs that no person owns") as info:
        await conns[1].query_all("WIDE", max_rows=1001)
    assert info.value.busy  # type: ignore[attr-defined]
    assert "your other queries" not in str(info.value)
    alice = asyncio.create_task(_as("alice", conns[2].query_all("WIDE", max_rows=1001)))
    await _until(lambda: _held() > 60 * 2**20)
    hold.set()
    results = await asyncio.gather(unowned, alice)
    assert [len(r.data) for r in results] == [2, 2]
    del results, unowned, alice
    await asyncio.sleep(0)
    assert _held() == 0
    for conn in conns:
        await conn.close()


async def test_a_result_over_the_cap_is_not_told_to_wait(parsed: list[Any]) -> None:
    async def columns(ws: ServerConnection, msg: dict[str, Any]) -> None:
        meta = '"metadata":{"columns":[%s]},' % COLUMNS_1MIB
        await ws.send(_page(msg, "[]", done=True, extra=meta))

    async with _serve(columns) as daemon:
        async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
            with pytest.raises(MapepireQueryError, match="too large") as info:
                await asyncio.wait_for(conn.sql("SELECT"), 5)
    assert not info.value.busy  # type: ignore[attr-defined]
