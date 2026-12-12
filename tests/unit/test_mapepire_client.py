"""Tests for the in-process Mapepire client (``mapepire/``).

A fake daemon speaking the wire protocol runs on a loopback ``ws://`` socket,
so framing, correlation, paging, error mapping, and pooling are exercised
end-to-end without an IBM i. ``asyncio_mode = "auto"`` drives the ``async
def`` tests and the async fixture.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import ssl
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve

from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnection,
    MapepireConnectionError,
    MapepirePool,
    MapepireQueryError,
    MapepireTimeoutError,
    close_all_pools,
    close_pool,
    get_pool,
    pool_stats,
    start_sweeper,
)
from mapepire.connection import jdbc_props

# ---------------------------------------------------------------------
# §A  fake daemon
# ---------------------------------------------------------------------


@dataclass
class FakeDaemon:
    """Speaks just enough of PROTOCOL.md to drive the client.

    Statement conventions: ``ROWS n`` returns n rows (paged by ``rows``),
    ``FAIL`` answers ``success: false``, ``FAILMORE n`` fails on the second
    ``sqlmore``, ``OVERSHOOT n`` ignores the page size, ``NODONE`` omits
    ``is_done``, ``OUTPARMS`` carries ``output_parms``, ``SLEEP s`` delays the
    reply, ``DROP`` closes the socket without replying. ``reject_upgrade``
    answers the handshake with 401; ``hang_connect`` never answers ``connect``;
    ``reject_connect`` fails ``connect`` the way JT400 reports a bad password.
    ``fail_ping`` answers ``ping`` with ``success: false``; ``ping_delay`` and
    ``sql_delay`` hold the reply for that many seconds.
    """

    connections: int = 0
    port: int = 0
    reject_upgrade: bool = False
    hang_connect: bool = False
    reject_connect: bool = False
    fail_ping: bool = False
    ping_delay: float = 0.0
    sql_delay: float = 0.0
    auth_headers: list[str] = field(default_factory=list)
    closed_cursors: list[str] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)

    def process_request(self, ws: ServerConnection, request: Any) -> Any:
        if self.reject_upgrade:
            return ws.respond(HTTPStatus.UNAUTHORIZED, "bad credentials\n")
        return None

    async def handler(self, ws: ServerConnection) -> None:
        self.connections += 1
        self.auth_headers.append(
            ws.request.headers.get("Authorization", "") if ws.request else ""
        )
        job = f"{self.connections}/QUSER/QZDASOINIT"
        cursors: dict[str, list[dict[str, Any]]] = {}
        fail_more: set[str] = set()

        async def reply(rid: str, **fields: Any) -> None:
            await ws.send(
                json.dumps({"id": rid, "success": True, "execution_time": 1, **fields})
            )

        async def fail(rid: str) -> None:
            await ws.send(
                json.dumps(
                    {
                        "id": rid,
                        "success": False,
                        "error": "boom",
                        "sql_rc": -204,
                        "sql_state": "42704",
                        "execution_time": 1,
                    }
                )
            )

        async for raw in ws:
            msg = json.loads(raw)
            self.requests.append(msg)
            rid, kind = msg["id"], msg["type"]
            if kind == "connect":
                if self.hang_connect:
                    continue
                if self.reject_connect:
                    await ws.send(
                        json.dumps(
                            {
                                "id": rid,
                                "success": False,
                                "error": "java.sql.SQLNonTransientConnectionException: "
                                "The application server rejected the connection. "
                                "(Password is incorrect.:ALICE)",
                                "execution_time": 1,
                            }
                        )
                    )
                    continue
                await reply(rid, job=job)
            elif kind in ("sql", "prepare_sql_execute"):
                sql = msg["sql"]
                if self.sql_delay:
                    await asyncio.sleep(self.sql_delay)
                if sql.startswith("SLEEP"):
                    await asyncio.sleep(float(sql.split()[1]))
                    await reply(rid, data=[], is_done=True)
                elif sql.split()[0] == "FAIL":
                    await fail(rid)
                elif sql.startswith("DROP"):
                    await ws.close(code=1011, reason="crash")
                    return
                elif sql.startswith("NODONE"):
                    await reply(rid, has_results=True, data=[{"N": 0}])
                elif sql.startswith("OUTPARMS"):
                    await reply(
                        rid,
                        data=[],
                        is_done=True,
                        output_parms=[{"index": 1, "name": "OUT1", "value": "x"}],
                    )
                else:
                    count = (
                        int(sql.split()[-1])
                        if sql.split()[0]
                        in (
                            "ROWS",
                            "FAILMORE",
                            "OVERSHOOT",
                        )
                        else 3
                    )
                    if sql.startswith("FAILMORE"):
                        fail_more.add(rid)
                    all_rows = [
                        {"N": i, "PARAMS": msg.get("parameters")} for i in range(count)
                    ]
                    page = (
                        10_000
                        if sql.startswith("OVERSHOOT")
                        else (msg.get("rows") or 1000)
                    )
                    data, cursors[rid] = all_rows[:page], all_rows[page:]
                    await reply(
                        rid,
                        has_results=True,
                        update_count=-1,
                        is_done=not cursors[rid],
                        data=data,
                        metadata={
                            "column_count": 2,
                            "job": job,
                            "columns": [
                                {"name": "N", "type": "INTEGER"},
                                {"name": "PARAMS", "type": "VARCHAR"},
                            ],
                        },
                    )
            elif kind == "sqlmore":
                cont = msg["cont_id"]
                if cont in fail_more and any(
                    r["type"] == "sqlmore" and r["cont_id"] == cont
                    for r in self.requests[:-1]
                ):
                    await fail(rid)
                    continue
                rest = cursors.get(cont, [])
                page = msg.get("rows") or 1000
                data, cursors[cont] = rest[:page], rest[page:]
                await reply(rid, data=data, is_done=not cursors[cont])
            elif kind == "sqlclose":
                self.closed_cursors.append(msg["cont_id"])
                await reply(rid)
            elif kind == "cl":
                await reply(
                    rid,
                    has_results=True,
                    data=[{"MESSAGE_ID": "CPC2191"}],
                    is_done=True,
                )
            elif kind == "ping":
                if self.ping_delay:
                    await asyncio.sleep(self.ping_delay)
                if self.fail_ping:
                    await fail(rid)
                else:
                    await reply(rid, alive=True, db_alive=True)
            elif kind == "exit":
                await reply(rid)
                await ws.close()
                return


@pytest.fixture
async def daemon() -> AsyncIterator[FakeDaemon]:
    fake = FakeDaemon()
    async with serve(
        fake.handler, "127.0.0.1", 0, process_request=fake.process_request
    ) as server:
        fake.port = next(iter(server.sockets)).getsockname()[1]
        yield fake


def _server(daemon: FakeDaemon) -> DaemonServer:
    return DaemonServer(
        host="127.0.0.1", port=daemon.port, user="alice", password="s3cret", tls=False
    )


async def _until_sql_received(daemon: FakeDaemon) -> None:
    """Wait until the daemon has a statement, so it is in flight on a signed-on job.

    A pool opens its first job in the background, and on a loaded machine the
    sign-on can outlast any fixed sleep.
    """
    deadline = time.monotonic() + 10
    while not any(r["type"] == "sql" for r in daemon.requests):
        assert time.monotonic() < deadline, "the daemon never received the statement"
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------
# §B  connection
# ---------------------------------------------------------------------


async def test_connect_sends_basic_auth_then_connect_and_exit(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        assert conn.job == "1/QUSER/QZDASOINIT"
    assert daemon.auth_headers == [
        "Basic " + base64.b64encode(b"alice:s3cret").decode()
    ]
    assert daemon.requests[0]["type"] == "connect"
    assert daemon.requests[0]["technique"] == "tcp"
    assert daemon.requests[-1]["type"] == "exit"


async def test_query_all_pages_with_sqlmore_until_done(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("ROWS 5", page_size=2)
    assert [r["N"] for r in result.data] == [0, 1, 2, 3, 4]
    assert result.is_done
    kinds = [r["type"] for r in daemon.requests]
    assert kinds.count("sql") == 1 and kinds.count("sqlmore") == 2
    assert daemon.closed_cursors == []


async def test_query_all_row_cap_closes_the_cursor(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("ROWS 10", page_size=4, max_rows=6)
    assert len(result.data) == 6
    assert not result.is_done
    assert daemon.closed_cursors == [result.id]


async def test_parameters_go_through_prepare_sql_execute(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("ROWS 1", ["A01", 7])
    sent = next(r for r in daemon.requests if r["type"] == "prepare_sql_execute")
    assert sent["parameters"] == ["A01", 7]
    assert result.data[0]["PARAMS"] == ["A01", 7]


async def test_server_failure_raises_query_error_and_keeps_connection(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        with pytest.raises(MapepireQueryError) as info:
            await conn.sql("FAIL")
        assert info.value.sql_rc == -204
        assert info.value.sql_state == "42704"
        assert (await conn.ping()).db_alive is True


async def test_timeout_raises_and_late_reply_is_dropped(daemon: FakeDaemon) -> None:
    async with MapepireConnection(
        _server(daemon), request_timeout=0.1, lookup_as="test"
    ) as conn:
        with pytest.raises(MapepireTimeoutError):
            await conn.sql("SLEEP 0.3")
        await asyncio.sleep(0.4)  # the late reply arrives and is discarded
        result = await conn.sql("ROWS 1")
        assert len(result.data) == 1


async def test_socket_drop_fails_the_request_and_marks_closed(
    daemon: FakeDaemon,
) -> None:
    conn = await MapepireConnection(_server(daemon), lookup_as="test").connect()
    with pytest.raises(MapepireConnectionError):
        await conn.sql("DROP")
    assert conn.closed
    with pytest.raises(MapepireConnectionError):
        await conn.sql("ROWS 1")
    await conn.close()


async def test_cl_returns_job_log_rows(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.cl("DSPLIBL")
    assert result.data == [{"MESSAGE_ID": "CPC2191"}]
    assert daemon.requests[1] == {"id": "2", "type": "cl", "cmd": "DSPLIBL"}


async def test_rejected_upgrade_is_an_auth_error(daemon: FakeDaemon) -> None:
    daemon.reject_upgrade = True
    with pytest.raises(MapepireAuthError, match="rejected the credentials"):
        await MapepireConnection(_server(daemon), lookup_as="test").connect()


async def test_rejected_connect_message_is_an_auth_error(daemon: FakeDaemon) -> None:
    daemon.reject_connect = True
    conn = MapepireConnection(_server(daemon), lookup_as="test")
    with pytest.raises(MapepireAuthError, match="Password is incorrect"):
        await conn.connect()
    assert conn.closed


async def test_connect_timeout_closes_socket_and_reader(daemon: FakeDaemon) -> None:
    daemon.hang_connect = True
    conn = MapepireConnection(_server(daemon), request_timeout=0.1, lookup_as="test")
    with pytest.raises(MapepireConnectionError, match="timed out"):
        await conn.connect()
    assert conn.closed
    assert conn._reader is None
    assert conn._pending == {}


async def test_cancelled_request_drops_its_pending_entry(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        task = asyncio.create_task(conn.sql("SLEEP 1"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert conn._pending == {}


async def test_mid_pagination_error_closes_cursor_and_keeps_connection(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        with pytest.raises(MapepireQueryError):
            await conn.query_all("FAILMORE 9", page_size=2)
        first_id = next(r["id"] for r in daemon.requests if r["type"] == "sql")
        assert daemon.closed_cursors == [first_id]
        assert (await conn.sql("ROWS 1")).data


async def test_overshooting_page_is_trimmed_to_max_rows(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("OVERSHOOT 8", page_size=2, max_rows=5)
    assert [r["N"] for r in result.data] == [0, 1, 2, 3, 4]
    assert not result.is_done


async def test_missing_is_done_reads_as_done(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("NODONE")
    assert result.is_done is True
    assert result.data == [{"N": 0}]
    assert not any(r["type"] == "sqlmore" for r in daemon.requests)


async def test_output_parms_are_modelled(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), lookup_as="test") as conn:
        result = await conn.query_all("OUTPARMS")
    assert result.output_parms == [{"index": 1, "name": "OUT1", "value": "x"}]


async def test_jdbc_options_ride_on_the_connect_frame(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon),
        jdbc_options={"access": "read call", "libraries": ["A", "B"]},
        lookup_as="test",
    )
    await pool.execute("ROWS 1")
    await pool.close()
    assert daemon.requests[0]["props"] == "access=read call;libraries=A,B"


def test_jdbc_props_rejects_delimiters() -> None:
    with pytest.raises(ValueError):
        jdbc_props({"access": "read;naming=system"})
    assert jdbc_props(None) is None


# ---------------------------------------------------------------------
# §C  pool
# ---------------------------------------------------------------------


async def test_pool_reuses_the_idle_connection(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=3, lookup_as="test")
    await pool.execute("ROWS 1")
    await pool.execute("ROWS 1")
    assert daemon.connections == 1
    assert (pool.size, pool.idle) == (1, 1)
    await pool.close()
    assert pool.size == 0


async def test_pool_caps_open_connections_at_max_size(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=2, lookup_as="test")
    await asyncio.gather(*(pool.execute("SLEEP 0.05") for _ in range(5)))
    assert daemon.connections == 2
    assert pool.size == 2
    await pool.close()


async def test_pool_discards_a_connection_after_timeout(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=1, request_timeout=0.1, lookup_as="test"
    )
    with pytest.raises(MapepireTimeoutError):
        await pool.execute("SLEEP 0.3")
    assert pool.size == 0
    result = await pool.execute("ROWS 1")
    assert len(result.data) == 1
    assert daemon.connections == 2
    await pool.close()


async def test_pool_replaces_a_dead_connection(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    with pytest.raises(MapepireConnectionError):
        await pool.execute("DROP")
    assert pool.size == 0
    assert (await pool.execute("ROWS 2")).data
    await pool.close()


async def test_pool_discards_a_connection_when_the_caller_is_cancelled(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    task = asyncio.create_task(pool.execute("SLEEP 1"))
    await _until_sql_received(daemon)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pool.size == 0
    assert (await pool.execute("ROWS 1")).data
    assert daemon.connections == 2
    await pool.close()


async def test_pool_acquire_times_out_when_exhausted(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    conn = await pool.acquire()
    # Shortened only now: the first acquire opens a connection, which can take
    # longer than the timeout on a busy machine.
    pool._acquire_timeout = 0.05
    with pytest.raises(MapepireTimeoutError):
        await pool.acquire()
    await pool.release(conn)
    await pool.close()


# ---------------------------------------------------------------------
# §D  lifecycle: sweeper, draining close, stats, registry
# ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
async def _clean_registry() -> AsyncIterator[None]:
    yield
    await close_all_pools()


def _backdate_idle(pool: MapepirePool, seconds: float) -> None:
    """Pretend every idle job was last used ``seconds`` ago.

    (``frozen_clock`` cannot be used here: it patches ``time.monotonic``,
    which the event loop uses for timers, so every ``await`` would hang.)
    """
    for conn in pool._idle:
        conn.last_used = time.monotonic() - seconds


async def test_sweep_closes_idle_connections_past_idle_timeout(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=2, idle_timeout=100.0, lookup_as="test"
    )
    await pool.execute("ROWS 1")
    assert (pool.size, pool.idle) == (1, 1)
    _backdate_idle(pool, 50)
    assert await pool.sweep_idle() == 0
    _backdate_idle(pool, 110)
    assert await pool.sweep_idle() == 1
    assert (pool.size, pool.idle) == (0, 0)
    assert pool.stats()["discarded_total"] == 1
    await pool.close()


async def test_close_waits_for_in_flight_then_closes(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    task = asyncio.create_task(pool.execute("SLEEP 0.2"))
    await _until_sql_received(daemon)
    assert pool.in_use == 1
    await pool.close(drain_timeout=2.0)
    assert (await task).is_done
    assert pool.size == 0
    with pytest.raises(MapepireConnectionError, match="pool is closed"):
        await pool.acquire()


async def test_stats_track_usage(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=2, request_timeout=0.1, lookup_as="test"
    )
    await pool.execute("ROWS 1")
    with pytest.raises(MapepireTimeoutError):
        await pool.execute("SLEEP 0.3")
    s = pool.stats()
    assert (s["size"], s["idle"], s["in_use"], s["waiters"]) == (0, 0, 0, 0)
    assert (s["opened_total"], s["discarded_total"], s["max_size"]) == (1, 1, 2)
    await pool.close()


async def test_registry_shares_by_key_and_closes_by_key(daemon: FakeDaemon) -> None:
    server = _server(daemon)
    a = get_pool(server, key="conn:1", lookup_as="test")
    assert get_pool(server, key="conn:1", lookup_as="test") is a
    assert get_pool(server, lookup_as="test") is not a  # default key = server identity
    await a.execute("ROWS 1")
    assert "conn:1" in pool_stats()
    assert await close_pool("conn:1") is True
    assert await close_pool("conn:1") is False
    assert a.closed
    assert (
        get_pool(server, key="conn:1", lookup_as="test") is not a
    )  # closed pools are replaced


async def test_registry_evicts_least_recently_used_idle_pool(
    daemon: FakeDaemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    from config import settings

    monkeypatch.setattr(settings.tools, "mapepire_max_pools", 2)
    server = _server(daemon)
    old = get_pool(server, key="old", lookup_as="test")
    await old.execute("ROWS 1")
    busy = get_pool(server, key="busy", lookup_as="test")
    holder = await busy.acquire()  # in use: must never be evicted
    get_pool(server, key="new", lookup_as="test")
    await asyncio.sleep(0.05)  # background close of the victim
    assert old.closed
    assert not busy.closed
    assert set(pool_stats()) == {"busy", "new"}
    await busy.release(holder)


async def test_close_all_pools_joins_an_in_flight_eviction(
    daemon: FakeDaemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shutdown racing an eviction still closes the evicted pool's jobs."""
    from config import settings

    monkeypatch.setattr(settings.tools, "mapepire_max_pools", 1)
    server = _server(daemon)
    old = get_pool(server, key="old", lookup_as="test")
    await old.execute("ROWS 1")
    victim_conn = next(iter(old._all))
    get_pool(
        server, key="new", lookup_as="test"
    )  # evicts "old": close scheduled, not awaited
    assert not victim_conn.closed
    await close_all_pools()
    assert old.closed and victim_conn.closed


