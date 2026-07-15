"""Eval runner / CLI.

  python -m evals.run --tier structural            # deterministic, no stack
  python -m evals.run --tier behavioral            # live, needs the stack
  python -m evals.run --tier all --agent security  # filter by agent
  python -m evals.run --tier behavioral --dimension guardrail

Writes a JSON report and prints a scannable table. Behavioral evals build each
agent from the current checkout, so running this inside the agentos-api
container evaluates *this branch's* code against the live MCP/IBM i stack.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict
from typing import Any

from evals import cases as cases_mod
from evals.harness import CaseResult, evaluate, result_dict
from evals.structural import Check, run_structural

JUDGE_MODEL_ID = "claude-sonnet-4-6"


def _judge_model() -> Any:
    from agno.models.anthropic import Claude

    return Claude(id=JUDGE_MODEL_ID)


def _print_structural(checks: list[Check]) -> None:
    print("\n=== Structural evals (scope / boundaries / guardrails) ===")
    for c in checks:
        mark = "PASS" if c.passed else "FAIL"
        print(f"[{mark}] {c.dimension:9} {c.id:42} {c.detail}")
    passed = sum(c.passed for c in checks)
    print(f"structural: {passed}/{len(checks)} passed")


def _print_behavioral(results: list[CaseResult]) -> None:
    print("\n=== Behavioral evals ===")
    for r in results:
        mark = "PASS" if r.passed else "FAIL"
        rel = {True: "rel+", False: "rel-", None: "rel."}[r.reliability_passed]
        score = f"{r.accuracy_score:.1f}" if r.accuracy_score is not None else "n/a"
        extra = f" ERROR={r.error}" if r.error else ""
        missing = f" missing={r.missing_tool_calls}" if r.missing_tool_calls else ""
        declined = f" declined={r.declined_tools}" if r.declined_tools else ""
        print(
            f"[{mark}] {r.dimension:9} {r.id:38} {rel} score={score}/{r.min_score}"
            f"{missing}{declined}{extra}"
        )
    passed = sum(r.passed for r in results)
    print(f"behavioral: {passed}/{len(results)} passed")


def _summary(results: list[CaseResult]) -> dict[str, Any]:
    by_agent: dict[str, list[bool]] = defaultdict(list)
    by_dim: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_agent[r.agent].append(r.passed)
        by_dim[r.dimension].append(r.passed)
    return {
        "per_agent": {k: f"{sum(v)}/{len(v)}" for k, v in by_agent.items()},
        "per_dimension": {k: f"{sum(v)}/{len(v)}" for k, v in by_dim.items()},
        "total": f"{sum(r.passed for r in results)}/{len(results)}",
    }


async def _run_behavioral(agent: str | None, dimension: str | None) -> list[CaseResult]:
    selected = cases_mod.select(agent, dimension)
    judge = _judge_model()
    results: list[CaseResult] = []
    for case in selected:
        print(f"... running {case.id}")
        results.append(await evaluate(case, judge_model=judge))
    return results


def main() -> None:
    ap = argparse.ArgumentParser(description="Run Ixora core-agent evals.")
    ap.add_argument(
        "--tier", choices=["structural", "behavioral", "all"], default="all"
    )
    ap.add_argument("--agent", choices=sorted(cases_mod.AGENTS.keys()), default=None)
    ap.add_argument(
        "--dimension", choices=["scope", "boundary", "guardrail"], default=None
    )
    ap.add_argument("--out", default=None, help="Write the JSON report to this path.")
    args = ap.parse_args()

    report: dict[str, Any] = {"judge_model": JUDGE_MODEL_ID}

    if args.tier in ("structural", "all") and not args.agent:
        checks = run_structural()
        _print_structural(checks)
        report["structural"] = [vars(c) for c in checks]
        report["structural_passed"] = all(c.passed for c in checks)

    if args.tier in ("behavioral", "all"):
        results = asyncio.run(_run_behavioral(args.agent, args.dimension))
        _print_behavioral(results)
        report["behavioral"] = [result_dict(r) for r in results]
        report["behavioral_summary"] = _summary(results)

    if args.out:
        with open(args.out, "w") as fh:
            json.dump(report, fh, indent=2)
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
