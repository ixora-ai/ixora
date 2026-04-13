# Roadmap: Ixora

## Milestones

- **v1.0 Release Pipeline & Deployment Hardening** — Phases 1-3 (shipped 2026-04-12)
- **v1.1 Agent Design Experimentation** — Phase 4 (single-phase R&D milestone, in progress)

## Phases

<details>
<summary>v1.0 Release Pipeline & Deployment Hardening (Phases 1-3) — SHIPPED 2026-04-12</summary>

- [x] Phase 1: Selective CI Builds & Versioning (2/2 plans) — completed 2026-04-11
- [x] Phase 2: Release Automation (1/1 plan) — completed 2026-04-11
- [x] Phase 3: CLI Upgrade Hardening (2/2 plans) — completed 2026-04-12

Full details: [v1.0-ROADMAP.md](milestones/v1.0-ROADMAP.md)

</details>

### v1.1 Agent Design Experimentation — single phase R&D

- [ ] Phase 4: CLI-Based System Health Experimentation — planned (6 plans, 0/6 complete)

## Phase 4: CLI-Based System Health Experimentation

**Milestone:** v1.1 Agent Design Experimentation (single-phase)
**Status:** Planned — ready to execute
**Driving issue:** [ibmi-agi/ixora#87 — Seeing Like an IBM i Agent](https://github.com/ibmi-agi/ixora/issues/87)
**Plans:** 6 plans

### Goal

Build a working System Health agent variant that uses IBMiShell primitives (expanded from current 7 → ~11 CLI tools) + a new `health-check-sql` skill with inline SQL patterns, running alongside the existing MCP-based System Health agent. Start experimenting interactively via the REPL, iterate on the skill based on what works, and capture informal findings that inform the next milestone. Get back to the core ideas in issue #87 and begin migrating away from MCP for the System Health path.

### Plans

- [ ] 04-01-empirical-baseline-PLAN.md — Wave 1: answer 4 open questions empirically + credential-safety baseline (`.gitignore` / `.dockerignore` for `.ibmi/`)
- [ ] 04-02-ibmishell-expansion-PLAN.md — Wave 2: expand `IBMiCLITools` 7→11 primitives (`run_cl`, `discover_services`, `list_tools`, `--system` flag) — SHELL-01/02/03/04
- [ ] 04-03-docker-config-integration-PLAN.md — Wave 2: `compose.yaml` bind mount `~/.ibmi:/root/.ibmi:ro` + env-var fallback + `IXORA_ENABLE_EXPERIMENTAL` default; `docs/cli-agents.md` — SHELL-05/06
- [ ] 04-04-health-check-sql-skill-PLAN.md — Wave 2: author `.agents/skills/health-check-sql/SKILL.md` with 3-5 SQL patterns + TR notes + recovery clauses — SKL-01/02/03
- [ ] 04-05-experimental-agent-PLAN.md — Wave 3: create `agents/experimental/system_health_cli.py` (fresh Agent, NOT deep_copy), mission file, registry gate mirroring `IXORA_ENABLE_BUILDER`, `cli.py` entry — AGT-01/02/03/04
- [ ] 04-06-repl-exploration-PLAN.md — Wave 4 (interactive): human runs 3 canonical questions via REPL, iterates skill once, writes 2-3 observations in `.planning/experiments/` — EXP-01/02

### Scope

**In scope:**
- Expand `IBMiCLITools`: add `run_cl`, `discover_services`, `list_tools`, `--system` flag support
- Docker bind-mount `~/.ibmi/config.yaml` + env-var fallback
- Author `.agents/skills/health-check-sql/SKILL.md` — SQL patterns for 3-5 key investigations
- Wire `agents/experimental/system_health_cli.py` — fresh Agent, own AGENT_ID, own skill, IBMiCLITools
- REPL-based exploration via `cli.py --agent system-health-cli`
- `IXORA_ENABLE_EXPERIMENTAL` gate (mirrors `IXORA_ENABLE_BUILDER`)
- Informal findings capture in `.planning/experiments/`

**Out of scope for this phase:**
- Harness / variant comparison script / fixture set / HTML diff viewer / aggregate metrics
- CI allowlist / AST lint / pre-commit guardrails
- Full 13-tool audit / layer-boundaries doc / references directory
- `run_pase` primitive (adds complexity without System Health need)
- Formal tracing setup (`setup_tracing` wiring)
- Human domain-expert formal review
- Formal decision memo / ≥3 runs / ≥3 failures / panic test
- Team routing integration
- `docs/AGENT_DESIGN.md` rewrite
- Migrating Security / Work Management / Text2SQL / etc

### Requirements Mapped

**SHELL (IBMiShell & CLI Config):** SHELL-01, SHELL-02, SHELL-03, SHELL-04, SHELL-05, SHELL-06
**SKL (Skills):** SKL-01, SKL-02, SKL-03
**AGT (Experimental Agent):** AGT-01, AGT-02, AGT-03, AGT-04
**EXP (Findings):** EXP-01, EXP-02

Total: 15 requirements → Phase 4

### Success Criteria

1. Developer can run `uv run python cli.py --agent system-health-cli` and get coherent answers to 3 canonical System Health questions (e.g., "what's the current CPU load?", "who's consuming the most storage?", "what's QMAXACTLVL set to?")
2. Answers demonstrably use the SQL patterns from the skill — visible in trace output — and not any curated MCP tool
3. Developer has iterated on the skill at least once based on what worked or didn't work, and the iteration is captured informally in `.planning/experiments/`
4. The experimental variant does not interfere with the existing MCP-based System Health agent or team routing
5. Developer has 2-3 written observations about the CLI + skill + IBMiShell pattern that materially inform whether to migrate additional agents in v1.2+

### Research Reference

Full background and decision context: `.planning/research/SUMMARY.md` + `STACK.md` + `FEATURES.md` + `ARCHITECTURE.md` + `PITFALLS.md`

Key research findings worth re-reading before planning:
- **Agno ships everything** — `LocalSkills`, `Skills.reload()`, `RunMetrics` — zero new Python packages for the lean scope
- **Use distinct modules, NOT `deep_copy`** — `deep_copy` shares MCP tools by reference and is designed for per-request model swaps, not architecture variants
- **Coexistence pattern exists** — `IXORA_ENABLE_BUILDER` at `app/registry.py:130-133` is the precedent to mirror
- **Critical tripwires to watch manually** (since we're not automating guardrails this phase):
  1. Skills that are tool-dispatch tables in disguise
  2. `shell=True` in subprocess calls (`run_cl` injection risk)
  3. TR-level column mismatches in SQL patterns
  4. `~/.ibmi/config.yaml` accidentally committed

### Open Questions (Resolved in Plan 01 — empirical baseline)

The 4 open questions below are addressed empirically at the start of Plan 01 (~65 min total) and their answers captured in `.planning/experiments/open-questions.md` as "Decision for Plan NN" blocks. Plans 02, 03, 06 consume those answers.

1. Does `ibmi` CLI support `run_cl` as a first-class command, or wrap `run_sql("CALL QSYS2.QCMDEXC(...)")`? → Plan 02
2. Does `ibmi` CLI honor `--system <name>` flag? → Plan 02
3. Does Docker bind mount `~/.ibmi → /root/.ibmi` (read-only) work with env-var fallback? → Plan 03
4. Does `Skills.reload()` propagate in Agno without rebinding `agent.skills`? → Plan 06 (REPL iteration loop)

## Progress

| Phase | Milestone | Plans Complete | Status | Completed |
|-------|-----------|----------------|--------|-----------|
| 1. Selective CI Builds & Versioning | v1.0 | 2/2 | Complete | 2026-04-11 |
| 2. Release Automation | v1.0 | 1/1 | Complete | 2026-04-11 |
| 3. CLI Upgrade Hardening | v1.0 | 2/2 | Complete | 2026-04-12 |
| 4. CLI-Based System Health Experimentation | v1.1 | 0/6 | Planned | — |