async def test_sweeper_task_runs_sweep_idle_pools(daemon: FakeDaemon) -> None:
    pool = get_pool(
        _server(daemon), key="swept", idle_timeout=10.0, min_idle=0, lookup_as="test"
    )
    await pool.execute("ROWS 1")
    _backdate_idle(pool, 11)
    task = start_sweeper(interval=0.05)
    try:
        for _ in range(40):
            await asyncio.sleep(0.02)
            if pool.size == 0:
                break
        assert pool.size == 0
    finally:
        task.cancel()


async def test_pool_hands_out_the_most_recently_released_job(
    daemon: FakeDaemon,
) -> None:
    """LIFO checkout keeps one job hot for sequential traffic."""
    pool = MapepirePool(_server(daemon), max_size=2, lookup_as="test")
    a = await pool.acquire()
    b = await pool.acquire()
    await pool.release(a)
    await pool.release(b)
    assert await pool.acquire() is b
    await pool.release(b)
    await pool.close()


async def test_sweep_keeps_min_idle_jobs_open(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=3, idle_timeout=10.0, min_idle=1, lookup_as="test"
    )
    await asyncio.gather(*(pool.execute("SLEEP 0.05") for _ in range(3)))
    assert pool.idle == 3
    _backdate_idle(pool, 11)
    assert await pool.sweep_idle() == 2
    assert (pool.size, pool.idle) == (1, 1)
    # The survivor is the most recently used one (right end of the deque).
    await pool.close()


