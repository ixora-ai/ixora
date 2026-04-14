# Phase 4 Reviews: Scope Tightening

**Source:** User scope clarification (direct, inline via `/gsd-plan-phase 4 --reviews`)
**Date:** 2026-04-13
**Context:** Previous planning session produced 6 plans covering all 15 REQ IDs but the user found the decomposition too sprawling. This review narrows plans to a lean 2-plan structure while preserving all 15 requirements.

## User Feedback (Verbatim)

> This phase scope is strictly for building the ibmi cli toolset to be lightweight and robust, then building the experimental system health agent with ibmi cli instead of MCP

## Interpretation

The user's **"strictly"** is the load-bearing word. Phase 4 has exactly two core deliverables, in this order:

1. **ibmi CLI toolset** — lightweight and robust. Expand `IBMiCLITools` from 7 → ~11 primitives with the `run_cl`, `discover_services`, `list_tools`, and `--system` flag additions. Quality bar: **lightweight** (no ceremony, no over-engineering) and **robust** (no `shell=True`, no credential leaks, no TR-level surprises).

2. **Experimental System Health agent** — uses ibmi CLI instead of MCP. Fresh `Agent(...)` with its own `AGENT_ID`, gated behind `IXORA_ENABLE_EXPERIMENTAL`, coexisting alongside the existing MCP-based `agents/system_health.py` without interfering.

**User decision (confirmed via AskUserQuestion):** Fold SKL-01..03 (skill authoring) and EXP-01..02 (findings capture) into the 2 core plans as support tasks, not as separate plans. All 15 REQ IDs are preserved — the decomposition is the only thing that changes.

## What Changes vs Previous Plan

| Before (6 plans) | After (2 plans) |
|------------------|-----------------|
| Plan 01 — Empirical baseline (standalone) | Folded into Plan 01 as first task |
| Plan 02 — IBMiShell expansion | → New Plan 01 core |
| Plan 03 — Docker config integration | Folded into Plan 01 |
| Plan 04 — health-check-sql skill authoring | Folded into Plan 02 as skill task |
| Plan 05 — Experimental agent + registry gate | → New Plan 02 core |
| Plan 06 — REPL exploration & findings | Folded into Plan 02 as final task (human-verify checkpoint) |

**4 waves → 2 waves.** Wave 1 = CLI toolset. Wave 2 = Agent (depends on CLI toolset).

## Target Structure

### Plan 01 — IBMiShell CLI toolset (lightweight + robust)

**Requirements:** SHELL-01, SHELL-02, SHELL-03, SHELL-04, SHELL-05, SHELL-06 (all 6)
**Wave:** 1
**Autonomous:** true
**Files modified:** `agents/tools/ibmi_cli.py`, `compose.yaml`, `.gitignore`, `.dockerignore`, `.planning/experiments/open-questions.md` (or inline)

**Tasks (target ~4):**
1. Empirical verification (4 open questions from CONTEXT.md) + credential safety baseline (`.gitignore`/`.dockerignore` for `.ibmi/`/`config.yaml`/`token.json`). Captures findings inline, no separate ceremony.
2. Expand `IBMiCLITools`: add `run_cl`, `discover_services`, `list_tools`, `--system` flag. One file, one task, all 4 primitives. No `shell=True`, list-of-args subprocess, read-only structural default.
3. Docker config integration: `compose.yaml` adds `~/.ibmi:/root/.ibmi:ro` bind mount + env-var fallback + `IXORA_ENABLE_EXPERIMENTAL` default.
4. Validation: `uv run ruff check agents/tools/ibmi_cli.py`, `uv run mypy agents/tools/ibmi_cli.py --config-file pyproject.toml`, `docker compose restart agentos-api`, `docker exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1"` to verify the mount works.

**Quality gate for "lightweight + robust":**
- Keep `ibmi_cli.py` additions under ~150 lines of new code
- Every new primitive has a docstring with security note
- Zero `shell=True` in the file (grep check)
- Parameterized SQL only (no f-string SQL construction)

### Plan 02 — Experimental System Health agent with CLI tools

**Requirements:** AGT-01, AGT-02, AGT-03, AGT-04, SKL-01, SKL-02, SKL-03, EXP-01, EXP-02 (all 9)
**Wave:** 2
**Depends on:** [01]
**Autonomous:** false (contains human-verify REPL checkpoint)
**Files modified:** `agents/experimental/__init__.py`, `agents/experimental/system_health_cli.py`, `agents/instructions/ibmi-system-health-cli.md`, `.agents/skills/health-check-sql/SKILL.md`, `app/registry.py`, `cli.py`, `.planning/experiments/observations.md`

