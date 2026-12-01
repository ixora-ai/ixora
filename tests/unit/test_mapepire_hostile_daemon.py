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
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import anyio
import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

import connections.signon as signon
from connections.service import ConnectionsService, SignOnFailed
from mapepire import (
    DaemonServer,
    MapepireConnection,
    MapepireConnectionError,
    MapepirePool,
    MapepireProtocolError,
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
    return await asyncio.wait_for(
        anyio.to_thread.run_sync(
            ConnectionsService._sign_on, server, {}, abandon_on_cancel=True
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
        conn = await MapepireConnection(_server(daemon)).connect()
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
        conn = await MapepireConnection(_server(daemon)).connect()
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
            await asyncio.wait_for(signon.sign_on(_server(daemon), {}), 5)
        with pytest.raises(SignOnFailed):
            await _sign_on_from_a_request_thread(_server(daemon))
        await _settle()
        assert daemon.open_sockets == 0


# ---------------------------------------------------------------------
# F21  a reply that does not parse
# ---------------------------------------------------------------------

# Passes request() (the id matches, success is true) and fails ConnectResponse:
# pydantic does not coerce an int to a str.
BAD_CONNECT = {"success": True, "job": 5}


async def test_a_connect_reply_that_does_not_parse_closes_the_socket() -> None:
    async with _serve(connect_reply=BAD_CONNECT) as daemon:
        conn = MapepireConnection(_server(daemon))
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
        pool = MapepirePool(_server(daemon), max_size=2, acquire_timeout=2.0)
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
        conn = await MapepireConnection(_server(daemon)).connect()
        with pytest.raises(MapepireProtocolError):
            await asyncio.wait_for(call(conn), 5)
        assert conn.closed
        await _settle()
        assert daemon.open_sockets == 0


async def test_a_pooled_call_whose_reply_does_not_parse_fails_as_a_mapepire_error() -> (
    None
):
    async with _serve(_malformed) as daemon:
        pool = MapepirePool(_server(daemon), max_size=1)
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