async def test_warm_opens_min_idle_jobs_and_parks_them(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=4, min_idle=2, lookup_as="test")
    assert await pool.warm() == 2
    assert (pool.size, pool.idle, pool.in_use) == (2, 2, 0)
    assert daemon.connections == 2
    assert await pool.warm() == 0  # already at min_idle
    assert await pool.warm(3) == 1  # explicit count tops up to 3 with a NEW job
    assert (pool.size, pool.idle, daemon.connections) == (3, 3, 3)
    await pool.close()


async def test_registry_default_pool_gets_min_idle_from_settings(
    daemon: FakeDaemon,
) -> None:
    pool = get_pool(_server(daemon), key="defaults", lookup_as="test")
    assert pool.stats()["min_idle"] == 1
    assert pool.stats()["max_size"] == 8


# ---------------------------------------------------------------------
# §E  checkout edge cases: stale-job ping, cancellation, closed pool, warm-up
# ---------------------------------------------------------------------


async def test_idle_job_is_pinged_before_reuse_and_replaced_when_dead(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=1, idle_ping_after=0.0, lookup_as="test"
    )
    await pool.execute("ROWS 1")
    daemon.fail_ping = True
    assert (await pool.execute("ROWS 1")).data
    assert daemon.connections == 2
    assert pool.stats()["discarded_total"] == 1
    assert any(r["type"] == "ping" for r in daemon.requests)
    await pool.close()


