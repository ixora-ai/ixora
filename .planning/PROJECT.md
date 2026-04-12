# Ixora

## What This Is

Ixora is AgentOS for IBM i — an agent runtime designed to allow AI agents to safely operate enterprise systems. Specialized agents handle security auditing, database queries, system health, work management, and knowledge assistance, coordinated by teams and workflows and connected to IBM i through the MCP server. The platform is delivered as containerized services managed by the `ixora` CLI.

## Core Value

An agent runtime that allows AI agents to safely operate enterprise systems within IBM i's governed environment — inheriting the platform's native security boundaries, audit infrastructure, and integrated data access.

## Requirements

### Validated

- ✓ Security analysis agents — evaluate user profiles, authority structures, audit configs, security posture — existing
- ✓ System performance agents — monitor active jobs, subsystem status, resource utilization, triage issues — existing
- ✓ Data exploration (text2sql) — natural language interface to Db2 for i, translates requests to SQL — existing
- ✓ Knowledge assistance — agents backed by IBM docs, Redbooks, technical references — existing
- ✓ Multi-agent teams — coordinated teams that route tasks to specialist agents — existing
- ✓ Security assessment workflow — multi-step orchestration with conditional branching — existing
- ✓ MCP server integration — IBM i capabilities exposed as structured tools via MCP protocol — existing
- ✓ Per-user authentication — API key auth with per-request MCP credential resolution (RSA+AES-256-GCM) — existing
- ✓ Multi-system support — system ID/name tagging for parallel deployments — existing
- ✓ Carbon UI frontend — Next.js 16 chat interface with IBM Carbon design system — existing
- ✓ Agent learning system — persistent memory of successful/failed patterns per agent — existing
- ✓ YAML deployment configs — deployment profiles (full, sql-services, security, knowledge) — existing
- ✓ CLI deployment tool — `ixora` CLI for install, upgrade, start, stop, status, logs — existing
- ✓ Docker multi-arch images — amd64, arm64, ppc64le builds published to GHCR — existing
- ✓ Configurable model support — three-tier model config (per-agent YAML, env vars, defaults) — existing
- ✓ Selective CI builds — only rebuild images for changed services, re-tag unchanged — v1.0
- ✓ Umbrella versioning — single semver tag with per-service version manifest — v1.0
- ✓ Single-command releases — workflow_dispatch release with selective build awareness — v1.0
- ✓ CLI upgrade hardening — pull-before-update, automatic rollback, health validation — v1.0

### Active

(None — next milestone requirements TBD)

### Out of Scope

- Wallaroo AI Starterkit integration — separate delivery vehicle, not in scope for this project
- S112 story — platform packaging concern, handled separately
- Python package agent delivery — deferred unless container rebuild cycle becomes a bottleneck (see `.planning/seeds/python-package-agent-delivery.md`)
- Open source distribution — agents are private, distributed via GHCR with token auth

## Context

Ixora (formerly iAssist) is built for IBM i, a platform that runs critical enterprise workloads in banking, logistics, healthcare, manufacturing, and financial processing. The IBM i talent pool is shrinking while system complexity grows. AI agents can extend and amplify administrator capacity by following investigative workflows, querying system state, and surfacing actionable insights.

IBM i is uniquely positioned for agent-based computing because the platform already provides the governance properties other platforms must build from scratch:
- **Integrated data access** — database and OS share the same architecture
- **Object-level security** — agents inherit exact authority of the invoking user
- **System journals** — automatic audit trail for all system activity
- **SQL services** — single interface to system state

Three deployment channels serve different audiences:
1. **Internal developers** — Docker Compose locally
2. **Internal testers** — Railway deployments
3. **Clients** — via `ixora` CLI pulling images from GHCR

v1.0 milestone shipped 2026-04-12: selective CI builds cut ~70% of build time, single-command releases, and hardened CLI upgrade with automatic rollback. The agent-code-to-deploy loop is now: fix → push → `/ixora-release` → tester runs `ixora upgrade`.

## Constraints

- **Private distribution**: All images and agent code are private, distributed via GHCR with token authentication
- **Multi-architecture**: Images must build for amd64, arm64, and ppc64le
- **IBM i connectivity**: Agents connect to IBM i systems via HTTP through the MCP server — requires network access to target systems
- **Model provider flexibility**: Must support Anthropic, OpenAI, Google, and Ollama — customers choose their provider

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Container rebuild over Python package for agent delivery | Pipeline already exists, zero new infrastructure, simple mental model for all deployment channels | ✓ Good |
| Umbrella versioning (Strategy 2) over independent semver | One version number, one release process, backward-compatible with existing CLI, ~70% CI time savings via selective builds | ✓ Good |
| Agno framework for agent orchestration | Provides agent/team/workflow primitives, AgentOS API, storage, memory, and model-agnostic design | ✓ Good |
| MCP protocol for IBM i tool access | Standard protocol, clean separation between agent runtime and system capabilities | ✓ Good |
| Per-request auth via context variables | Enables multi-user deployments where each user's agent runs inherit their IBM i authority | ✓ Good |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-04-12 after v1.0 milestone*
