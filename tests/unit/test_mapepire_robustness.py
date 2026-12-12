"""Fault injection for the Mapepire client and pool, against the fake daemon.

Each test drives :class:`tests.fakes.mapepire_daemon.FakeMapepire` into one
failure (a restart, a half-open peer, a rejected sign-on, a shutdown racing a
connect, ...) and checks both that the outcome is correct and that it arrives
promptly: a dead daemon must not hold a caller, the event loop, or shutdown.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest

from config import reload as reload_settings
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireConnectionError,
    MapepirePool,
    MapepireQueryError,
    MapepireTimeoutError,
    close_all_pools,
    close_pool,
    get_pool,
)
from mapepire import pool as pool_mod
from tests.fakes.mapepire_daemon import FakeMapepire


@pytest.fixture
async def fake() -> AsyncIterator[FakeMapepire]:
    async with FakeMapepire() as daemon:
        yield daemon


@pytest.fixture(autouse=True)
async def _clean_registry() -> AsyncIterator[None]:
    yield
    await close_all_pools()


def _server(fake: FakeMapepire) -> DaemonServer:
    return DaemonServer(
        host="127.0.0.1", port=fake.port, user="ALICE", password="pw", tls=False
    )


def _pool(fake: FakeMapepire, **kwargs: object) -> MapepirePool:
    return MapepirePool(_server(fake), lookup_as="test", **kwargs)  # type: ignore[arg-type]


async def _until(ready: Callable[[], bool]) -> None:
    """Wait until ``ready()`` holds, such as the client's reader tasks having
    seen what the daemon just did. The 10 s only bounds a hang."""
    deadline = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < deadline, "the awaited state never came"
        await asyncio.sleep(0.01)


# ---------------------------------------------------------------------
# Restart and dead sockets
# ---------------------------------------------------------------------


async def test_restart_replaces_stale_idle_jobs(fake: FakeMapepire) -> None:
    pool = _pool(fake, max_size=2)
    await pool.warm(2)
    await fake.restart()
    await _until(lambda: all(c.closed for c in pool._all))
    result = await pool.execute("SELECT 1 FROM T FETCH FIRST 2 ROWS ONLY")
    assert len(result.data) == 2
    assert pool.size == 1
    await pool.close()


async def test_socket_closed_mid_request_fails_and_is_discarded(
    fake: FakeMapepire,
) -> None:
    pool = _pool(fake, max_size=1)
    with pytest.raises(MapepireConnectionError):
        await pool.execute("DROP")
    assert pool.size == 0
    assert len((await pool.execute("SELECT")).data) == 5
    await pool.close()


async def test_reset_mid_request_fails_and_is_discarded(fake: FakeMapepire) -> None:
    pool = _pool(fake, max_size=1)
    with pytest.raises(MapepireConnectionError):
        await pool.execute("RESET")
    assert pool.size == 0
    await pool.close()


# ---------------------------------------------------------------------
# Half-open peer: nothing answers, not even a close frame
# ---------------------------------------------------------------------


async def test_timeout_on_a_half_open_peer_returns_at_the_deadline(
    fake: FakeMapepire,
) -> None:
    pool = _pool(fake, max_size=1)
    await pool.warm(1)
    fake.freeze()
    start = time.monotonic()
    with pytest.raises(MapepireTimeoutError):
        await pool.execute("SELECT", timeout=0.3)
    # The discarded job's close handshake must not hold the caller.
    assert time.monotonic() - start < 1.0
    assert pool.size == 0
    await pool.close(drain_timeout=0)


async def test_cancelled_caller_on_a_half_open_peer_unwinds_promptly(
    fake: FakeMapepire,
) -> None:
    pool = _pool(fake, max_size=1)
    await pool.warm(1)
    fake.freeze()
    task = asyncio.create_task(pool.execute("SELECT"))
    await asyncio.sleep(0.05)
    start = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - start < 1.0
    assert pool.in_use == 0 and pool.size == 0
    await pool.close(drain_timeout=0)


async def test_shutdown_with_a_half_open_peer_is_bounded(fake: FakeMapepire) -> None:
    pool = get_pool(_server(fake), key="frozen", max_size=4, lookup_as="test")
    await pool.warm(4)
    fake.freeze()
    start = time.monotonic()
    await close_all_pools()
    assert time.monotonic() - start < 4.0


# ---------------------------------------------------------------------
# Sign-on
# ---------------------------------------------------------------------


async def test_slow_sign_on_still_connects(fake: FakeMapepire) -> None:
    fake.sign_on_delay = 0.3
    pool = _pool(fake, max_size=1)
    assert len((await pool.execute("SELECT")).data) == 5
    await pool.close()


async def test_rejected_sign_on_is_tried_once_for_a_burst_of_callers(
    fake: FakeMapepire,
) -> None:
    """Every sign-on with a wrong password counts toward the profile's
    QMAXSIGN: a burst of tool calls on a cold pool must not disable it."""
    fake.reject_connect = True
    pool = _pool(fake, max_size=8)
    results = await asyncio.gather(
        *(pool.execute("SELECT") for _ in range(8)), return_exceptions=True
    )
    assert all(isinstance(r, MapepireAuthError) for r in results)
    assert fake.requests["connect"] == 1
    await pool.close()


async def test_rejected_sign_on_is_not_retried_by_the_next_call(
    fake: FakeMapepire,
) -> None:
    fake.reject_connect = True
    pool = _pool(fake, max_size=2)
    with pytest.raises(MapepireAuthError):
        await pool.execute("SELECT")
    with pytest.raises(MapepireAuthError, match="not retried"):
        await pool.execute("SELECT")
    assert fake.requests["connect"] == 1
    await pool.close()


async def test_sign_on_is_retried_after_the_auth_backoff(fake: FakeMapepire) -> None:
    fake.reject_connect = True
    pool = _pool(fake, max_size=1, auth_backoff=0.1)
    with pytest.raises(MapepireAuthError):
        await pool.execute("SELECT")
    fake.reject_connect = False
    await asyncio.sleep(0.15)
    assert len((await pool.execute("SELECT")).data) == 5
    await pool.close()


async def test_after_the_first_sign_on_the_rest_open_in_parallel(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The daemon holds each sign-on after the first until three are in
    # flight at once, which only sign-ons opened in parallel can reach.
    held = 0
    three_signing_on = asyncio.Event()
    answer = fake._answer

    async def gated(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        nonlocal held
        if kind == "connect" and fake.sign_ons:
            held += 1
            if held == 3:
                three_signing_on.set()
            await three_signing_on.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", gated)
    pool = _pool(fake, max_size=4)
    try:
        await asyncio.gather(*(pool.execute("SLEEP 0.05") for _ in range(4)))
        # One sign-on, then three at once. The 10 s only bounds how long
        # sign-ons opened one at a time take to fail.
        await asyncio.wait_for(three_signing_on.wait(), 10)
    finally:
        three_signing_on.set()
    assert fake.requests["connect"] == 4
    await pool.close()


async def test_callers_queued_behind_a_hung_sign_on_share_its_failure(
    fake: FakeMapepire,
) -> None:
    """One sign-on per burst, whatever the failure: four callers behind a
    sign-on that times out fail together, not one deadline after another."""
    fake.hang_connect = True
    pool = _pool(fake, max_size=4, request_timeout=0.2)
    start = time.monotonic()
    results = await asyncio.gather(
        *(pool.execute("SELECT") for _ in range(4)), return_exceptions=True
    )
    assert all(isinstance(r, MapepireConnectionError) for r in results)
    assert time.monotonic() - start < 0.6
    assert fake.requests["connect"] == 1
    await pool.close()


async def test_a_failed_connect_that_is_not_auth_is_retried(
    fake: FakeMapepire,
) -> None:
    """Only a rejected sign-on backs off: an unreachable daemon is retried."""
    pool = _pool(fake, max_size=1)
    await fake.stop()
    with pytest.raises(MapepireConnectionError):
        await pool.execute("SELECT")
    await fake.start()
    assert len((await pool.execute("SELECT")).data) == 5
    await pool.close()


async def test_cold_pool_burst_opens_at_most_max_size_jobs(
    fake: FakeMapepire,
) -> None:
    pool = get_pool(_server(fake), key="burst", max_size=8, lookup_as="test")
    assert get_pool(_server(fake), key="burst", lookup_as="test") is pool
    results = await asyncio.gather(
        *(pool.execute("SLEEP 0.02") for _ in range(64)), return_exceptions=True
    )
    assert not [r for r in results if isinstance(r, BaseException)]
    assert fake.requests["connect"] <= 8
    assert fake.peak_open <= 8


async def test_a_burst_is_served_by_a_busy_job_while_new_ones_sign_on(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller with no idle job takes whichever comes first: a job another
    caller releases, or the one opened for it."""
    pool = _pool(fake, max_size=4)
    await pool.execute("SELECT")  # one signed-on job
    # The daemon holds every new sign-on until the burst is over, so the
    # burst finishes only if the busy job serves it.
    burst_done = asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "connect":
            await burst_done.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    try:
        # The 10 s only bounds how long a pool that waits for its own
        # sign-on takes to fail; a passing burst never comes near it.
        await asyncio.wait_for(
            asyncio.gather(*(pool.execute("SLEEP 0.02") for _ in range(4))), 10
        )
        # The busy job ran all four: no job opened meanwhile has signed on.
        assert fake.sign_ons == 1 and pool.size == 1
    finally:
        burst_done.set()
    deadline = time.monotonic() + 10
    while not (pool.size == 4 and pool.idle == 4):  # the jobs opened meanwhile
        assert time.monotonic() < deadline, (pool.size, pool.idle)
        await asyncio.sleep(0.05)
    await pool.close()


