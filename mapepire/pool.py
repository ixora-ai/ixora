"""A bounded pool of Mapepire jobs for one ``DaemonServer``.

Each job runs one statement at a time (the daemon serializes per job), so the
pool hands out a connection exclusively for the duration of a call and takes
it back afterwards. Connections are created lazily up to ``max_size``; an idle
connection that has not been used for ``idle_ping_after`` seconds is pinged
before reuse and replaced if the ping fails.

A connection is discarded (closed, not returned) when a call ended with
anything other than a server-reported SQL error — after a timeout, transport
failure, or cancellation the job may still be running the statement, so it
must not be handed to the next caller.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from .connection import (
    DaemonServer,
    MapepireConnection,
    MapepireConnectionError,
    MapepireError,
    MapepireQueryError,
    MapepireTimeoutError,
)
from .protocol import QueryResult

logger = logging.getLogger(__name__)


class MapepirePool:
    def __init__(
        self,
        server: DaemonServer,
        *,
        jdbc_options: dict[str, Any] | None = None,
        max_size: int = 4,
        request_timeout: float = 30.0,
        acquire_timeout: float = 30.0,
        idle_ping_after: float = 60.0,
        application: str = "ixora",
    ) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        self._server = server
        self._jdbc_options = jdbc_options
        self._max_size = max_size
        self._request_timeout = request_timeout
        self._acquire_timeout = acquire_timeout
        self._idle_ping_after = idle_ping_after
        self._application = application
        self._idle: deque[MapepireConnection] = deque()
        self._all: set[MapepireConnection] = set()
        self._slots = asyncio.Semaphore(max_size)
        self._closed = False

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def server(self) -> DaemonServer:
        return self._server

    @property
    def size(self) -> int:
        """Connections currently open (idle + in use)."""
        return len(self._all)

    @property
    def idle(self) -> int:
        return len(self._idle)

    # ------------------------------------------------------------------
    # Checkout / checkin
    # ------------------------------------------------------------------
    async def acquire(self) -> MapepireConnection:
        if self._closed:
            raise MapepireConnectionError("pool is closed")
        try:
            await asyncio.wait_for(self._slots.acquire(), self._acquire_timeout)
        except TimeoutError:
            raise MapepireTimeoutError(
                f"no free Mapepire connection within {self._acquire_timeout}s "
                f"(max_size={self._max_size})"
            ) from None
        try:
            while self._idle:
                conn = self._idle.popleft()
                if conn.closed:
                    self._all.discard(conn)
                    continue
                if time.monotonic() - conn.last_used > self._idle_ping_after:
                    try:
                        await conn.ping()
                    except MapepireError:
                        await self._discard(conn)
                        continue
                return conn
            conn = MapepireConnection(
                self._server,
                jdbc_options=self._jdbc_options,
                application=self._application,
                request_timeout=self._request_timeout,
            )
            await conn.connect()
            self._all.add(conn)
            logger.info(
                "mapepire: opened job %s (%s, pool size %d)",
                conn.job,
                self._server.key(),
                self.size,
            )
            return conn
        except BaseException:
            self._slots.release()
            raise

    async def release(self, conn: MapepireConnection, *, discard: bool = False) -> None:
        try:
            if discard or conn.closed or self._closed:
                await self._discard(conn)
            else:
                self._idle.append(conn)
        finally:
            self._slots.release()

    async def _discard(self, conn: MapepireConnection) -> None:
        self._all.discard(conn)
        await conn.close()

    @asynccontextmanager
    async def connection(self) -> AsyncIterator[MapepireConnection]:
        """``async with pool.connection() as conn:`` — exclusive use of one job."""
        conn = await self.acquire()
        discard = False
        try:
            yield conn
        except MapepireQueryError:
            # The server answered; the job is idle again and safe to reuse.
            raise
        except BaseException:
            # Transport failure, timeout, or a cancelled caller: the job may
            # still be executing, so it must not reach the next caller.
            discard = True
            raise
        finally:
            await self.release(conn, discard=discard)

    # ------------------------------------------------------------------
    # Convenience
    # ------------------------------------------------------------------
    async def execute(
        self,
        sql: str,
        parameters: list[Any] | None = None,
        *,
        max_rows: int = 10_000,
        page_size: int = 1000,
    ) -> QueryResult:
        """Run one statement to completion (paged) on a pooled job."""
        async with self.connection() as conn:
            return await conn.query_all(
                sql, parameters, page_size=page_size, max_rows=max_rows
            )

    async def close(self) -> None:
        self._closed = True
        conns = list(self._all)
        self._all.clear()
        self._idle.clear()
        await asyncio.gather(*(c.close() for c in conns), return_exceptions=True)


# ---------------------------------------------------------------------------
# Process-wide registry — one pool per (server, options) shared across requests
# ---------------------------------------------------------------------------

_pools: dict[str, MapepirePool] = {}


def get_pool(
    server: DaemonServer,
    *,
    jdbc_options: dict[str, Any] | None = None,
    **pool_kwargs: Any,
) -> MapepirePool:
    """Return the shared pool for ``server`` (+ JDBC options), creating it once.

    ``pool_kwargs`` (``max_size``, ``request_timeout``, ...) apply only when the
    pool is first created.
    """
    key = (
        server.key()
        + "|"
        + (";".join(f"{k}={v}" for k, v in (jdbc_options or {}).items()))
    )
    pool = _pools.get(key)
    if pool is None:
        pool = MapepirePool(server, jdbc_options=jdbc_options, **pool_kwargs)
        _pools[key] = pool
    return pool


async def close_all_pools() -> None:
    pools = list(_pools.values())
    _pools.clear()
    await asyncio.gather(*(p.close() for p in pools), return_exceptions=True)
