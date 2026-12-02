"""Client-side overhead of the in-process Mapepire path, against a fake daemon.

The daemon (``tests/fakes/mapepire_daemon.py``) runs in its own process and
answers instantly from pre-serialized pages, so what is timed here is the
client: pool lookup, checkout, framing, TLS, parsing, the toolkit layers.

    uv run python dev/mapepire-bench/bench.py                 # every scenario
    uv run python dev/mapepire-bench/bench.py -s warm_c1 -s dispatch
    uv run python dev/mapepire-bench/bench.py --profile dispatch   # cProfile top 30
    uv run python dev/mapepire-bench/bench.py --json out.json

Per scenario: wall p50/p95/p99 per call in microseconds, and for serial
scenarios the client CPU per call (``time.process_time``), which excludes the
daemon's time and the loopback.
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import gc
import io
import json
import logging
import os
import pstats
import statistics
import subprocess
import sys
import time
import tracemalloc
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("MAPEPIRE_MAX_POOLS", "32")
os.environ.setdefault("MAPEPIRE_POOL_MAX_SIZE", "8")
os.environ.setdefault("LOG_LEVEL", "WARNING")
logging.disable(logging.WARNING)  # the toolkit's per-call info line goes nowhere

from pydantic import SecretStr  # noqa: E402

import mapepire.pool as pool_mod  # noqa: E402
from mapepire.connection import MAX_RESULT_BYTES  # noqa: E402
from mapepire import (  # noqa: E402
    DaemonServer,
    MapepireConnection,
    MapepirePool,
    close_all_pools,
    close_pool,
    get_pool,
)

# The bench's results are larger than the pool's default, the free allowance.
FULL = MAX_RESULT_BYTES

Daemon = SimpleNamespace


def start_daemon(tls: bool, *extra: str) -> tuple[subprocess.Popen[str], Daemon]:
    cmd = [sys.executable, "-m", "tests.fakes.mapepire_daemon", *extra]
    if tls:
        cmd.append("--tls")
    proc = subprocess.Popen(
        cmd, cwd=ROOT, stdout=subprocess.PIPE, text=True, env={**os.environ}
    )
    assert proc.stdout is not None
    info = json.loads(proc.stdout.readline())
    return proc, Daemon(**info)


def server_for(daemon: Daemon, user: str = "BENCH") -> DaemonServer:
    return DaemonServer(
        host="127.0.0.1",
        port=daemon.port,
        user=user,
        password=SecretStr("not-a-real-password"),
        fingerprint=daemon.pin,
        tls=daemon.pin is not None,
    )


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * (len(ordered) - 1))))
    return ordered[k]


def summarize(name: str, wall_ns: list[int], cpu_ns: int | None, n: int) -> dict:
    us = [w / 1000 for w in wall_ns]
    out = {
        "scenario": name,
        "n": len(us),
        "p50_us": round(pct(us, 50), 1),
        "p95_us": round(pct(us, 95), 1),
        "p99_us": round(pct(us, 99), 1),
        "mean_us": round(statistics.fmean(us), 1),
    }
    if cpu_ns is not None:
        out["cpu_us_per_call"] = round(cpu_ns / n / 1000, 1)
    return out


async def timed_serial(
    name: str, fn: Callable[[int], Awaitable[Any]], iters: int, warmup: int = 20
) -> dict:
    for i in range(warmup):
        await fn(i)
    gc.collect()
    walls: list[int] = []
    cpu0 = time.process_time_ns()
    for i in range(iters):
        t0 = time.perf_counter_ns()
        await fn(i)
        walls.append(time.perf_counter_ns() - t0)
    cpu = time.process_time_ns() - cpu0
    return summarize(name, walls, cpu, iters)


async def timed_concurrent(
    name: str, fn: Callable[[int], Awaitable[Any]], iters: int, workers: int
) -> dict:
    walls: list[int] = []
    per_worker = max(1, iters // workers)

    async def worker(w: int) -> None:
        for i in range(per_worker):
            t0 = time.perf_counter_ns()
            await fn(w * per_worker + i)
            walls.append(time.perf_counter_ns() - t0)

    await asyncio.gather(*(worker(w) for w in range(min(workers, 4))))  # warm-up
    walls.clear()
    cpu0 = time.process_time_ns()
    t0 = time.perf_counter_ns()
    await asyncio.gather(*(worker(w) for w in range(workers)))
    total = time.perf_counter_ns() - t0
    cpu = time.process_time_ns() - cpu0
    out = summarize(name, walls, cpu, len(walls))
    out["throughput_per_s"] = round(len(walls) / (total / 1e9))
    return out


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


async def sc_conn(daemon: Daemon, iters: int) -> list[dict]:
    """One MapepireConnection, no pool: framing + parse floor."""
    conn = await MapepireConnection(server_for(daemon), lookup_as="bench").connect()
    try:
        small = await timed_serial(
            "conn_small", lambda i: conn.query_all("SELECT", page_size=1001), iters
        )
        ping = await timed_serial("conn_ping", lambda i: conn.ping(), iters)
    finally:
        await conn.close()
    return [small, ping]


async def _warm_pool(daemon: Daemon, size: int = 8) -> MapepirePool:
    pool = get_pool(
        server_for(daemon), key=f"bench-warm-{size}", max_size=size, lookup_as="bench"
    )
    await pool.warm(size)
    return pool


async def sc_warm(daemon: Daemon, iters: int) -> list[dict]:
    pool = await _warm_pool(daemon)
    out = [
        await timed_serial(
            "warm_c1",
            lambda i: pool.execute(
                "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
            ),
            iters,
        )
    ]
    for workers in (8, 32, 64):
        out.append(
            await timed_concurrent(
                f"warm_c{workers}",
                lambda i: pool.execute(
                    "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
                ),
                max(iters, workers * 50),
                workers,
            )
        )
    await close_all_pools()
    return out


async def sc_cold(daemon: Daemon, iters: int) -> list[dict]:
    """A pool's first call: TLS + upgrade + connect + statement."""
    server = server_for(daemon)
    n = min(iters, 300)

    async def call(i: int) -> None:
        key = f"bench-cold-{i}-{time.perf_counter_ns()}"
        pool = get_pool(server, key=key, lookup_as="bench")
        await pool.execute(
            "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
        )
        await close_pool(key)

    res = await timed_serial("cold_pool", call, n, warmup=5)

    # Eight calls arrive together on a pool nobody used yet.
    walls: list[int] = []
    for i in range(min(n, 100)):
        key = f"bench-burst-{i}"
        pool = get_pool(server, key=key, max_size=8, lookup_as="bench")

        async def one(pool: MapepirePool = pool) -> None:
            t0 = time.perf_counter_ns()
            await pool.execute(
                "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
            )
            walls.append(time.perf_counter_ns() - t0)

        await asyncio.gather(*(one() for _ in range(8)))
        await close_pool(key)
    return [res, summarize("cold_burst_c8", walls, None, len(walls))]