async def test_closed_idle_job_is_dropped_not_handed_out(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    await pool.execute("ROWS 1")
    await pool._idle[-1].close()
    assert (await pool.execute("ROWS 1")).data
    assert (pool.size, daemon.connections) == (1, 2)
    await pool.close()


async def test_cancelled_ping_discards_the_idle_job(daemon: FakeDaemon) -> None:
    """A caller cancelled mid-ping must not strand the popped job outside the pool."""
    pool = MapepirePool(
        _server(daemon), max_size=1, idle_ping_after=0.0, lookup_as="test"
    )
    await pool.execute("ROWS 1")
    daemon.ping_delay = 1.0
    task = asyncio.create_task(pool.execute("ROWS 1"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (pool.size, pool.idle, pool.in_use) == (0, 0, 0)
    assert pool.stats()["discarded_total"] == 1
    daemon.ping_delay = 0.0
    assert (await pool.execute("ROWS 1")).data
    assert daemon.connections == 2
    await pool.close()


async def test_waiter_queued_before_close_does_not_open_a_job(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    holder = await pool.acquire()
    waiter = asyncio.create_task(pool.acquire())
    await asyncio.sleep(0.01)  # queued on the semaphore
    closing = asyncio.create_task(pool.close(drain_timeout=1.0))
    await asyncio.sleep(0.01)
    await pool.release(holder)
    with pytest.raises(MapepireConnectionError, match="pool is closed"):
        await waiter
    await closing
    assert daemon.connections == 1


async def test_warm_discards_a_job_whose_priming_times_out(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=2, request_timeout=0.1, lookup_as="test"
    )
    daemon.sql_delay = 0.3
    assert await pool.warm(1) == 0
    # The job may still be running the statement: it must not be parked idle.
    assert (pool.size, pool.idle, pool.in_use) == (0, 0, 0)
    assert pool.stats()["discarded_total"] == 1
    await pool.close()


async def test_cancelled_warm_up_releases_the_slot(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    daemon.sql_delay = 1.0
    task = asyncio.create_task(pool.warm(1))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (pool.size, pool.in_use) == (0, 0)
    started = time.monotonic()
    await pool.close(drain_timeout=5.0)
    assert time.monotonic() - started < 1.0  # nothing left "in use" to drain


async def test_execute_timeout_overrides_the_pool_default(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon), max_size=1, request_timeout=5.0, lookup_as="test"
    )
    with pytest.raises(MapepireTimeoutError):
        await pool.execute("SLEEP 0.3", timeout=0.1)
    assert pool.size == 0
    await pool.close()


async def test_registry_pool_gets_request_timeout_from_settings(
    daemon: FakeDaemon,
) -> None:
    pool = get_pool(_server(daemon), key="timeout-defaults", lookup_as="test")
    assert pool._request_timeout == 30.0  # MCP_TOOL_TIMEOUT_SECONDS default


async def test_job_logs_omit_the_credential_digest(
    daemon: FakeDaemon, caplog: pytest.LogCaptureFixture
) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, lookup_as="test")
    with caplog.at_level(logging.INFO, logger="mapepire.pool"):
        await pool.execute("ROWS 1")
    messages = [
        r.getMessage() for r in caplog.records if "opened job" in r.getMessage()
    ]
    assert messages and all("alice@127.0.0.1" in m and "#" not in m for m in messages)
    await pool.close()


def test_ssl_context_prefers_a_supplied_ca(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []
    monkeypatch.setattr(
        ssl.SSLContext,
        "load_verify_locations",
        lambda self, cafile=None, capath=None, cadata=None: loaded.append(cadata),
    )
    server = DaemonServer(host="h", user="u", password="p", ca="PEM")
    ctx = server.ssl_context()
    assert ctx is not None
    assert loaded == ["PEM"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    ctx = DaemonServer(
        host="h", user="u", password="p", ignore_unauthorized=True
    ).ssl_context()
    assert ctx is not None and ctx.verify_mode == ssl.CERT_NONE
