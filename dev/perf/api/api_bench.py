"""Time the API's catalog routes and agent runs, and count their SQL statements.

``api_bench.py [--only TEXT] [--json FILE]``. Every number is a median over
sequential requests on fresh connections. Statement counts come from
``pg_stat_statements`` in the container ``PERF_DB`` and do not vary with load
on the machine, so compare those first. Runs use a stand-in model, and at most
ten different agents at once: more would measure the Toolbox process ceiling
(``IXORA_TOOLBOX_MAX_PROCESSES``) instead of the API.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from typing import Any

from client import Client, admin, member

DB = os.environ.get("PERF_DB", "ixora-perf-db")
ROUTES = [
    ("GET /agents", "/agents", 5),
    ("GET /agents page of 20", "/agents?limit=20&page=1", 9),
    ("GET /agents:runtime", "/agents:runtime", 5),
    ("GET /agents:runtime page of 20", "/agents:runtime?limit=20&page=1", 9),
    ("GET /teams", "/teams", 5),
    ("GET /agents/{id}", "/agents/perf-0100", 15),
    ("GET /agents/{id}/runtime", "/agents/perf-0100/runtime", 15),
    ("GET /auth/me", "/auth/me", 15),
]


def sql(statement: str) -> str:
    done = subprocess.run(
        ["docker", "exec", DB, "psql", "-U", "ai", "-d", "ai", "-Atc", statement],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def statements(call: Callable[[], Any]) -> int:
    """The statements ``call`` runs, transaction control left out. The
    background pollers add up to a few."""
    sql("SELECT pg_stat_statements_reset()")
    call()
    return int(
        sql(
            "SELECT coalesce(sum(calls), 0) FROM pg_stat_statements WHERE query !~* "
            "'^(begin|commit|rollback|savepoint|release)' AND query !~ 'pg_stat'"
        )
    )


def run(client: Client, kind: str, component_id: str) -> tuple[float, int, bytes]:
    return client.send(
        "POST",
        f"/{kind}/{component_id}/runs",
        form={"message": "hello", "stream": "false"},
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default="", help="only the rows whose name has this")
    parser.add_argument("--json", type=Path, help="also write the numbers here")
    args = parser.parse_args()
    sql("CREATE EXTENSION IF NOT EXISTS pg_stat_statements")
    boss, person = admin(), member()
    results: dict[str, Any] = {}

    def row(name: str, call: Callable[[], tuple[float, int, bytes]], reps: int) -> None:
        if args.only not in name:
            return
        warm = call()
        if warm[1] >= 300:
            print(f"{name:42} HTTP {warm[1]}")
            return
        times = [call()[0] * 1000 for _ in range(reps)]
        count = statements(call)
        results[name] = {
            "ms": round(statistics.median(times), 1),
            "worst_ms": round(max(times), 1),
            "sql": count,
            "kb": len(warm[2]) // 1024,
        }
        print(
            f"{name:42} {statistics.median(times):8.1f} ms  worst {max(times):7.1f}"
            f"  {count:5} SQL  {len(warm[2]) // 1024:5} KB",
            flush=True,
        )

    for who, client in (("admin", boss), ("member", person)):
        for name, path, reps in ROUTES:
            row(f"{who}: {name}", partial(client.send, "GET", path), reps)
    row("run: agent", lambda: run(boss, "agents", "perf-0001"), 15)
    row("run: team of four", lambda: run(boss, "teams", "team-000"), 9)

    if args.only in "stall":
        waits: list[float] = []
        done = threading.Event()

        def ping() -> None:
            while not done.is_set():
                waits.append(boss.send("GET", "/health")[0] * 1000)
                time.sleep(0.005)

        pinger = threading.Thread(target=ping)
        pinger.start()
        for _ in range(3):
            boss.send("GET", "/agents")
        done.set()
        pinger.join()
        results["stall"] = {"ms": round(max(waits), 1)}
        print(f"{'worst /health while GET /agents runs':42} {max(waits):8.1f} ms")

    for at_once in (1, 8, 32):
        name = f"runs: {at_once} at once"
        if args.only not in name:
            continue
        total = max(40, at_once * 6)
        ids = [f"perf-{i % 10:04d}" for i in range(total)]
        with ThreadPoolExecutor(at_once) as pool:
            list(pool.map(lambda i: run(boss, "agents", i), sorted(set(ids))))
            start = time.perf_counter()
            answers = list(pool.map(lambda i: run(boss, "agents", i), ids))
            took = time.perf_counter() - start
        failed = sum(1 for a in answers if a[1] >= 300)
        times = sorted(a[0] * 1000 for a in answers)
        results[name] = {
            "per_second": round(total / took, 1),
            "ms": round(statistics.median(times), 1),
            "p95_ms": round(times[int(len(times) * 0.95)], 1),
            "failed": failed,
        }
        print(
            f"{name:42} {total / took:8.1f} /s  p50 {statistics.median(times):7.1f} ms"
            f"  p95 {times[int(len(times) * 0.95)]:7.1f} ms  failed {failed}/{total}",
            flush=True,
        )
    if args.json:
        args.json.write_text(json.dumps(results, indent=1) + "\n")


if __name__ == "__main__":
    main()
