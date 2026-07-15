"""Ixora core-agent evaluation framework.

Two tiers, both grounded in Agno's eval primitives:

- ``structural`` — deterministic, construction-time checks (no model, no
  stack). Asserts the *scope*, *boundary*, and *guardrail* invariants that
  live in code: curated toolset scope, HITL confirmation registration,
  fail-closed scoping, demo-toolset exclusion, write-tool refusal. Safe to
  run in CI.
- ``harness`` + ``cases`` — behavioral evals. Each case runs an agent
  one-shot against the live stack (read-only: only SELECT-class SQL is
  auto-confirmed, everything else is declined) and grades it with
  ``ReliabilityEval`` (did the expected tool calls happen?) and
  ``AccuracyEval`` (did the behavior match the rubric?).

Run:  ``python -m evals.run --tier all``  (see run.py for filters).
"""