async def sc_rotation(daemon: Daemon, iters: int) -> list[dict]:
    """Credential version bump: retire v(n-1)'s pool, first call on v(n)."""
    server = server_for(daemon)
    n = min(iters, 300)
    state = {"v": 0}
    await get_pool(server, key="rot:v0", lookup_as="bench").execute("SELECT")

    async def call(i: int) -> None:
        old, state["v"] = state["v"], state["v"] + 1
        await close_pool(f"rot:v{old}")
        await get_pool(server, key=f"rot:v{state['v']}", lookup_as="bench").execute(
            "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
        )

    res = await timed_serial("cred_rotation", call, n, warmup=5)
    await close_all_pools()
    return [res]


async def sc_lru(daemon: Daemon, iters: int) -> list[dict]:
    """50 connections cycled through a 32-pool registry: every call evicts."""
    servers = [server_for(daemon, user=f"U{i:02d}") for i in range(50)]
    n = min(iters, 400)

    async def call(i: int) -> None:
        s = servers[i % 50]
        await get_pool(s, key=f"lru:{s.user}", lookup_as="bench").execute(
            "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
        )

    res = await timed_serial("lru_evict_50_of_32", call, n, warmup=50)
    await close_all_pools()
    return [res]


async def sc_many(daemon: Daemon, iters: int) -> list[dict]:
    """50 warm pools under a 64-pool cap, round robin: lookup at scale."""
    os.environ["MAPEPIRE_MAX_POOLS"] = "64"
    _reload_settings()
    servers = [server_for(daemon, user=f"M{i:02d}") for i in range(50)]
    for s in servers:
        await get_pool(s, key=f"many:{s.user}", lookup_as="bench").execute("SELECT")

    async def call(i: int) -> None:
        s = servers[i % 50]
        await get_pool(s, key=f"many:{s.user}", lookup_as="bench").execute(
            "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
        )

    res = await timed_serial("many_50_warm", call, iters)
    res32 = await timed_concurrent("many_50_warm_c32", call, max(iters, 1600), 32)
    await close_all_pools()
    os.environ["MAPEPIRE_MAX_POOLS"] = "32"
    _reload_settings()
    return [res, res32]