async def test_a_failed_open_leaves_its_caller_waiting_for_a_busy_job(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The daemon holds every statement until the second sign-on has failed,
    # so the busy job stays busy for as long as the test needs.
    open_failed = asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "sql":
            await open_failed.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    pool = _pool(fake, max_size=2)
    busy = asyncio.create_task(pool.execute("SELECT"))
    await _until(lambda: fake.requests["sql"] == 1)  # signed on, statement running
    fake.reject_connect = True
    caller = asyncio.create_task(pool.execute("SELECT"))
    try:
        await _until(lambda: fake.requests["connect"] == 2 and not pool._opening)
    finally:
        open_failed.set()
    assert len((await caller).data) == 5  # on the busy job
    await busy
    assert fake.requests["connect"] == 2
    await pool.close()


async def test_a_job_handed_to_a_caller_that_gives_up_is_not_lost(
    fake: FakeMapepire,
) -> None:
    pool = _pool(fake, max_size=2)
    job = await pool.acquire()
    fake.hang_connect = True
    waiter = asyncio.create_task(pool.acquire())  # opens a second job, waits
    await _until(lambda: pool.stats()["waiters"] == 1)
    await pool.release(job)  # handed to the waiter ...
    waiter.cancel()  # ... which is cancelled before it runs
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert pool.idle == 1 and pool.in_use == 0 and not job.closed
    await pool.close(drain_timeout=0)


async def test_exhausted_pool_queues_then_times_out(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The daemon holds the blocker's statement until the queued caller has
    # timed out, so the only job stays busy past its acquire timeout.
    timed_out = asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "sql":
            await timed_out.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    pool = _pool(fake, max_size=1, acquire_timeout=0.2)
    blocker = asyncio.create_task(pool.execute("SELECT"))
    try:
        await _until(lambda: fake.requests["sql"] == 1)  # signed on, statement running
        with pytest.raises(MapepireTimeoutError, match="no free Mapepire connection"):
            await pool.execute("SELECT")
    finally:
        timed_out.set()
    await blocker
    await pool.close()


# ---------------------------------------------------------------------
# Close, eviction, and shutdown racing in-flight work
# ---------------------------------------------------------------------


async def test_shutdown_waits_for_jobs_still_signing_on(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A job whose sign-on is in flight when the pool closes must be closed by
    the shutdown, not left open after it (and must not run its statement)."""
    # The daemon holds the sign-on until the shutdown has returned.
    sign_on = asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "connect":
            await sign_on.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    pool = get_pool(_server(fake), key="signing-on", max_size=4, lookup_as="test")
    calls = [asyncio.create_task(pool.execute("SELECT")) for _ in range(4)]
    try:
        await _until(lambda: fake.requests["connect"] == 1)  # signing on
        await close_all_pools()
        # Closed by the shutdown itself: the sign-on is still held here.
        await _until(lambda: fake.open_sockets == 0)
    finally:
        sign_on.set()
    results = await asyncio.gather(*calls, return_exceptions=True)
    assert all(isinstance(r, MapepireConnectionError) for r in results)
    assert fake.requests["sql"] == 0


async def test_a_pool_signing_on_is_not_evicted(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAPEPIRE_MAX_POOLS", "1")
    reload_settings()
    # The daemon holds the sign-on until the second pool exists.
    signing_on, sign_on = asyncio.Event(), asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "connect":
            signing_on.set()
            await sign_on.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    first = get_pool(_server(fake), key="first", lookup_as="test")
    call = asyncio.create_task(first.execute("SELECT"))
    try:
        await asyncio.wait_for(signing_on.wait(), 10)
        second = get_pool(_server(fake), key="second", lookup_as="test")
        await asyncio.sleep(0.02)  # an eviction closes its victim in the background
        assert not first.closed
    finally:
        sign_on.set()
    assert len((await call).data) == 5
    assert not second.closed


async def test_rotation_mid_flight_lets_the_running_call_finish(
    fake: FakeMapepire, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The daemon holds the statement until the old pool is closing.
    closing = asyncio.Event()
    answer = fake._answer

    async def held(ws: Any, msg: Any, kind: str, cursors: Any) -> Any:
        if kind == "sql":
            await closing.wait()
        return await answer(ws, msg, kind, cursors)

    monkeypatch.setattr(fake, "_answer", held)
    old = get_pool(_server(fake), key="conn:x:v1", lookup_as="test")
    call = asyncio.create_task(old.execute("SELECT"))
    try:
        await _until(lambda: fake.requests["sql"] == 1)  # signed on, statement running
        new = get_pool(_server(fake), key="conn:x:v2", lookup_as="test")
        close = asyncio.create_task(close_pool("conn:x:v1"))
        await _until(lambda: old.closed)
    finally:
        closing.set()
    await close
    assert len((await call).data) == 5
    assert len((await new.execute("SELECT")).data) == 5
    await _until(lambda: fake.open_sockets == 1)


# ---------------------------------------------------------------------
# Leaks
# ---------------------------------------------------------------------


async def test_no_leaks_over_many_calls_with_failures(fake: FakeMapepire) -> None:
    pool = _pool(fake, max_size=4, request_timeout=0.05)
    tasks_before = len(asyncio.all_tasks())

    async def one(i: int) -> None:
        sql = ("SELECT", "FAIL", "SELECT", "SLEEP 0.1", "DROP")[i % 5]
        try:
            await pool.execute(sql)
        except (MapepireQueryError, MapepireTimeoutError, MapepireConnectionError):
            pass

    for batch in range(20):
        await asyncio.gather(*(one(batch * 50 + i) for i in range(50)))
    assert pool.in_use == 0
    assert pool.size <= 4
    await _until(lambda: fake.open_sockets <= 4)  # discarded jobs close
    assert all(not c._pending for c in pool._all)
    await pool.close()
    await _until(lambda: fake.open_sockets == 0)
    # Only the reader tasks of jobs closed in the background may still be
    # unwinding; none may outlive the pool.
    await _until(lambda: len(asyncio.all_tasks()) <= tasks_before)
    assert not pool_mod._closing


# ---------------------------------------------------------------------
# Frame parsing
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "frame",
    [
        b'{"id":"1","n":1234567890123456789012345678901234567890,"f":0.1}',
        b'{"id":"1","s":"caf\\u00e9 \xc3\xa9","x":NaN,"d":-0.0}',
    ],
)
def test_frames_parse_as_json_parses_them(frame: bytes) -> None:
    import json
    import math

    from mapepire.connection import _loads

    got, want = _loads(frame), json.loads(frame)
    assert got.keys() == want.keys()
    for key in want:
        if isinstance(want[key], float) and math.isnan(want[key]):
            assert math.isnan(got[key])
        else:
            assert repr(got[key]) == repr(want[key])
