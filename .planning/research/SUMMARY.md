# Project Research Summary — v1.1 Agent Design Experimentation

**Project:** Ixora v1.1 — Agent Design Experimentation Milestone
**Domain:** R&D infrastructure for IBM i CLI-based agent design (skills + primitives + harness composition)
**Researched:** 2026-04-13
**Confidence:** HIGH on stack, architecture, and process pitfalls; MEDIUM on novel technical details (hot-reload semantics, CLI-in-container)
**Driving issue:** [ibmi-agi/ixora#87 — Seeing Like an IBM i Agent](https://github.com/ibmi-agi/ixora/issues/87)

## Executive Summary

All four research streams converge on a single thesis: **the entire v1.1 toolkit is already installed, and the work is wiring it together in a specific order — not adding new technology, not choosing a framework, not standing up an eval platform.** Agno 2.5.14 already ships `Skills` (progressive disclosure), `AccuracyEval`/`ReliabilityEval`/`PerformanceEval` (the A/B harness), `setup_tracing()` (one-line OTel), and `RunMetrics` (per-run tokens/cost/TTFT) — every capability the milestone needs. The skills format that issue #87 proposes is the [Anthropic Agent Skills open spec](https://agentskills.io/specification), now adopted by Claude Code, Codex, Gemini, GitHub Copilot, Cursor, Microsoft Agent Framework, Spring AI, and Agno itself. The composition model is industry standard — v1.1's job is to build the iteration infrastructure that makes it cheap to test variations of it against real IBM i questions, not to validate that the model works.

The recommended approach is **additive, not replacement**: build a second System Health agent in `agents/experimental/system_health_cli.py` with its own `AGENT_ID` and its own `health-check-sql` skill, alongside the existing MCP-based agent which is untouched. Ship a ~150-line Python harness script (`scripts/harness/compare.py`) that runs both variants against a pre-registered 20-question fixture set, captures trajectories, and produces side-by-side diffs. Zero deletions, zero MCP retirement, zero team-coordinator changes, zero new Python dependencies. The pattern is the outcome of this milestone — the data from the harness drives v1.2 decisions.

The primary risks are not technical; they are scope and discipline. **Scope creep into other agents** (Security has the biggest tool count → biggest migration temptation) is the #1 documented cause of R&D overrun. **Iterating on vibes** without a pre-registered fixture set produces decisions that feel good but lack evidence. **Harness over-engineering** builds a beautiful framework while no experiments actually run. **Premature commitment** ships the first skill that works. Mitigation is structural: a one-agent CI allowlist, a pre-registered 20-question fixture set before any authoring begins, an explicit 2-day time box on harness infrastructure, and a numeric success threshold that must be met before the v1.2 decision memo can be written.

## The One Success Criterion

All four researchers independently validated the same metric:

> **"Edit a skill, see whether it helps, in under 2 minutes, against a fixed canonical 20-question fixture set."**

This is THE milestone success metric. If the harness can do this on day 7, v1.1 succeeds; every other feature is a distraction. It constrains:

- **Harness scope** — must be in-process Python (no HTTP round-trip, no container restart) to hit the 2-minute budget
- **Fixture set size** — 20 questions is large enough for signal, small enough to run in ~2 minutes serially
- **Iteration loop** — `edit SKILL.md → run harness → read diff → append finding → repeat`
- **Anti-over-engineering** — anything that slows the loop below 2 minutes is rejected regardless of technical merit

## Key Findings

### Verified Stack Baseline (HIGH confidence)

**Zero new Python packages required for P0.** Every capability is either already in `pyproject.toml` or ships with `agno 2.5.14`:

| Capability | How | Status |
|---|---|---|
| Skills with progressive disclosure | `agno.skills.LocalSkills` (Anthropic Agent Skills spec) | Already imported in `agents/system_health.py` |
| LLM-as-judge accuracy scoring | `agno.eval.AccuracyEval` | Zero install; override `o4-mini` default with Anthropic Claude judge |
| Tool-call trajectory validation | `agno.eval.ReliabilityEval` (v2.5.13, Apr 2026) | **The critical primitive for issue #87's core claim** — asserts which tools were called with which argument patterns |
| Runtime/memory/p95 metrics | `agno.eval.PerformanceEval` | Zero install |
| OpenTelemetry tracing → PostgreSQL | `agno.tracing.setup_tracing(db)` | One line in `app/factory.py` |
| Per-run tokens/cost/TTFT | `RunResponse.metrics` (already populated) | Read and serialize |
| A/B matrix runner | `pytest.mark.parametrize` | Already installed |
| Subprocess with retry | stdlib `subprocess.run` + `tenacity 9.1.2` | Both installed |
| Skill hot-reload | `Skills.reload()` (explicit, not automatic) | Implemented in Agno source; **needs 10-min empirical test** |

**P1 optional:** `langfuse >=3.0` if Agno's DB-backed traces prove unusable. **Rejected:** Braintrust/LangSmith/Phoenix/Inspect AI/DeepEval/RAGAS/wandb — cover the same ground but add dependencies and cost weeks for R&D.

### Must-Have Features (P1 Iteration Unblockers)

1. **IBMiShell primitive expansion (7 → ~12 tools)** — add `run_cl`, `run_pase`, `discover_services`, `list_tools`. No filesystem primitives.

2. **CLI config integration** — Docker bind-mount `~/.ibmi/config.yaml` (read-only); honor `IBMI_SYSTEM` env; resolve the `--system` flag TODO in `ibmi_cli.py:70`. Explicitly **does not** bridge ConnectionsService.

3. **Canonical fixture set** — 20 System Health questions in JSONL with `id`, `prompt`, `category` (5 happy / 5 edge / 5 failure / 5 multi-step). Pre-registered before skill authoring. Stored at `tests/fixtures/system_health.jsonl`.

4. **Variant runner + trajectory capture** — ~150-line Python script under `scripts/harness/compare.py`. Runs N variants against M fixtures, captures trajectory, tokens, latency, answer. Each row records `git_sha`, `model_id`, `variant_id`.

5. **Side-by-side diff viewer** — static HTML generator matching Anthropic's `skill-creator` reference workflow.

6. **Aggregate metrics report** — per-variant mean/median/stddev on tokens, tool calls, latency, human quality (1-5).

7. **Findings log** — `.planning/experiments/log.md` (append-only) + `.planning/experiments/failures.md` (non-empty by Phase 4).

### Anti-Features (Explicit Don't-Build List)

All four researchers agreed:

- **No migrating other agents** — deferred to v1.2+
- **No full 177-tool audit** — only System Health's 13 tools
- **No ConnectionsService ↔ CLI auth bridge** — permanent out-of-scope
- **No `AGENT_DESIGN.md` rewrite** — v1.2+
- **No filesystem primitives** in IBMiShell — database shell, not coding shell
- **No custom skill format** — use Agno's `LocalSkills` (Anthropic open spec)
- **No new abstraction over Agno's Tool/Toolkit/Agent classes**
- **No LLM-as-judge for v1.1 grading** — regex + human grading
- **No cross-model comparison** — pin `claude-sonnet-4-6` across all variants
- **No AgentOS endpoint for harness** — pure Python script only
- **No live uvicorn hot-reload** — CLAUDE.md unambiguous about unreliability
- **No Braintrust/LangSmith/Phoenix/Inspect AI** — wrong fit for local R&D
- **No CrewAI/AutoGen/LangGraph switch** — zero R&D value

### Architecture Approach (Dual-Architecture Coexistence)

**The v1.1 architecture is additive: one codebase, one registry, two agents side-by-side.**

```
agents/
├── system_health.py                  # EXISTING — AGENT_ID = "ibmi-system-health" (MCP, 13 tools)
├── experimental/                     # NEW
│   ├── __init__.py
│   └── system_health_cli.py          # NEW — AGENT_ID = "ibmi-system-health-cli"
agents/instructions/
└── ibmi-system-health-cli.md         # NEW mission file (30-60 lines)
.agents/skills/
├── health-check/                     # EXISTING (unchanged)
└── health-check-sql/                 # NEW (SQL patterns + references/)
    ├── SKILL.md                      # 200-400 lines
    └── references/
        ├── severity-thresholds.md
        ├── sql-gotchas.md            # TR-level, RESET_STATISTICS, CCSID
        └── parameter-patterns.md
scripts/harness/
├── compare.py                        # NEW entry point (~150 LOC)
├── runner.py                         # async variant invocation
├── trace.py                          # Agno RunOutput → trajectory extraction
├── diff.py                           # side-by-side rendering
└── store.py                          # JSONL + markdown artifacts
tests/fixtures/
└── system_health.jsonl               # 20 canonical questions
```

**Major components:**
1. **Experimental agent module** — new file, own `AGENT_ID`, imports `IBMiCLITools` directly. Gated with `IXORA_ENABLE_EXPERIMENTAL` env var mirroring existing `IXORA_ENABLE_BUILDER` pattern at `app/registry.py:130-133`.
2. **IBMiShell expansion** — `agents/tools/ibmi_cli.py` grows 7 → ~12 tools. Pure subprocess wrapper with `tenacity` retry.
3. **Skills via existing Agno `LocalSkills`** — zero Agno changes.
4. **CLI config bootstrap** — bind mount `~/.ibmi` → `/root/.ibmi` read-only; `IBMI_SYSTEM` passthrough.
5. **Harness script** — standalone Python, reuses `cli.py:load_agent`, writes to `.planning/experiments/`. **In-process, not HTTP** — dodges uvicorn reload unreliability.

**Why not `deep_copy`?** `deep_copy` shares MCP tools by reference, blocks registry insertion if `AGENT_ID` isn't nulled, designed for per-request model swaps — not architecture forking. Use distinct modules.

### Critical Pitfalls (The 7 That Matter Most for Planning)

1. **Scope creep into other agents** — Enforce via CI allowlist check that fails PRs touching files outside v1.1 scope on v1.1 branches.

2. **Iterating on vibes** — JSONL logger + model/git_sha recording mandatory in Phase 1.

3. **Harness over-engineering** — **2-day time box on harness infrastructure. MVP ~150 LOC. Harness work forbidden after Phase 1 except bugfixes.**

4. **SQL/command injection via `run_cl`/`run_pase`** — `shell=True` lint rule, list-of-args only, `--read-only` default, CL allowlist, PASE input validation.

5. **Model writes wrong SQL due to TR-level column differences** — Mandatory `describe_object` before `run_sql` against QSYS2 views, TR-level check at startup, `# TR:` annotation required in skills.

6. **Credentials leaking into Git or Docker images** — `.gitignore` + `.dockerignore` + pre-commit hook blocking `.ibmi/`, `config.yaml`, `token.json`. Bind mount never copy.

7. **Skills that are tool-dispatch tables in disguise** — Zero `run_tool`/named-tool references in any skill. Pre-commit grep rule enforces.

**Also required structural defenses:**
- Harness records git SHA per run (defeats stale-code bugs)
- Harness asserts model consistency (refuses to run if variants use different models)
- `AGENT_ID` is plain string literal — AST lint rule enforces
- `failures.md` mandatory and non-empty by Phase 4

## Implications for Roadmap

### Phase 1: Harness + Fixtures + Guardrails (Foundation)

**Goal:** Build the minimum viable iteration loop and lock in scope/measurement discipline before any skill or agent work begins.

**Delivers:**
- `scripts/harness/compare.py` + `runner.py` + `trace.py` + `diff.py` + `store.py` (~150 LOC total, hard budget)
- `tests/fixtures/system_health.jsonl` — 20 pre-registered questions (5/5/5/5 distribution)
- `.planning/experiments/log.md` + `failures.md` (format docs)
- CI allowlist check (fails PRs outside v1.1 scope)
- AST lint rule for `AGENT_ID = <literal>`
- `.gitignore` + `.dockerignore` entries for `.ibmi/`, `config.yaml`, `token.json`
- JSONL schema with `git_sha`, `model_id`, `variant_id`, `tokens_in`, `tokens_out`, `tool_calls`, `duration_ms`, `response`, `human_quality`
- One demonstrable comparison run against existing MCP agent

**Success criteria:**
- Harness runs single fixture against one variant in under 15 seconds cold
- Harness infrastructure total LOC under 500
- CI allowlist blocks test PR touching `security_assistant.py`
- One complete comparison run recorded before Phase 2 starts

**Avoids pitfalls:** #1, #2, #3, plus structural defenses for #15, #16, #18, #26

### Phase 2: CLI Config + IBMiShell Expansion (Primitives Layer)

**Goal:** Wire the `ibmi` CLI into `agentos-api` and grow `IBMiCLITools` from 7 to ~12 tools.

**Delivers:**
- `compose.yaml` changes: `~/.ibmi` bind mount (read-only), `IXORA_ENABLE_EXPERIMENTAL=true`, `IBMI_SYSTEM` passthrough
- **Empirical verification** (critical checkpoint): `docker exec agentos-api ibmi sql "SELECT 1 FROM SYSIBM.SYSDUMMY1" --format json` works with mounted config and env-only
- `agents/tools/ibmi_cli.py` additions: `run_cl`, `run_pase`, `discover_services`, `list_tools`
- Resolved `--system` flag TODO (`ibmi_cli.py:70`)
- Rich docstrings on all 12 tools (self-introspectable via `list_tools`)
- Startup health check: `ibmi ping` logged on boot
- Pinned `ibmi` CLI version in Dockerfile
- `docs/cli-agents.md`
- Security hardening: `shell=True` lint rule, `--read-only` structural default, `run_cl` allowlist, `run_pase` validation

**Success criteria:**
- `agentos-api` boots with `ibmi ping` logged successfully
- All 12 tools return `{"ok": true, ...}` for smoke test
- `list_tools` returns all 12 with docstrings
- CI `shell=True` lint blocks test PR adding `subprocess.run(..., shell=True)`
- `describe_object` → `run_sql` flow works against `QSYS2.SYSTEM_STATUS`

**Avoids pitfalls:** #3 (command injection), #12 (CLI binary), #13 (credentials), #20 (CLI format drift), #21 (partial output)

**Research flag:** POSSIBLE RESEARCH — **Phase 2 opens with 30-minute empirical test** on CLI-in-Docker bind mount + env-var fallback.

### Phase 3: Tool Audit + Skill Authoring (Procedural Knowledge Layer)

**Goal:** Classify System Health's 13 MCP tools, author `health-check-sql/SKILL.md` with TR-annotated SQL patterns.

**Delivers:**
- `.planning/audit/system-health-tools.md` — 13-row classification table
- **Layer boundaries doc** (`.planning/v1.1/layer-boundaries.md`) — defines instructions vs skills vs tools with concrete examples
- `.agents/skills/health-check-sql/SKILL.md` — 200-400 lines, SQL patterns inline, TR annotations on every SQL block, recovery clauses on every pattern
- `.agents/skills/health-check-sql/references/severity-thresholds.md`
- `.agents/skills/health-check-sql/references/sql-gotchas.md`
- `.agents/skills/health-check-sql/references/parameter-patterns.md`
- Pre-commit skill lint: flags `run_tool(` or named YAML tool references

**Success criteria:**
- Audit classifies all 13 tools with documented rationale
- `health-check-sql/SKILL.md` contains zero `run_tool` references, zero identity text, ≥5 SQL patterns with TR annotations, ≥1 recovery clause per pattern
- Skill under 500 lines
- Pre-commit skill lint catches test skill containing `run_tool('system_status')`
- Human domain-expert reviews SQL quality vs YAML source

**Avoids pitfalls:** #4 (TR-level), #8 (tool-dispatch skills), #9 (instruction duplication), #10 (curated quality loss), #24 (staleness), #25 (missing recovery)

### Phase 4: Experimental Agent + Variant Wiring (Assembly)

**Goal:** Wire `system_health_cli_agent` using expanded IBMiShell, new skill, existing shared instruction blocks.

**Delivers:**
- `agents/experimental/__init__.py` + `system_health_cli.py` (fresh `Agent(...)` — NOT `deep_copy`)
- `agents/instructions/ibmi-system-health-cli.md` — 30-60 line mission file
- `app/registry.py` — `IXORA_ENABLE_EXPERIMENTAL` gate
- `cli.py` — adds `system-health-cli` to `AGENTS` dict
- Variant isolation test (skill mutation on main variant not visible to CLI variant)
- Team routing verification: CLI variant NOT in `teams/ibmi_team.py`
- Tracing: `setup_tracing(db=shared_postgres_db)` in `app/factory.py`

**Success criteria:**
- `docker compose restart agentos-api` + logs show agent loaded
- `uv run python cli.py --agent system-health-cli` launches REPL
- First 2-3 smoke-test questions produce sensible responses with `describe_object` called before `run_sql`
- Team coordinator does NOT route to CLI variant under chat traffic
- Agno tracing tables populate with spans

**Avoids pitfalls:** #14 (`deep_copy` shared state), #15 (AGENT_ID AST), #17 (team routing), #19 (eager skill loading)

### Phase 5: Experimentation + Findings Capture (The Actual Deliverable)

**Goal:** Run harness on 20 fixtures, iterate skill 3-5 times, produce v1.2 decision memo grounded in numbers.

**Delivers:**
- ≥3 full comparison runs (MCP vs CLI) on 20 fixtures in JSONL
- ≥1 skill iteration documented in `.planning/experiments/log.md`
- Non-empty `failures.md` with ≥3 documented rejected approaches
- Aggregate benchmark report (mean/median/stddev)
- Per-question side-by-side HTML diffs
- **v1.2 decision memo** (`.planning/v1.2-decision-memo.md`) — starts with a data table
- "Panic test" result (one fixture outside any skill's coverage)
- Token economics comparison

**Success criteria:**
- ≥20 recorded runs per variant across ≥3 sessions
- Human quality rating (1-5) for every run — NOT an LLM judge
- `failures.md` has ≥3 rejected approaches
- Decision memo has filled data table
- At least one run shows CLI outperforming MCP AND one run shows the reverse (harness detects both directions)
- Panic test documented with recovery behavior

**Avoids pitfalls:** #2 (vibes), #4 (TR-level), #5 (premature commitment), #7 (missing negatives), #11 (token bloat), #22 (generalization), #23 (biased eval)

### Phase Ordering Rationale

- **Harness-first** is essential for R&D. Pitfall #3 mitigated by LOC budget and time box.
- **Primitives before skills** because skills reference primitives.
- **Skills before agent wiring** because agent module is thin composition.
- **Agent wiring before experimentation** because both variants must be loadable to compare.
- **Experimentation last** because Phase 5 IS the deliverable.

Critical path: **P1 → P2 → (P3 ∥ P4 stub) → P4 full → P5**

### Research Flags

**Likely needs `/gsd-research-phase` during planning:**
- **Phase 2** — MEDIUM confidence on CLI-in-Docker bind mount. 30-minute empirical test opens the phase.

**Standard patterns, skip phase research:** Phases 1, 3, 4, 5

## Open Questions That Must Be Resolved During Planning

1. **Does `Skills.reload()` propagate without rebinding `agent.skills`?** — Phase 1 empirical test (10 min). Determines whether Phase 5 iteration loop hot-swaps or restarts.

2. **Does `ibmi` CLI support `run_cl` and `run_pase` as first-class commands?** — Phase 2 blocker (15 min).

3. **Does `ibmi` CLI honor `--system <name>`?** — Phase 2 blocker.

4. **Does `Docker bind mount ~/.ibmi → /root/.ibmi (read-only)` + env-var fallback work as described?** — Phase 2 opens with this test (30 min).

5. **Does CLI variant share `Namespace.HEALTH` with MCP variant, or need `Namespace.HEALTH_CLI`?** — Default to sharing; split only if contamination measured.

6. **Minimum fixture count — is 20 right?** — Accept 20 minimum; aim for 25-30.

7. **Phase 5 numeric success threshold — what delta on `human_quality` means "pattern works"?** — Define BEFORE Phase 5. Recommended floor: CLI ≥ MCP on quality, ±20% on net tokens, no regression on 5 failure fixtures.

8. **Does `AccuracyEval`'s default `o4-mini` require `OPENAI_API_KEY`?** — YES. Override with `AccuracyEval(model=Anthropic(id="claude-sonnet-4-6"))` in Phase 1.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | **HIGH** | Every row verified via `uv pip show` and local Agno source. Zero new packages required. |
| Features | **HIGH** | Skills format is industry-standard. Cross-researcher validation of "under 2 minutes" metric. |
| Architecture | **HIGH** | Dual-agent pattern verified against existing `IXORA_ENABLE_BUILDER` gate. MEDIUM on CLI bind mount. LOW on learning namespace. |
| Pitfalls | **HIGH** on process + structural technical pitfalls; **MEDIUM** on predicted technical pitfalls |

**Overall confidence:** HIGH on the plan; MEDIUM on small number of execution details cheap to verify in Phase 1-2.

### Gaps to Address

- **Hot-reload semantics** — Phase 1 test (10 min)
- **CLI binary command coverage** — Phase 2 test (15 min)
- **Docker bind mount + env-var fallback** — Phase 2 test (30 min)
- **Phase 5 numeric success threshold** — define before Phase 5
- **Learning namespace split** — default shared; revisit if contamination measured
- **Langfuse vs Agno DB traces** — defer post-milestone

## Sources

**Ixora internal:** `.planning/PROJECT.md`, `/tmp/issue-87.txt`, `agents/system_health.py`, `agents/agent_builder.py`, `agents/tools/ibmi_cli.py`, `app/registry.py`, `compose.yaml`, `.agents/skills/health-check/SKILL.md`, `tools/performance.yaml`, `tools/daily-health.yaml`

**Agno framework (source read):** `agno/skills/loaders/local.py`, `agno/skills/agent_skills.py`, `agno/eval/accuracy.py`, `agno/eval/reliability.py`, `agno/eval/performance.py`, `agno/tracing/setup.py`, `agno/metrics.py`, `agno/agent/_utils.py:168-193`

**External (HIGH confidence):**
- [Seeing Like an Agent — Anthropic (Apr 2026)](https://claude.com/blog/seeing-like-an-agent)
- [Equipping Agents with Agent Skills](https://claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills)
- [Agent Skills Specification](https://agentskills.io/specification)
- [Anthropic Skills Repository](https://github.com/anthropics/skills)
- [Demystifying Evals for AI Agents — Anthropic](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
- [IBM QSYS2.SYSDISKSTAT TR-level column history](https://www.ibm.com/support/pages/qsys2sysdiskstat)
- [Agno Skills docs](https://docs.agno.com/skills/creating-skills), [Agno Reliability Eval](https://docs.agno.com/concepts/evals/reliability)

**External (MEDIUM confidence):**
- [Agent Skills progressive disclosure analysis — SwirlAI](https://www.newsletter.swirlai.com/p/agent-skills-progressive-disclosure)
- [How we build evals for Deep Agents — LangChain](https://blog.langchain.com/how-we-build-evals-for-deep-agents/)
- [Anatomy of an Agent Harness — LangChain](https://blog.langchain.com/the-anatomy-of-an-agent-harness/)
- [Harness Engineering for Coding Agents — Martin Fowler](https://martinfowler.com/articles/harness-engineering.html)

Detailed source lists in the 4 individual research documents.
