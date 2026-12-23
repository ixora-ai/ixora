"""Apply N agents and T teams of four through the API: ``seed.py N [T]``.

Each agent has eight SQL tools on the stored connection ``shop`` (a ``postgres``
connection the README creates). Learning is off, so a run makes no embedding
call. Ids are ``perf-0000``..., ``team-000``...; an unchanged apply is a no-op.
"""

from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from client import admin


def tool(number: int) -> dict[str, Any]:
    return {
        "type": "postgres-sql",
        "source": "shop",
        "description": f"Order query {number}: one order, its total and its status.",
        "statement": f"SELECT * FROM orders WHERE order_id = $1 AND {number} = {number}",
        "parameters": [
            {
                "name": "order_id",
                "type": "integer",
                "description": "The order number.",
            }
        ],
    }


def agent(number: int) -> dict[str, Any]:
    return {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": f"perf-{number:04d}",
        "name": f"Perf {number:04d}",
        "description": f"Benchmark agent {number}",
        "instructions": "Look an order up before you say anything about it.\n" * 20,
        "learning": False,
        "sources": {"shop": {"type": "postgres", "connection": "shop"}},
        "tools": {"get_order": tool(0), **{f"q{i}_orders": tool(i) for i in range(7)}},
    }


def main() -> None:
    agents = int(sys.argv[1])
    teams = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    client = admin()

    def apply(number: int) -> float:
        start = time.perf_counter()
        client.json("POST", "/manifests:apply", {"manifest": agent(number)})
        return time.perf_counter() - start

    start = time.perf_counter()
    with ThreadPoolExecutor(4) as pool:
        took = sorted(pool.map(apply, range(agents)))
    print(
        f"{agents} agents in {time.perf_counter() - start:.1f} s "
        f"(p50 {took[len(took) // 2] * 1000:.0f} ms an apply)"
    )
    for number in range(teams):
        members = [f"perf-{(number * 4 + i) % agents:04d}" for i in range(4)]
        team = {
            "apiVersion": "ixora/v3",
            "kind": "Team",
            "id": f"team-{number:03d}",
            "name": f"Team {number:03d}",
            "instructions": "Pick the member that knows the order.",
            "members": members,
        }
        client.json("POST", "/teams:apply", {"manifest": team})


if __name__ == "__main__":
    main()