**Tasks (target ~5):**
1. Minimal `health-check-sql` skill authoring: `.agents/skills/health-check-sql/SKILL.md` with 3 SQL patterns (system status, top CPU consumers, QMAXACTLVL lookup). **Lean skill** — 150-300 lines max, inline SQL text, zero `run_tool(` references, zero named MCP tool references. Informal `# TR:` annotations where relevant.
2. Create `agents/experimental/__init__.py` + `agents/experimental/system_health_cli.py`: fresh `Agent(...)` with `AGENT_ID = "ibmi-system-health-cli"` at module level, NOT `deep_copy`, uses `IBMiCLITools` (from Plan 01) + the new skill.
3. Create mission file `agents/instructions/ibmi-system-health-cli.md` (30-60 lines, WHO/WHAT/WHEN only).
4. Wire the gate: add `IXORA_ENABLE_EXPERIMENTAL` check in `app/registry.py` mirroring `IXORA_ENABLE_BUILDER` at lines 130-133. Register in `_STANDALONE_AGENT_MODULES`. Do NOT touch `teams/ibmi_team.py`. Add `cli.py` entry for `--agent system-health-cli`.
5. **Human-verify checkpoint:** Run `uv run python cli.py --agent system-health-cli` against 3 canonical questions (CPU load, storage consumers, QMAXACTLVL), iterate skill once based on what worked/didn't, write 2-3 observations to `.planning/experiments/observations.md`. Marked `autonomous: false`, pauses for human.

**Quality gate for the agent:**
- `AGENT_ID` is module-level string (AST-extractable)
- Registered in `_STANDALONE_AGENT_MODULES` NOT `_IBMI_AGENT_MODULES` (no auto-injected knowledge deps)
- No `deep_copy` anywhere in the new module (grep check)
- `agents/system_health.py` UNMODIFIED (MCP agent preserved)
- `teams/ibmi_team.py` UNMODIFIED (AGT-04)
- Skill has zero named MCP tool references (tool-dispatch-in-disguise check)

## Design Decisions to Honor (from CONTEXT.md, unchanged)

These are all preserved — only the plan decomposition changes:

1. **Distinct modules, NOT `deep_copy`** — verified against `agno/agent/_utils.py:168-193`
2. **Coexistence pattern** — mirror `IXORA_ENABLE_BUILDER` at `app/registry.py:130-133`
3. **No team routing integration** — CLI variant is standalone
4. **No tracing setup** — raw print + REPL + `RunResponse.metrics` is enough for R&D
5. **Credential safety first** — `.gitignore`/`.dockerignore` entries BEFORE any credential-touching code
6. **Empirical checks at phase start** — the 4 open questions from CONTEXT.md are resolved in Plan 01 Task 1, not deferred

## Threat Model (preserved from previous plan)

Every plan still needs a `<threat_model>` block with STRIDE register. Key surfaces:

- `run_cl` subprocess → command injection (mitigate: list-of-args, `shell=False`, grep tripwire)
- `~/.ibmi/config.yaml` → credential leak (mitigate: `.gitignore`/`.dockerignore` in Task 1, read-only mount)
- Skill patterns → SQL injection if interpolated (mitigate: SQL text is STATIC in skill, agent uses `run_sql(sql, params)` with named parameters only)
- `deep_copy` trap → shared MCP state (mitigate: grep check for `deep_copy` in `system_health_cli.py`, exit 1)
- Team routing pollution → AGT-04 regression (mitigate: `teams/ibmi_team.py` UNMODIFIED, grep tripwire)

## Success Criteria (from ROADMAP, unchanged)

1. `uv run python cli.py --agent system-health-cli` answers 3 canonical System Health questions coherently
2. Answers use SQL from the skill, NOT curated MCP tools (visible in trace)
3. Developer iterated on the skill at least once based on what worked/didn't
4. The experimental variant does NOT interfere with the existing MCP agent or team routing
5. 2-3 written observations captured in `.planning/experiments/`

## Instructions for Replanner

1. **Delete the existing 6 plan files** (04-01 through 04-06) — they will be replaced, not edited.
2. **Create exactly 2 plans** matching the target structure above.
3. **Preserve all 15 REQ IDs** distributed as shown.
4. **Keep Plan 01 wave 1, Plan 02 wave 2.**
5. **Every task still needs `<read_first>`, `<acceptance_criteria>`, `<action>` with concrete values, and per-plan `<threat_model>`** — the deep-work rules don't relax.
6. **Plan 02 is `autonomous: false`** because of the human-verify REPL checkpoint task.
7. **Previous plans are committed at 676b092** — you can read them for context on what tasks were in each, but restructure aggressively. Do not copy plan structures verbatim.

The goal is **lean + complete**: same requirement coverage, half the plan files, tighter focus.