async def sc_large(daemon: Daemon, iters: int) -> list[dict]:
    pool = await _warm_pool(daemon, 2)
    out = []
    for label, sql, n in (
        ("rows_1001", "ROWS 1001", iters),
        ("large_1mb", "BYTES 1000000", min(iters, 200)),
        ("large_5mb", "BYTES 5000000", min(iters, 50)),
    ):

        def call(i: int, sql: str = sql) -> Awaitable[Any]:
            return pool.execute(
                sql, max_rows=100_000, page_size=1000, max_result_bytes=FULL
            )

        res = await timed_serial(label, call, n, warmup=3)
        tracemalloc.start()
        await pool.execute(sql, max_rows=100_000, page_size=1000, max_result_bytes=FULL)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        res["peak_alloc_kb"] = round(peak / 1024)
        out.append(res)
    await close_all_pools()
    return out


def _reload_settings() -> None:
    from config import reload

    reload()


TARGET_ID = UUID(int=7)


def _toolkit(daemon: Daemon) -> tuple[Any, Any]:
    import agents.tools.ibmi.backends.mapepire as mp_mod
    from agents.tools.ibmi import IBMiToolkit
    from connections.service import ConnectionTarget
    from runtime.resolve import Resolved

    target = ConnectionTarget(
        connection_id=TARGET_ID,
        name="bench@acmedev",
        user="BENCH",
        system_name="ACMEDEV",
        server=server_for(daemon),
        jdbc_options={"access": "read call", "naming": "sql"},
        access="read call",
        pool_key=f"conn:{TARGET_ID}:v1",
        owner="bench",
    )
    resolved = Resolved(target, "binding")
    mp_mod.resolve_target = lambda *a, **k: resolved  # the DB step, stubbed
    agent = SimpleNamespace(id="bench-agent", dependencies=None)
    return IBMiToolkit(), agent


async def sc_dispatch(daemon: Daemon, iters: int) -> list[dict]:
    """Toolkit call → envelope → ``str()`` (what agno hands the model)."""
    toolkit, agent = _toolkit(daemon)
    run_context = SimpleNamespace(run_id="r1", user_id="local")
    sql = "SELECT TABLE_NAME FROM QSYS2.SYSTABLES WHERE TABLE_SCHEMA = 'ACMEDEV'"

    async def call(i: int) -> str:
        env = await toolkit.run_sql(sql, agent=agent, run_context=run_context)
        assert env.ok, env
        return str(env)

    async def call_1000(i: int) -> str:
        env = await toolkit.run_sql(
            "SELECT * FROM ACMEDEV.ORDERS FETCH FIRST 1000 ROWS ONLY",
            agent=agent,
            run_context=run_context,
        )
        assert env.ok, env
        return str(env)

    out = [await timed_serial("dispatch_small", call, iters)]
    out.append(await timed_concurrent("dispatch_small_c8", call, max(iters, 800), 8))
    out.append(await timed_serial("dispatch_1000_rows", call_1000, min(iters, 300)))
    await close_all_pools()
    return out


# A real job, scaled down 4x from the live figures in 23f0e9d (sign-on plus
# first statement ~760 ms, a warm statement ~37 ms): same ratio, quicker runs.
SIGN_ON_S, STATEMENT_S = 0.19, 0.009


