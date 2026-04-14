# Phase 4 Context: CLI-Based System Health Experimentation

**Milestone:** v1.1 Agent Design Experimentation (single-phase R&D)
**Driving issue:** [ibmi-agi/ixora#87 — Seeing Like an IBM i Agent](https://github.com/ibmi-agi/ixora/issues/87)
**Status:** Not started
**Defined:** 2026-04-13

## Phase Vision

Get back to the core ideas in issue #87 and start experimenting with a CLI-based System Health agent that uses IBMiShell primitives + inline SQL skills instead of 13 curated MCP tools. Run it interactively, iterate on the skill, and migrate away from MCP for this one agent first. The rest is informal findings → next milestone's inputs.

This is **R&D, not a deliverable milestone**. Success is measured by what we learn, not by what we ship. The ~15 requirements in REQUIREMENTS.md define the minimum for the phase to be "completed enough to know whether the pattern works."

## Why Single-Phase, Not Multi-Phase

Initial scoping proposed a 5-phase milestone with harness infrastructure, pre-registered fixtures, CI guardrails, full tool audit, and a formal decision memo (42 requirements). That was over-engineering the R&D: building evaluation machinery before running experiments is the classic failure mode. Pivoted to a single focused phase: build the thing, use it, iterate, capture learnings informally. No harness, no canonical test set, no discipline automation — just the REPL, a real IBM i system, and real questions.

The deferred requirements (harness, fixtures, full audit, migration, docs) become v1.2+ candidates **if** this phase's experimentation validates they're needed.

## User's Vision (from discussion)

Priority 1: "anything we can do early on to set me up for fast iteration is priority 1"
Goal: "experiment and explore agent design principles with IBM i CLI"
Framing: "convert this to an R&D phase instead of a milestone"
Commitment: "migrate away from MCP, going back to the core ideas presented in issue 87"

## Architecture Approach

**Dual-agent coexistence, additive not replacement.** The existing `agents/system_health.py` (MCP-based, 13 tools) stays untouched. Add a parallel `agents/experimental/system_health_cli.py` with its own `AGENT_ID`, its own skill, and `IBMiCLITools` instead of MCP tools. Gate with `IXORA_ENABLE_EXPERIMENTAL=true` mirroring the existing `IXORA_ENABLE_BUILDER` pattern at `app/registry.py:130-133`.

```
agents/
├── system_health.py                  # EXISTING — unchanged (MCP, 13 tools)
├── experimental/                     # NEW
│   ├── __init__.py
│   └── system_health_cli.py          # NEW — AGENT_ID = "ibmi-system-health-cli"
agents/instructions/
└── ibmi-system-health-cli.md         # NEW mission file (30-60 lines, WHO/WHAT/WHEN only)
.agents/skills/
├── health-check/                     # EXISTING (unchanged)
└── health-check-sql/                 # NEW
    └── SKILL.md                      # SQL patterns inline, 3-5 investigations
```

**Key architecture notes:**
- **No `deep_copy`** — `deep_copy` shares MCP tools by reference and is designed for per-request model swaps, not architecture variants. Use distinct modules. Verified by reading `agno/agent/_utils.py:168-193`.
- **No team routing** — CLI variant is standalone for this phase. `teams/ibmi_team.py` untouched.
- **No tracing setup** — `setup_tracing()` is a nice-to-have that doesn't block experimentation. Use raw print debugging + REPL + Agno's per-run `RunResponse.metrics` if needed.

## IBMiShell Expansion (from 7 to ~11 tools)

**Existing primitives in `agents/tools/ibmi_cli.py`:** `run_sql`, `run_tool`, `list_schemas`, `list_tables`, `list_columns`, `describe`, `validate_sql`

**Add in this phase:**
- `run_cl(command)` — execute CL commands via `ibmi cl` or `run_sql("CALL QSYS2.QCMDEXC(...)")` fallback. Read-only structural default.
- `discover_services()` — query `QSYS2.SERVICES_INFO` to enumerate IBM i SQL Services (progressive disclosure — the "grep" for IBM i capabilities).
- `list_tools(yaml_path)` — inspect a tool YAML file and return its tool inventory (meta-introspection for the agent to understand what curated tools exist).
- `--system <name>` flag support — resolves TODO at `ibmi_cli.py:70`. Precedence: explicit flag → `IBMI_SYSTEM` env → `default:` key in config.

**NOT adding** (deferred to v1.2+ if needed):
- `run_pase` — PASE shell primitive. Adds security surface without System Health need.

## Skill Authoring Approach

**Target:** `.agents/skills/health-check-sql/SKILL.md` with SQL patterns for 3-5 key System Health investigations:

1. **System status snapshot** — `QSYS2.SYSTEM_STATUS` with `RESET_STATISTICS`, `DETAILED_INFO`
2. **Top CPU consumers** — `QSYS2.ACTIVE_JOB_INFO` filtered by CPU time
3. **Storage / ASP usage** — `QSYS2.SYSDISKSTAT` with TR-level notes
4. **Memory pressure** — page faults, pool utilization from `QSYS2.MEMORY_POOL_INFO`
5. **System values lookup** — `QSYS2.SYSTEM_VALUE_INFO` for common config (QMAXACTLVL, etc)

**Skill authoring rules:**
- SQL text inline in the skill (not references to MCP tool names)
- `# TR:` annotation where TR level matters (informal, not a full audit)
- "If this fails, try X" recovery note on each pattern
- Under 500 lines (Agent Skills spec ceiling; use references/ for heavy content if needed)
- Zero `run_tool(` references — tool-dispatch-in-disguise check

**NOT authoring** (deferred):
- `references/severity-thresholds.md` — fold severity into inline skill sections
- `references/sql-gotchas.md` — add gotcha notes inline as `# WARNING:` lines
- `references/parameter-patterns.md` — inline parameterization examples

Keep the skill flat for this phase. Derive structure from what works.

## CLI Config Integration

**Approach:** Use the `ibmi` CLI's native config model. No ConnectionsService bridge (out of scope, per PROJECT.md Key Decisions).

**Docker integration:**
```yaml
# compose.yaml — agentos-api service additions
services:
  agentos-api:
    volumes:
      - ~/.ibmi:/root/.ibmi:ro          # bind mount, read-only
    environment:
      IXORA_ENABLE_EXPERIMENTAL: "true"
      IBMI_SYSTEM: "${IBMI_SYSTEM:-}"    # optional override
      IBMI_HOST: "${IBMI_HOST:-}"        # env var fallback
      IBMI_USER: "${IBMI_USER:-}"
      IBMI_PASS: "${IBMI_PASS:-}"
```

**Credential handling:** Never commit `~/.ibmi/config.yaml`. Add `.ibmi/`, `config.yaml`, `token.json` to `.gitignore` and `.dockerignore` at phase start.

**Resolution chain (user documents, doesn't enforce in this phase):**
1. `--system <name>` explicit flag
2. `IBMI_SYSTEM` env var
3. `default:` key in `~/.ibmi/config.yaml`
4. Single system in config
5. Legacy `DB2i_HOST` / `DB2i_USER` / `DB2i_PASS` env vars

## Open Questions to Resolve Early

These are fast empirical tests that must happen at phase start, not deferred:

1. **Does `ibmi` CLI support `run_cl` natively, or wrap `QCMDEXC`?** — 15 min: `ibmi cl "DSPSYSVAL QMODEL" --format json`. If no native support, `run_cl` primitive wraps `run_sql("CALL QSYS2.QCMDEXC(?)")`.

2. **Does `ibmi` CLI honor `--system <name>`?** — 10 min: test `ibmi sql "SELECT 1" --system dev` against a two-system config.

3. **Does the Docker bind mount pattern work?** — 30 min: mount `~/.ibmi` into `agentos-api`, run `docker exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1"`, confirm it picks up mounted config. Then test env-var fallback without mount.

4. **Does `Skills.reload()` propagate in Agno without rebinding `agent.skills`?** — 10 min. Determines REPL workflow: can you edit the skill file and re-run without restarting the REPL, or do you need to reload the CLI agent between iterations?

Answers to these questions should be captured in the phase's research/plan artifacts, not lost.

## Critical Tripwires (Manual Discipline)

Since this phase does NOT automate guardrails, the developer must watch for:

1. **Skills that are tool-dispatch in disguise** — grep the skill for `run_tool(` or YAML tool names; SQL text only.
2. **`shell=True` in subprocess calls** — `run_cl` and `run_sql` use list-of-args with `shell=False`. Check before merging.
3. **TR-level column mismatches** — if a SQL pattern references a column that's `NULL` on the target system, it's likely a TR mismatch. Add `describe_object` before `run_sql` against unfamiliar QSYS2 views.
4. **Credential leaks** — `git status` and `git diff` before every commit. `.gitignore` is the safety net but not the only line of defense.
5. **Scope creep into other agents** — if this phase starts touching `security_assistant.py`, `text2sql.py`, etc., stop and ask whether that work belongs in v1.2 instead.

## Research Reference

Four research streams were produced for this phase scope (before the pivot to R&D framing). The research is still relevant and should inform planning:

- **`.planning/research/SUMMARY.md`** — executive synthesis, key findings, recommended approach (ignore the 5-phase structure — v1.1 is single-phase now)
- **`.planning/research/STACK.md`** — what Agno already ships (all of it), zero new packages needed
- **`.planning/research/FEATURES.md`** — skills revolution context, Anthropic Agent Skills spec, Claude Code reference
- **`.planning/research/ARCHITECTURE.md`** — dual-agent coexistence pattern, why not `deep_copy`, CLI bind mount approach
- **`.planning/research/PITFALLS.md`** — 26 pitfalls documented; most discipline-automation pitfalls don't apply to R&D phase but technical pitfalls (SQL injection, TR-level, credentials, tool-dispatch skills) still matter

Key research findings worth re-reading before planning:
- Agno ships every primitive needed (`LocalSkills`, `Skills.reload()`, `RunMetrics`) — zero new Python packages for the lean scope
- Use distinct modules, NOT `deep_copy` (verified by reading `agno/agent/_utils.py:168-193`)
- Coexistence precedent exists in `IXORA_ENABLE_BUILDER` at `app/registry.py:130-133`

## What Success Looks Like

At phase completion:

- ✅ `uv run python cli.py --agent system-health-cli` works and answers 3 canonical System Health questions
- ✅ The answers are visibly generated via CLI primitives + skill SQL patterns (not MCP tools)
- ✅ At least one skill iteration happened based on what worked or didn't
- ✅ Informal findings captured in `.planning/experiments/` (2-3 observations minimum)
- ✅ No disruption to existing MCP-based System Health agent or team routing
- ✅ Developer has enough information to decide for v1.2: "keep MCP / adopt CLI broadly / hybrid"

## Next Step

Run `/gsd-plan-phase 4` to generate the execution plan (task breakdown, dependency ordering, success criteria per task). The plan phase can optionally open with a 30-minute empirical verification block for the 4 open questions above before committing to the full task list.
