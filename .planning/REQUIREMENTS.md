# Requirements: Ixora v1.1 — Agent Design Experimentation

**Defined:** 2026-04-13
**Scope:** Single-phase R&D milestone
**Driving issue:** [ibmi-agi/ixora#87 — Seeing Like an IBM i Agent](https://github.com/ibmi-agi/ixora/issues/87)
**Core value:** An agent runtime that allows AI agents to safely operate enterprise systems within IBM i's governed environment

## Milestone Framing

v1.1 is an **R&D phase, not a multi-phase milestone**. Scope is to build a working CLI-based System Health agent variant that uses IBMiShell primitives + SQL-pattern skills (per issue #87's composition model), run it interactively against real questions, iterate on the skill, and capture informal findings. No harness, no pre-registered fixtures, no CI discipline automation, no full tool audit, no formal decision memo.

The goal is to **start experimenting and migrate away from MCP** for the System Health path — not to validate a hypothesis against a canonical test set. Decisions about other agents (Security, Work Management, Text2SQL, etc.) emerge at the next milestone based on whatever this phase learns.

## v1 Requirements

All 15 requirements target a single phase (Phase 1 in ROADMAP.md).

### IBMiShell & CLI Config (SHELL)

- [ ] **SHELL-01**: Developer can execute CL commands via `run_cl(command)` with `--read-only` structural default
- [ ] **SHELL-02**: Developer can query `QSYS2.SERVICES_INFO` via `discover_services()` for progressive disclosure of IBM i capabilities
- [ ] **SHELL-03**: Developer can inspect a tool YAML file via `list_tools(yaml_path)` and get its tool inventory
- [ ] **SHELL-04**: Developer can target a specific IBM i system via `--system <name>` flag on any IBMiShell tool (resolve `ibmi_cli.py:70` TODO)
- [ ] **SHELL-05**: Developer can mount `~/.ibmi/config.yaml` into `agentos-api` container (read-only bind mount via `compose.yaml`)
- [ ] **SHELL-06**: IBMiShell works from env var fallback (`IBMI_HOST`/`IBMI_USER`/`IBMI_PASS`/`IBMI_SYSTEM`) for headless contexts

### Skills Authoring (SKL)

- [ ] **SKL-01**: `.agents/skills/health-check-sql/SKILL.md` exists with SQL patterns for 3-5 key investigations (system status, top CPU, storage, memory pressure, system values)
- [ ] **SKL-02**: Skill uses SQL text directly — zero `run_tool(` references, zero named MCP tool references (tool-dispatch-in-disguise check)
- [ ] **SKL-03**: Every SQL block in the skill notes TR requirements where they matter (informal annotation, not a full audit)

### Experimental Agent Wiring (AGT)

- [ ] **AGT-01**: `agents/experimental/system_health_cli.py` exists — fresh `Agent(...)` with own `AGENT_ID = "ibmi-system-health-cli"`, own instructions file, own skill, IBMiCLITools (NOT `deep_copy`)
- [ ] **AGT-02**: Developer can launch CLI variant via `uv run python cli.py --agent system-health-cli` for REPL-based exploration
- [ ] **AGT-03**: `IXORA_ENABLE_EXPERIMENTAL` gate in `app/registry.py` mirrors the existing `IXORA_ENABLE_BUILDER` pattern
- [ ] **AGT-04**: CLI variant is standalone — NOT registered in `teams/ibmi_team.py`; does not appear in team routing

### Informal Findings Capture (EXP)

- [ ] **EXP-01**: Developer captures informal notes on what worked / didn't work in `.planning/experiments/` (freeform markdown, no prescribed schema)
- [ ] **EXP-02**: Developer documents 2-3 concrete observations about the CLI + skill + IBMiShell pattern that inform the next milestone direction

## Future Requirements

Deferred to v1.2+ based on v1.1 findings:

### Harness & Eval Infrastructure

- **HARN-\***: Pre-registered fixture set, variant comparison harness, trajectory capture, HTML diff viewer, aggregate metrics, formal decision memo — only if v1.1 experimentation shows this would unlock meaningful iteration gains. If REPL-based exploration is sufficient, skip.

### Agent Migration

- **MIG-\***: Migrating Security, Work Management, Text2SQL, DB Explorer, DB Performance, System Config agents to the CLI-based pattern. Only if v1.1 validates that the pattern works for System Health.

### Full Tool Audit

- **AUDIT-\***: Full 177-tool / 40-toolset audit. Only if migration proceeds broadly in v1.2+.

### Documentation Rewrite

- **DOC-\***: Canonical `docs/AGENT_DESIGN.md` rewrite reflecting the new architecture. Only after pattern is proven across 2-3 agents.

### Discipline Automation

- **GUARD-\***: CI scope allowlist, AST lint for `AGENT_ID`, pre-commit hooks for credentials / `shell=True` / skill content. Only if v1.1 discipline relies on manual review and breaks down.

## Out of Scope

- **Multi-user per-request auth for CLI-based agents** — permanent. CLI agents use the CLI's configured identity (single-system). Multi-user per-request auth stays MCP-only. No bridge between `ConnectionsService` and CLI auth.
- **Wallaroo AI Starterkit integration** — separate delivery vehicle
- **S112 story** — platform packaging, handled separately
- **Python package agent delivery** — deferred unless container rebuild cycle becomes a bottleneck
- **Open source distribution** — agents private, distributed via GHCR

## Traceability

Requirements → Phase mapping is maintained in `.planning/ROADMAP.md`. All 15 v1 requirements trace to Phase 1 (single-phase milestone).

---

*Last updated: 2026-04-13 — v1.1 R&D phase defined*