async def sc_burst(daemon: Daemon, iters: int) -> list[dict]:
    """Eight calls at once on a pool with one warm job, and on a cold pool,
    against a daemon whose sign-ons and statements take a real job's time."""
    proc, slow = start_daemon(
        daemon.pin is not None,
        "--sign-on-delay",
        str(SIGN_ON_S),
        "--sql-delay",
        str(STATEMENT_S),
    )
    out = []
    try:
        server = server_for(slow)
        for label, warm in (("burst8_on_1_warm_job", 1), ("burst8_cold_pool", 0)):
            walls: list[int] = []
            for i in range(min(iters, 20)):
                key = f"bench-{label}-{i}"
                pool = get_pool(server, key=key, max_size=8, lookup_as="bench")
                if warm:
                    await pool.execute("SELECT")  # one signed-on, primed job

                async def one(pool: MapepirePool = pool) -> None:
                    t0 = time.perf_counter_ns()
                    await pool.execute(
                        "SELECT", max_rows=1001, page_size=1001, max_result_bytes=FULL
                    )
                    walls.append(time.perf_counter_ns() - t0)

                await asyncio.gather(*(one() for _ in range(8)))
                await close_pool(key)
            res = summarize(label, walls, None, len(walls))
            res["max_us"] = round(max(walls) / 1000, 1)
            out.append(res)
    finally:
        proc.terminate()
        proc.wait()
    return out


async def sc_shutdown(daemon: Daemon, iters: int) -> list[dict]:
    """close_all_pools with 32 pools × 2 idle jobs, and with calls in flight."""
    runs: list[int] = []
    inflight: list[int] = []
    for _ in range(5):
        servers = [server_for(daemon, user=f"S{i:02d}") for i in range(32)]
        for s in servers:
            p = get_pool(s, key=f"shut:{s.user}", max_size=2, lookup_as="bench")
            await p.warm(2)
        t0 = time.perf_counter_ns()
        await close_all_pools()
        runs.append(time.perf_counter_ns() - t0)
        # In flight: 8 calls sleeping 0.2 s on one pool.
        p = get_pool(servers[0], key="shut:inflight", max_size=8, lookup_as="bench")
        tasks = [asyncio.create_task(p.execute("SLEEP 0.2")) for _ in range(8)]
        await asyncio.sleep(0.05)
        t0 = time.perf_counter_ns()
        await close_all_pools()
        inflight.append(time.perf_counter_ns() - t0)
        await asyncio.gather(*tasks, return_exceptions=True)
    return [
        summarize("shutdown_32x2_idle", runs, None, len(runs)),
        summarize("shutdown_8_inflight_0.2s", inflight, None, len(inflight)),
    ]


SCENARIOS: dict[str, Callable[[Daemon, int], Awaitable[list[dict]]]] = {
    "conn": sc_conn,
    "warm": sc_warm,
    "cold": sc_cold,
    "rotation": sc_rotation,
    "lru": sc_lru,
    "many": sc_many,
    "large": sc_large,
    "dispatch": sc_dispatch,
    "shutdown": sc_shutdown,
    "burst": sc_burst,
}


async def amain(args: argparse.Namespace) -> list[dict]:
    proc, daemon = start_daemon(tls=not args.no_tls)
    results: list[dict] = []
    try:
        for name in args.scenario or list(SCENARIOS):
            fn = SCENARIOS[name]
            if args.profile == name:
                prof = cProfile.Profile()
                prof.enable()
                res = await fn(daemon, args.iters)
                prof.disable()
                buf = io.StringIO()
                pstats.Stats(prof, stream=buf).sort_stats(
                    os.environ.get("BENCH_SORT", "tottime")
                ).print_stats(30)
                print(buf.getvalue())
            else:
                res = await fn(daemon, args.iters)
            for r in res:
                print(json.dumps(r), flush=True)
            results.extend(res)
    finally:
        await close_all_pools()
        proc.terminate()
        proc.wait()
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-s", "--scenario", action="append", choices=list(SCENARIOS))
    parser.add_argument("-n", "--iters", type=int, default=1000)
    parser.add_argument("--loop", choices=("uvloop", "asyncio"), default="uvloop")
    parser.add_argument("--no-tls", action="store_true")
    parser.add_argument("--profile", choices=list(SCENARIOS))
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.loop == "uvloop":
        import uvloop

        results = uvloop.run(amain(args))
    else:
        results = asyncio.run(amain(args))
    if args.json:
        args.json.write_text(json.dumps(results, indent=1))
    assert pool_mod._pools == {}


if __name__ == "__main__":
    main()
