"""A bounded pool of Mapepire jobs for one ``DaemonServer``, plus the registry.

Each job runs one statement at a time (the daemon serializes per job), so the
pool hands out a connection exclusively for the duration of a call and takes
it back afterwards. Connections are created lazily up to ``max_size``: a caller
that finds no idle job starts opening one in the background and takes
whichever comes first, that job or one another caller releases (a sign-on
costs a real job ~20 statements); the other joins the pool. An idle
connection that has not been used for ``idle_ping_after`` seconds is pinged
before reuse and replaced if the ping fails; one idle for longer than
``idle_timeout`` is closed by the sweeper, which keeps ``min_idle`` jobs open
regardless of age (a pool drains to zero only when ``min_idle`` is 0).

A connection is discarded (closed, not returned) when a call ended with
anything other than a server-reported SQL error — after a timeout, transport
failure, or cancellation the job may still be running the statement, so it
must not be handed to the next caller. A discarded job is closed in the
background (joined by :meth:`MapepirePool.close`): the caller does not wait
for the daemon's goodbye, which a vanished daemon never sends.

Sign-ons are rationed, because on IBM i every rejected one counts toward the
profile's ``QMAXSIGN`` limit (default 3) and then disables it. Until a sign-on
succeeds, a pool opens one job at a time, and callers that queued behind a
failed attempt share its error instead of each trying again. After a rejected
sign-on (wrong or expired password, disabled profile) the pool does not sign
on again for ``auth_backoff`` seconds; a password change bumps the
connection's credential version and so gets a new pool at once.

The process-wide registry (:func:`get_pool`) shares one pool per key across
requests, is bounded (least-recently-used idle pool evicted on overflow), and
is drained by the app lifespan (:func:`close_all_pools`) with a single
background sweeper (:func:`start_sweeper`) closing idle connections.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from . import connection as connection_mod
from .connection import (
    DaemonServer,
    MapepireConnection,
    MapepireAuthError,
    MapepireCertificateError,
    MapepireConnectionError,
    MapepireError,
    MapepireQueryError,
    MapepireTimeoutError,
)
from .protocol import QueryResult

logger = logging.getLogger(__name__)

# Called as ``on_sign_on(server, began)`` on the event loop each time a job
# signs on, ``began`` being ``time.monotonic()`` when its sign-on started: a
# valid sign-on resets the profile's count of rejected ones on the IBM i
# (connections.service sets it, to lift its sign-on holds). Must not block.
on_sign_on: Callable[[DaemonServer, float], None] | None = None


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
        idle_timeout: float = 300.0,
        min_idle: int = 0,
        application: str = "ixora",
        auth_backoff: float = 300.0,
        lookup_as: str,
    ) -> None:
        if max_size < 1:
            raise ValueError("max_size must be >= 1")
        if not 0 <= min_idle <= max_size:
            raise ValueError("min_idle must be between 0 and max_size")
        self._server = server
        self._jdbc_options = jdbc_options
        self._max_size = max_size
        self._request_timeout = request_timeout
        self._acquire_timeout = acquire_timeout
        self._idle_ping_after = idle_ping_after
        self._idle_timeout = idle_timeout
        self._min_idle = min_idle
        self._application = application
        self._auth_backoff = auth_backoff
        # Who chose the host: its jobs' lookups count against that person
        # (mapepire.connection.resolve), so one person's DNS that never
        # answers takes no other person's lookups.
        self._lookup_as = lookup_as
        self._idle: deque[MapepireConnection] = deque()
        self._all: set[MapepireConnection] = set()
        # Closes of discarded jobs, still sending ``exit``; joined by close().
        self._closing: set[asyncio.Task[None]] = set()
        # Jobs being opened for callers waiting in acquire(), and those
        # callers, oldest first (each resolves to a job, or None: look again).
        self._opens: set[asyncio.Task[None]] = set()
        self._opening = 0
        self._open_failures = 0
        self._open_error: MapepireConnectionError | None = None
        self._ready: deque[asyncio.Future[MapepireConnection | None]] = deque()
        self._slots = asyncio.Semaphore(max_size)
        self._closed = False
        self._in_use = 0
        self._waiters = 0
        self._opened_total = 0
        self._discarded_total = 0
        self.last_used = time.monotonic()
        # Sign-on rationing (module docstring): whether a job has signed on
        # since the last rejection, the one sign-on allowed before that, how
        # many such sign-ons have failed, the last failure, and when the
        # daemon last rejected the credentials.
        self._signed_on = False
        self._probe = asyncio.Lock()
        self._probe_failures = 0
        self._probe_error: MapepireConnectionError | None = None
        self._rejected_at: float | None = None

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    @property
    def size(self) -> int:
        """Connections currently open (idle + in use)."""
        return len(self._all)

    @property
    def idle(self) -> int:
        return len(self._idle)

    @property
    def in_use(self) -> int:
        return self._in_use

    @property
    def closed(self) -> bool:
        return self._closed

    def _label(self) -> str:
        """``user@host:port`` for logs — the registry key minus the credential digest."""
        return self._server.key().split("#", 1)[0]

    def stats(self) -> dict[str, Any]:
        return {
            "size": self.size,
            "idle": self.idle,
            "in_use": self._in_use,
            "waiters": self._waiters + len(self._ready),
            "max_size": self._max_size,
            "min_idle": self._min_idle,
            "opened_total": self._opened_total,
            "discarded_total": self._discarded_total,
            "idle_seconds": round(time.monotonic() - self.last_used, 1),
            "closed": self._closed,
        }

    # ------------------------------------------------------------------
    # Checkout / checkin
    # ------------------------------------------------------------------
    async def acquire(self) -> MapepireConnection:
        if self._closed:
            raise MapepireConnectionError("pool is closed")
        deadline = time.monotonic() + self._acquire_timeout
        if self._slots.locked():
            self._waiters += 1
            try:
                await asyncio.wait_for(self._slots.acquire(), self._acquire_timeout)
            except TimeoutError:
                raise self._exhausted() from None
            finally:
                self._waiters -= 1
        else:
            await self._slots.acquire()  # free: returns without suspending
        # The slot is in use from here, a caller still waiting for a job
        # included: close() waits for it and an eviction passes the pool over.
        self._in_use += 1
        try:
            return await self._job(deadline)
        except BaseException:
            self._in_use -= 1
            self._slots.release()
            raise

    async def _job(self, deadline: float) -> MapepireConnection:
        """A job for a caller holding a slot: an idle one (the most recently
        released), else the first of one another caller releases and one
        opened in the background for this caller.

        A burst therefore does not wait out a sign-on (on IBM i, ~20 times a
        statement) while a job that is about to be free could serve it; the
        job opened meanwhile joins the pool for the next burst.
        """
        failures = self._open_failures
        while True:
            if self._closed:
                raise MapepireConnectionError("pool is closed")
            conn = await self._pop_idle()
            if conn is not None:
                return conn
            if self._open_failures != failures:
                # A sign-on failed since this caller arrived: it waits for a
                # job in use, if there is one, but does not open another.
                if not self._all and not self._opening and self._open_error:
                    raise _again(self._open_error, self._server)
            elif len(self._all) + self._opening < self._max_size:
                self._open_in_background()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise self._exhausted()
            ready: asyncio.Future[MapepireConnection | None] = (
                asyncio.get_running_loop().create_future()
            )
            self._ready.append(ready)
            try:
                await asyncio.wait_for(asyncio.shield(ready), remaining)
            except BaseException as exc:
                if ready.done() and not ready.cancelled():
                    # Handed a job just as this caller gave up: pass it on.
                    handed = ready.result()
                    if handed is not None:
                        self._offer(handed)
                else:
                    ready.cancel()
                if isinstance(exc, TimeoutError):
                    raise self._exhausted() from None
                raise
            finally:
                if ready in self._ready:
                    self._ready.remove(ready)
            handed = ready.result()
            if handed is not None:
                if not handed.closed:
                    return handed
                self._discard(handed)
            # Woken without a job (a failed sign-on, a discard, close): look again.

    async def _pop_idle(self) -> MapepireConnection | None:
        while self._idle:
            # LIFO: the most recently released job is the one whose Db2
            # statement cache is warm for sequential traffic; the oldest
            # idle jobs sit at the left end for the sweeper to close.
            conn = self._idle.pop()
            if conn.closed:
                self._all.discard(conn)
                continue
            if time.monotonic() - conn.last_used > self._idle_ping_after:
                try:
                    await conn.ping()
                except MapepireError:
                    self._discard(conn)
                    continue
                except BaseException:
                    # Cancelled mid-ping: the job left ``_idle`` and would
                    # otherwise be unreachable for the rest of the process.
                    self._discard(conn)
                    raise
            return conn
        return None

    def _exhausted(self) -> MapepireTimeoutError:
        return MapepireTimeoutError(
            f"no free Mapepire connection within {self._acquire_timeout}s "
            f"(max_size={self._max_size})"
        )

    def _open_in_background(self) -> None:
        self._opening += 1
        task = asyncio.get_running_loop().create_task(
            self._open_for_waiters(), name="mapepire-job-open"
        )
        self._opens.add(task)
        task.add_done_callback(self._opens.discard)

    async def _open_for_waiters(self) -> None:
        try:
            conn = await self._open_connection()
        except BaseException as exc:
            self._opening -= 1
            if isinstance(exc, MapepireConnectionError):
                self._open_failures += 1
                self._open_error = _again(exc, self._server)
            elif isinstance(exc, Exception):
                logger.warning("mapepire: job open failed: %s", exc)
            self._wake_all()
            if not isinstance(exc, Exception):
                raise  # cancelled by close()
            return
        self._opening -= 1
        self._offer(conn)

    def _offer(self, conn: MapepireConnection) -> None:
        """Hand a free job to the longest-waiting caller, else park it idle."""
        while self._ready:
            ready = self._ready.popleft()
            if not ready.done():
                ready.set_result(conn)
                return
        self._idle.append(conn)

    def _wake_all(self) -> None:
        """Have every caller waiting for a job look at the pool again."""
        while self._ready:
            ready = self._ready.popleft()
            if not ready.done():
                ready.set_result(None)

    async def _open_connection(self) -> MapepireConnection:
        """Open a brand-new job and register it."""
        if not self._signed_on:
            failures = self._probe_failures
            async with self._probe:
                if not self._signed_on:
                    if (
                        self._probe_failures != failures
                        and self._probe_error is not None
                    ):
                        # The sign-on this caller queued behind failed: share
                        # its outcome rather than sign on again.
                        raise _again(self._probe_error, self._server)
                    try:
                        return await self._sign_on()
                    except MapepireConnectionError as exc:
                        self._probe_failures += 1
                        self._probe_error = _again(exc, self._server)
                        raise
        # Signed on before: the rest open in parallel, outside the lock.
        return await self._sign_on()

    async def _sign_on(self) -> MapepireConnection:
        if self._rejected_at is not None:
            wait = self._rejected_at + self._auth_backoff - time.monotonic()
            if wait > 0:
                raise MapepireAuthError(
                    f"Mapepire at {self._server.host}:{self._server.port} rejected "
                    f"the credentials for {self._server.user}; sign-on is not "
                    f"retried for another {wait:.0f}s, so that retries cannot "
                    "disable the IBM i profile"
                )
        conn = MapepireConnection(
            self._server,
            jdbc_options=self._jdbc_options,
            application=self._application,
            request_timeout=self._request_timeout,
            lookup_as=self._lookup_as,
        )
        began = time.monotonic()
        try:
            await conn.connect()
        except MapepireAuthError:
            self._rejected_at = time.monotonic()
            self._signed_on = False
            raise
        self._rejected_at = None
        self._signed_on = True
        if on_sign_on is not None:
            on_sign_on(self._server, began)
        if self._closed:
            # The pool closed while the job signed on; nothing else closes it.
            await conn.close()
            raise MapepireConnectionError("pool is closed")
        self._all.add(conn)
        self._opened_total += 1
        logger.info(
            "mapepire: opened job %s (%s, pool size %d)",
            conn.job,
            self._label(),
            self.size,
        )
        return conn

    async def release(self, conn: MapepireConnection, *, discard: bool = False) -> None:
        try:
            # A job that read a large frame keeps websockets' buffer of it
            # while open: closed rather than kept idle.
            if discard or conn.closed or self._closed or conn.read_large_frame:
                self._discard(conn)
            else:
                self._offer(conn)
        finally:
            self._in_use -= 1
            self.last_used = time.monotonic()
            self._slots.release()

    def _discard(self, conn: MapepireConnection) -> None:
        """Forget ``conn`` now and close it in the background."""
        if conn in self._all:
            self._discarded_total += 1
        self._all.discard(conn)
        task = asyncio.get_running_loop().create_task(
            conn.close(), name="mapepire-job-close"
        )
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        # A caller waiting for a job in use may now open one instead.
        self._wake_all()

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
        timeout: float | None = None,
        max_result_bytes: int | None = None,
    ) -> QueryResult:
        """Run one statement to completion (paged) on a pooled job.

        ``timeout`` is the per-page deadline for this call; ``None`` uses the
        pool's ``request_timeout``. ``max_result_bytes`` bounds the memory the
        result may take once parsed; ``None`` is the free allowance
        (:data:`~mapepire.connection.RESULT_ALLOWANCE_BYTES`), which borrows
        nothing from the shared budget, because a caller that copies the rows
        and drops the result would outlive what it borrowed. A caller that
        keeps the result, and so its hold, may pass up to
        :data:`~mapepire.connection.MAX_RESULT_BYTES`.
        """
        if max_result_bytes is None:
            max_result_bytes = connection_mod.RESULT_ALLOWANCE_BYTES
        async with self.connection() as conn:
            return await conn.query_all(
                sql,
                parameters,
                page_size=page_size,
                max_rows=max_rows,
                timeout=timeout,
                max_result_bytes=max_result_bytes,
            )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def sweep_idle(self) -> int:
        """Close idle connections unused for longer than ``idle_timeout``.

        Keeps at least ``min_idle`` idle jobs open regardless of age, so the
        next caller after a quiet period does not pay a fresh job open.
        """
        now = time.monotonic()
        stale = [c for c in self._idle if now - c.last_used > self._idle_timeout]
        keep = max(0, self._min_idle - (len(self._idle) - len(stale)))
        stale = stale[: max(0, len(stale) - keep)]  # oldest first (left end)
        # Unlisted at once; each closes in the background, never handed out.
        for conn in stale:
            self._idle.remove(conn)
            self._discard(conn)
        if stale:
            logger.info(
                "mapepire: closed %d idle job(s) (%s, pool size %d)",
                len(stale),
                self._label(),
                self.size,
            )
        return len(stale)

    async def warm(self, count: int | None = None) -> int:
        """Open new jobs until the pool holds ``count`` (default ``min_idle``)
        and park them idle. Failures are logged, not raised; returns jobs opened."""
        want = self._min_idle if count is None else count
        want = min(want, self._max_size) - self.size
        if want <= 0 or self._closed:
            return 0

        async def _open() -> bool:
            # Bypass the idle queue: warm-up must add jobs, not recycle them.
            try:
                await asyncio.wait_for(self._slots.acquire(), self._acquire_timeout)
            except TimeoutError:
                return False
            self._in_use += 1
            self._opening += 1  # counts toward max_size for callers waiting
            try:
                conn = await self._open_connection()
            except MapepireError as exc:
                self._in_use -= 1
                self._slots.release()
                logger.warning(
                    "mapepire: warm-up failed for %s: %s", self._label(), exc
                )
                return False
            except BaseException:
                self._in_use -= 1
                self._slots.release()
                raise
            finally:
                self._opening -= 1
            discard = False
            try:
                # A job's first statement pays Db2's SQL environment setup
                # (package open, ODP creation); pay it now, not on the first
                # user query.
                await conn.sql("SELECT 1 FROM SYSIBM.SYSDUMMY1", rows=1)
            except MapepireQueryError as exc:
                # The server answered, so the job is idle and safe to park.
                logger.warning(
                    "mapepire: warm-up statement failed for %s: %s", self._label(), exc
                )
            except BaseException:
                # Timeout, transport failure, or the warm task being cancelled:
                # the job may still be executing and must not reach a caller.
                discard = True
                raise
            finally:
                await self.release(conn, discard=discard)
            return True

        results = await asyncio.gather(
            *(_open() for _ in range(want)), return_exceptions=True
        )
        cancelled = next(
            (r for r in results if isinstance(r, asyncio.CancelledError)), None
        )
        if cancelled is not None:
            raise cancelled
        for exc in results:
            if isinstance(exc, BaseException):
                logger.warning(
                    "mapepire: warm-up failed for %s: %s", self._label(), exc
                )
        opened = sum(1 for r in results if r is True)
        if opened:
            logger.info("mapepire: warmed %d job(s) for %s", opened, self._label())
        return opened

    async def close(self, *, drain_timeout: float = 5.0) -> None:
        """Stop handing out jobs, wait briefly for in-flight calls, close all.

        A caller still holding a connection after ``drain_timeout`` has it
        closed underneath; its pending request fails with a connection error.
        """
        self._closed = True
        self._wake_all()  # callers waiting for a job give up at once
        deadline = time.monotonic() + drain_timeout
        while self._in_use and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        opens = list(self._opens)
        for task in opens:
            task.cancel()  # a sign-on nobody waits for any more
        conns = list(self._all)
        self._all.clear()
        self._idle.clear()
        await asyncio.gather(
            *(c.close() for c in conns),
            *self._closing,
            *opens,
            return_exceptions=True,
        )


def _again(
    exc: MapepireConnectionError, server: DaemonServer
) -> MapepireConnectionError:
    """A fresh copy of a sign-on failure: for the pool's record, which lives
    as long as the pool, and for each caller that shares it. A copy has no
    traceback or chained error, which would keep the daemon's whole reply
    alive (only its capped text is in the message)."""
    if isinstance(exc, MapepireCertificateError):
        return MapepireCertificateError(
            server.host, server.port, exc.expected, exc.actual
        )
    return type(exc)(str(exc))


# ---------------------------------------------------------------------------
# Process-wide registry — one pool per key shared across requests
# ---------------------------------------------------------------------------

_pools: dict[str, MapepirePool] = {}
# Closes scheduled for evicted pools; joined by close_all_pools() so a
# shutdown racing an eviction still sends ``exit`` to those jobs.
_closing: set[asyncio.Task[None]] = set()


def _registry_limits() -> tuple[int, float, int, int, float]:
    """``(max_size, idle_timeout, max_pools, min_idle, request_timeout)`` from
    settings; safe without them."""
    try:
        from config import settings

        tools = settings.tools
        return (
            int(tools.mapepire_pool_max_size),
            float(tools.mapepire_pool_idle_timeout_seconds),
            int(tools.mapepire_max_pools),
            int(tools.mapepire_pool_min_idle),
            float(tools.ibmi_tool_timeout_seconds),
        )
    except Exception:  # noqa: BLE001 — standalone use of the client package
        return 8, 300.0, 32, 1, 30.0


def get_pool(
    server: DaemonServer,
    *,
    jdbc_options: dict[str, Any] | None = None,
    key: str | None = None,
    **pool_kwargs: Any,
) -> MapepirePool:
    """Return the shared pool for ``key``, creating it on first use.

    The default key is the server identity plus the JDBC options; callers
    that own a stable identity for the credentials (a connection row) pass
    ``key`` so a credential rotation replaces the pool deterministically.
    ``pool_kwargs`` (``max_size``, ``idle_timeout``, ...) apply only when the
    pool is created and default to the ``MAPEPIRE_POOL_*`` settings; the
    per-call deadline is ``MCP_TOOL_TIMEOUT_SECONDS`` unless the caller passes
    ``timeout=`` to :meth:`MapepirePool.execute`. On overflow of
    ``MAPEPIRE_MAX_POOLS`` the least-recently-used pool with no job in use is
    evicted (closed in the background); a busy pool is never evicted.
    """
    max_size, idle_timeout, max_pools, min_idle, request_timeout = _registry_limits()
    key = key or (
        server.key()
        + "|"
        + (";".join(f"{k}={v}" for k, v in (jdbc_options or {}).items()))
    )
    pool = _pools.get(key)
    if pool is not None and not pool.closed:
        return pool
    if pool is not None:
        _pools.pop(key, None)
    while len(_pools) >= max_pools:
        victim_key = next(
            (
                k
                for k, p in sorted(_pools.items(), key=lambda kv: kv[1].last_used)
                if p.in_use == 0
            ),
            None,
        )
        if victim_key is None:
            logger.warning(
                "mapepire: %d pools open and all busy; exceeding MAPEPIRE_MAX_POOLS=%d",
                len(_pools),
                max_pools,
            )
            break
        victim = _pools.pop(victim_key)
        logger.warning(
            "mapepire: evicting idle pool %s (MAPEPIRE_MAX_POOLS=%d)",
            victim_key.split("|", 1)[0].split("#", 1)[0],
            max_pools,
        )
        _close_in_background(victim)
    pool_kwargs.setdefault("max_size", max_size)
    pool_kwargs.setdefault("idle_timeout", idle_timeout)
    pool_kwargs.setdefault("min_idle", min(min_idle, pool_kwargs["max_size"]))
    pool_kwargs.setdefault("request_timeout", request_timeout)
    pool = MapepirePool(server, jdbc_options=jdbc_options, **pool_kwargs)
    _pools[key] = pool
    return pool


def _close_in_background(pool: MapepirePool) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("mapepire: no running loop; pool left for GC")
        return
    task = loop.create_task(pool.close(), name="mapepire-pool-close")
    _closing.add(task)
    task.add_done_callback(_closing.discard)


async def close_pool(key: str) -> bool:
    """Close and forget the pool registered under ``key``; False if absent."""
    pool = _pools.pop(key, None)
    if pool is None:
        return False
    await pool.close()
    return True


async def close_all_pools() -> int:
    """Close every registered pool (app shutdown). Returns how many closed."""
    pools = list(_pools.values())
    _pools.clear()
    pending = list(_closing)
    await asyncio.gather(*(p.close() for p in pools), *pending, return_exceptions=True)
    return len(pools)


async def sweep_idle_pools() -> int:
    """Run :meth:`MapepirePool.sweep_idle` on every registered pool."""
    closed = 0
    for pool in list(_pools.values()):
        try:
            closed += await pool.sweep_idle()
        except Exception:  # noqa: BLE001 — one bad pool must not stop the sweep
            logger.debug("mapepire: sweep failed for a pool", exc_info=True)
    return closed


def pool_stats() -> dict[str, dict[str, Any]]:
    """Per-pool stats keyed by the registry key with the credential hash dropped."""
    return {k.split("#", 1)[0]: p.stats() for k, p in _pools.items()}


def start_sweeper(interval: float | None = None) -> asyncio.Task[None]:
    """Start the single background idle sweep; cancel the task to stop it."""
    if interval is None:
        _, idle_timeout, _, _, _ = _registry_limits()
        interval = max(10.0, idle_timeout / 2)

    async def _run() -> None:
        while True:
            await asyncio.sleep(interval)
            await sweep_idle_pools()

    return asyncio.get_running_loop().create_task(_run(), name="mapepire-sweeper")
