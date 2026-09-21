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
    parse_jdbc_options,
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
    """

    connections: int = 0
    port: int = 0
    reject_upgrade: bool = False
    hang_connect: bool = False
    reject_connect: bool = False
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


# ---------------------------------------------------------------------
# §B  connection
# ---------------------------------------------------------------------


async def test_connect_sends_basic_auth_then_connect_and_exit(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        assert conn.job == "1/QUSER/QZDASOINIT"
    assert daemon.auth_headers == [
        "Basic " + base64.b64encode(b"alice:s3cret").decode()
    ]
    assert daemon.requests[0]["type"] == "connect"
    assert daemon.requests[0]["technique"] == "tcp"
    assert daemon.requests[-1]["type"] == "exit"


async def test_query_all_pages_with_sqlmore_until_done(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("ROWS 5", page_size=2)
    assert [r["N"] for r in result.data] == [0, 1, 2, 3, 4]
    assert result.is_done
    kinds = [r["type"] for r in daemon.requests]
    assert kinds.count("sql") == 1 and kinds.count("sqlmore") == 2
    assert daemon.closed_cursors == []


async def test_query_all_row_cap_closes_the_cursor(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("ROWS 10", page_size=4, max_rows=6)
    assert len(result.data) == 6
    assert not result.is_done
    assert daemon.closed_cursors == [result.id]


async def test_parameters_go_through_prepare_sql_execute(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("ROWS 1", ["A01", 7])
    sent = next(r for r in daemon.requests if r["type"] == "prepare_sql_execute")
    assert sent["parameters"] == ["A01", 7]
    assert result.data[0]["PARAMS"] == ["A01", 7]


async def test_server_failure_raises_query_error_and_keeps_connection(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        with pytest.raises(MapepireQueryError) as info:
            await conn.sql("FAIL")
        assert info.value.sql_rc == -204
        assert info.value.sql_state == "42704"
        assert (await conn.ping()).db_alive is True


async def test_timeout_raises_and_late_reply_is_dropped(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon), request_timeout=0.1) as conn:
        with pytest.raises(MapepireTimeoutError):
            await conn.sql("SLEEP 0.3")
        await asyncio.sleep(0.4)  # the late reply arrives and is discarded
        result = await conn.sql("ROWS 1")
        assert len(result.data) == 1


async def test_socket_drop_fails_the_request_and_marks_closed(
    daemon: FakeDaemon,
) -> None:
    conn = await MapepireConnection(_server(daemon)).connect()
    with pytest.raises(MapepireConnectionError):
        await conn.sql("DROP")
    assert conn.closed
    with pytest.raises(MapepireConnectionError):
        await conn.sql("ROWS 1")
    await conn.close()


async def test_cl_returns_job_log_rows(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.cl("DSPLIBL")
    assert result.data == [{"MESSAGE_ID": "CPC2191"}]
    assert daemon.requests[1] == {"id": "2", "type": "cl", "cmd": "DSPLIBL"}


async def test_rejected_upgrade_is_an_auth_error(daemon: FakeDaemon) -> None:
    daemon.reject_upgrade = True
    with pytest.raises(MapepireAuthError, match="rejected the credentials"):
        await MapepireConnection(_server(daemon)).connect()


async def test_rejected_connect_message_is_an_auth_error(daemon: FakeDaemon) -> None:
    daemon.reject_connect = True
    conn = MapepireConnection(_server(daemon))
    with pytest.raises(MapepireAuthError, match="Password is incorrect"):
        await conn.connect()
    assert conn.closed


async def test_connect_timeout_closes_socket_and_reader(daemon: FakeDaemon) -> None:
    daemon.hang_connect = True
    conn = MapepireConnection(_server(daemon), request_timeout=0.1)
    with pytest.raises(MapepireConnectionError, match="timed out"):
        await conn.connect()
    assert conn.closed
    assert conn._reader is None
    assert conn._pending == {}


async def test_cancelled_request_drops_its_pending_entry(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        task = asyncio.create_task(conn.sql("SLEEP 1"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert conn._pending == {}


async def test_mid_pagination_error_closes_cursor_and_keeps_connection(
    daemon: FakeDaemon,
) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        with pytest.raises(MapepireQueryError):
            await conn.query_all("FAILMORE 9", page_size=2)
        first_id = next(r["id"] for r in daemon.requests if r["type"] == "sql")
        assert daemon.closed_cursors == [first_id]
        assert (await conn.sql("ROWS 1")).data


async def test_overshooting_page_is_trimmed_to_max_rows(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("OVERSHOOT 8", page_size=2, max_rows=5)
    assert [r["N"] for r in result.data] == [0, 1, 2, 3, 4]
    assert not result.is_done


async def test_missing_is_done_reads_as_done(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("NODONE")
    assert result.is_done is True
    assert result.data == [{"N": 0}]
    assert not any(r["type"] == "sqlmore" for r in daemon.requests)


async def test_output_parms_are_modelled(daemon: FakeDaemon) -> None:
    async with MapepireConnection(_server(daemon)) as conn:
        result = await conn.query_all("OUTPARMS")
    assert result.output_parms == [{"index": 1, "name": "OUT1", "value": "x"}]


async def test_jdbc_options_ride_on_the_connect_frame(daemon: FakeDaemon) -> None:
    pool = MapepirePool(
        _server(daemon), jdbc_options={"access": "read call", "libraries": ["A", "B"]}
    )
    await pool.execute("ROWS 1")
    await pool.close()
    assert daemon.requests[0]["props"] == "access=read call;libraries=A,B"


def test_jdbc_props_rejects_delimiters() -> None:
    with pytest.raises(ValueError):
        jdbc_props({"access": "read;naming=system"})
    assert jdbc_props(None) is None


def test_parse_jdbc_options_matches_the_server_parser() -> None:
    assert parse_jdbc_options(" access = read call ;; naming=system; bogus ; =x") == {
        "access": "read call",
        "naming": "system",
    }
    assert parse_jdbc_options(None) == {}


# ---------------------------------------------------------------------
# §C  pool
# ---------------------------------------------------------------------


async def test_pool_reuses_the_idle_connection(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=3)
    await pool.execute("ROWS 1")
    await pool.execute("ROWS 1")
    assert daemon.connections == 1
    assert (pool.size, pool.idle) == (1, 1)
    await pool.close()
    assert pool.size == 0


async def test_pool_caps_open_connections_at_max_size(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=2)
    await asyncio.gather(*(pool.execute("SLEEP 0.05") for _ in range(5)))
    assert daemon.connections == 2
    assert pool.size == 2
    await pool.close()


async def test_pool_discards_a_connection_after_timeout(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, request_timeout=0.1)
    with pytest.raises(MapepireTimeoutError):
        await pool.execute("SLEEP 0.3")
    assert pool.size == 0
    result = await pool.execute("ROWS 1")
    assert len(result.data) == 1
    assert daemon.connections == 2
    await pool.close()


async def test_pool_replaces_a_dead_connection(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1)
    with pytest.raises(MapepireConnectionError):
        await pool.execute("DROP")
    assert pool.size == 0
    assert (await pool.execute("ROWS 2")).data
    await pool.close()


async def test_pool_discards_a_connection_when_the_caller_is_cancelled(
    daemon: FakeDaemon,
) -> None:
    pool = MapepirePool(_server(daemon), max_size=1)
    task = asyncio.create_task(pool.execute("SLEEP 1"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pool.size == 0
    assert (await pool.execute("ROWS 1")).data
    assert daemon.connections == 2
    await pool.close()


async def test_pool_acquire_times_out_when_exhausted(daemon: FakeDaemon) -> None:
    pool = MapepirePool(_server(daemon), max_size=1, acquire_timeout=0.05)
    conn = await pool.acquire()
    with pytest.raises(MapepireTimeoutError):
        await pool.acquire()
    await pool.release(conn)
    await pool.close()
