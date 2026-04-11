# Feature Landscape

**Domain:** Enterprise AI agent platform -- release pipeline, agent lifecycle, operational maturity
**Researched:** 2026-04-11
**Project context:** Subsequent milestone. Core platform (agents, teams, workflows, auth, UI, CLI, Docker deployment) is working. This research covers what's needed to ship to enterprise customers.

## Table Stakes

Features enterprise customers expect. Missing = platform feels immature or unshippable.

### Release Pipeline

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Selective CI builds | Rebuilding all 3 images for a one-line agent fix wastes 70% of CI time. Every mature monorepo does this. | Medium | `dorny/paths-filter@v3` in GitHub Actions. Already identified in PROJECT.md. Pattern: detect-changes job outputs booleans, downstream jobs use `if:` conditions. Must handle shared infrastructure changes (`.github/workflows/**`, `Dockerfile*`) as "rebuild all" triggers. |
| Image re-tagging for unchanged services | When only agents change, UI and MCP images must get the new version tag without rebuilding. | Low | `docker buildx imagetools create --tag image:vNEW image:vOLD` -- seconds, zero compute. Already described in agent-delivery-strategy.md. |
| Umbrella version with per-service change tracking | Single project version (e.g., `v0.6.0`) for all images. CLI `fetchImageTags` already expects `^v\d+\.\d+\.\d+$` format. | Low | Already decided. Change log or release notes should indicate which services actually changed in each release. |
| Automated release workflow | Tag push triggers build, test, manifest creation, CLI script attachment. Must not require manual steps beyond tagging. | Medium | Current `docker-images.yml` handles most of this. Gaps: no pre-release validation gate (lint/type-check should pass before images build), no release notes generation. |
| Health check verification in CI | Post-deploy smoke test that services start and respond. | Low | Already exists in CLI (`waitForHealthy`). Need equivalent in CI for release validation -- spin up compose, hit `/health` endpoints, tear down. |

### Observability (GitHub issue #62)

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Agent execution tracing | Operations teams must inspect what an agent did, which tools it called, and how long each step took. Non-negotiable for enterprise. | Medium | Agno has built-in OpenTelemetry support (`tracing=True`). Supports 10+ backends: Langfuse, Arize Phoenix, Langsmith, SigNoz, etc. Langfuse recommended for self-hosted (open-source, full feature parity). Implementation: enable Agno OTel, deploy Langfuse or use AgentOS control plane. |
| Session inspection | Drill into any session's full conversation + tool history. Required for debugging, compliance, and support. | Medium | Agno stores session/run data in PostgreSQL. Carbon UI needs session detail view. AgentOS API already exposes session data. |
| LLM request audit logging | Record all model requests with timestamps, token counts, tool calls. Required for cost tracking and compliance in IBM i environments. | Medium | Agno OTel traces include token counts per call. Store in PostgreSQL or export to external logging (Splunk, Datadog). IBM i shops expect audit trails -- this is compliance infrastructure, not optional. |
| Basic cost tracking | Token usage per agent, per session, per user. Enterprise customers need this for chargeback and budgeting. | Low | Piggybacks on OTel tracing. Agno traces already include token counts. Aggregate in database, expose via API. |

### Entitlement Checking (GitHub issue #61)

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| License validation on first IBM i connection | Per-LPAR licensing model. Must validate before allowing agent operations. | High | Dependency on IBM LPP/LPO registration (external team, deadline June 15). Ixora-side: check entitlement via IBM i SQL services or dedicated API on first connection. Block agent operations if unlicensed. |
| License status visibility | Admin must see which systems are licensed and which are pending. | Low | API endpoint + CLI command + UI indicator. Simple once entitlement check exists. |

### Deployment Management

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Version rollback | `ixora upgrade` already supports version selection. Need explicit `ixora rollback` or at minimum clear documentation that `ixora upgrade <previous-version>` works. | Low | Current `cmdUpgrade` stores `previousVersion` but doesn't persist it for rollback. Store previous version in `.env` so `ixora rollback` can reverse without user remembering the version. |
| Service-level health checks | `ixora status` should show health status per service, not just running/stopped. Health checks already exist in compose files for DB, MCP, API. | Low | Already partially implemented. `waitForHealthy` checks API container. Extend to show health of all services in `ixora status` output. |
| Upgrade pre-flight checks | Before pulling new images, verify: disk space, Docker running, current services can be stopped cleanly. | Low | `cmdUpgrade` already does `verifyRuntimeRunning`. Add disk space check and verify no orphaned volumes consuming space. |

### Developer Experience

| Feature | Why Expected | Complexity | Notes |
|---------|--------------|------------|-------|
| Makefile for common workflows | Issue #83. Standard `make lint`, `make test`, `make dev`, `make build`. Every serious project has this. | Low | Straightforward. Wraps existing commands (`uv run ruff check .`, `uv run mypy .`, `docker compose up -d`). |
| CI test execution | Issue #78. `pytest` in CI. Currently only lint and type-check run in CI. Tests should run too. | Low | Add pytest step to `validate.yml`. Already have test infrastructure, just not wired into CI. |
| Environment config consolidation | Issue #82. Clean up `IAASSIST_` vs `IXORA_` env vars, gitignore local overrides. | Low | Branding cleanup. Touch many files but each change is trivial. |

## Differentiators

Features that set Ixora apart in the IBM i market. Not universally expected, but create competitive advantage.

### Feedback & Data Collection (GitHub issue #63)

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| Thumbs up/down per response | Binary feedback inline in chat. Industry standard UX pattern (ChatGPT, Claude, Copilot all do this). For Ixora: captures which agent responses are useful for IBM i operations. | Low | UI component: thumbs icons below each assistant message. Store in PostgreSQL (session_id, run_id, rating, optional comment). API: POST `/sessions/{id}/feedback`. |
| Session data export | Advisory board users share session data with Ixora team. Push to S3 or similar. | Medium | Export mechanism for session traces + feedback. Format: JSON or Parquet. Advisory board deployment model needs cloud-hosted instance. |
| Feedback-driven agent improvement | Close the loop: feedback data informs agent instruction updates and learning store. | High | This is the real differentiator. IBM i expertise is scarce -- capturing what works and feeding it back into agents creates a flywheel that competitors can't replicate without IBM i domain knowledge. Defer full automation; start with manual review of feedback + learning store updates. |

### Token Optimization (GitHub issue #65)

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| Tool result offloading | Large SQL result sets (10K+ rows) blow up context windows. Offload to storage, pass summary + retrieval handle to agent. | High | Critical for production IBM i use. DB2 for i queries can return massive result sets. Pattern: store full results in PostgreSQL/S3, pass truncated preview + row count to agent, agent can request specific rows if needed. Related: issue #48. |
| Session summarization | Long sessions (20+ turns) accumulate context. Auto-summarize history to stay within token budgets. | Medium | Agno may support this natively (issue #19). If not, implement sliding window with periodic summarization using fast model (Haiku). |
| Token budget management | Per-agent and per-session token limits. Prevent runaway costs in multi-agent workflows. | Medium | Track cumulative token usage per session. Warn at threshold, hard-stop at limit. Essential for enterprise cost control. |

### Deployment Hardening (GitHub issue #64)

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| On-prem deployment validation | Most IBM i shops are on-prem. Cloud-only deployment is a non-starter for this market. | High | Already targeted. Need: documented network requirements, proxy support, air-gap considerations, Red Hat UBI base images for enterprise compliance. |
| Multi-system agent routing | Route tool calls to specific IBM i systems based on context. Issue #34. | High | Current multi-system support is basic (SYSTEM_ID env var per deployment). Production needs: agent selects target system per tool call, supports failover, respects per-system auth. Defer to later milestone unless advisory board demands it. |
| All-in-one container image | Some enterprise environments restrict to single-container deployments. | Medium | Issue #64 mentions this. Combine API + MCP server + embedded DB into one image. Tradeoff: simpler deployment vs harder to debug/update. Build as optional profile. |

### Agent Lifecycle (Differentiator for IBM i)

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| Agent version metadata | Track which version of agent instructions/tools/model is deployed. Essential for "what changed when something broke?" | Low | Store agent config hash (instructions + model + tools) at startup. Expose via `/agents/{id}/version` API. Compare across deployments. |
| Agent configuration drift detection | Detect when runtime config differs from expected (model changed, tools missing, instructions stale). | Medium | Compare running agent config against deployment YAML. Surface in `ixora status` and UI. IBM i ops teams expect this kind of configuration management. |
| Deployment profile validation | Before starting, validate that the selected profile's agents/teams/knowledge are all resolvable. | Low | Already partially done by `resolve_deployment_plan()`. Enhance error messages to tell operators exactly what's missing and how to fix it. |

## Anti-Features

Features to explicitly NOT build. Building these would waste effort or create wrong abstractions.

| Anti-Feature | Why Avoid | What to Do Instead |
|--------------|-----------|-------------------|
| Independent per-service semver | Three version numbers, three release processes, compatibility matrix. Overkill for 3 images with a small team. Already decided against this. | Umbrella versioning with selective builds. If scale demands it later (13+ services like Supabase), revisit. |
| Python package agent delivery (`ixora-agents`) | New infrastructure (package registry, auth for pip, `.whl` distribution). No proven need yet. | Container rebuild with selective CI. Revisit only if 3+ agent releases/week AND clients complain about pull size. Seed captured in `python-package-agent-delivery.md`. |
| GitHub release tarball delivery | No dependency resolution, stale file cleanup on update, manual version tracking, no rollback mechanism. | Container images via GHCR. Already working, already understood by customers. |
| Custom observability platform | Building tracing/monitoring from scratch when Agno supports OpenTelemetry with 10+ backend integrations. | Enable Agno OTel + Langfuse (self-hosted, open-source) or AgentOS control plane. Invest in IBM i-specific dashboards, not generic tracing infrastructure. |
| Kubernetes orchestration | IBM i shops typically don't run Kubernetes. Adding K8s support adds complexity without serving the primary customer base. | Docker Compose is the right abstraction. If a customer needs K8s, they can write their own manifests from the compose config. Don't maintain K8s manifests. |
| Agent hot-reload in production | Modifying running agent behavior without restart is fragile and hard to audit. Enterprise customers need predictable, auditable deployments. | Container restart is the deployment mechanism. `ixora upgrade` + `docker compose restart agentos-api` is the fast path. For dev, use volume mounts + uvicorn reload. |
| Fine-grained RBAC for agents | Complex permission matrix for "who can use which agent" is premature. Current API key auth with scopes is sufficient. | API key scopes (already in codebase as `auth/dependencies.py:require_scope`). Add per-key scope enforcement when customers ask for it, not before. |
| Public agent marketplace | Agents contain IBM-specific domain knowledge. Open marketplace creates IP risk and support burden. | Private distribution via GHCR. Agent Studio (issue #56-58) for internal agent creation. |

## Feature Dependencies

```
Selective CI builds ─────────────────────────────── Image re-tagging (both needed together)
        │
        └──> Automated release workflow (selective builds feed into release)

Entitlement checking ──> License status visibility (visibility depends on check)

OTel tracing ──> Session inspection (traces populate session detail)
      │
      └──> Cost tracking (token counts from traces)
      │
      └──> Feedback-driven improvement (traces + feedback = learning data)

Thumbs up/down ──> Session data export (export includes feedback)
      │
      └──> Feedback-driven improvement (feedback drives learning updates)

Tool result offloading ──> Token budget management (offloading reduces token pressure)
      │
      └──> Session summarization (both address context window limits)

Agent version metadata ──> Configuration drift detection (version tracking enables drift)
```

## MVP Recommendation (This Milestone)

Prioritize in this order:

1. **Selective CI builds + image re-tagging** -- Unblocks the fast iteration loop. Every subsequent feature benefits from faster releases. Low-medium complexity, high leverage.
2. **Umbrella versioning in CI** -- Completes the release pipeline. Already decided, just needs implementation.
3. **Entitlement checking** -- Labeled MVP, has hard external dependency (June 15 deadline). Start early, iterate as LPP/LPO registration progresses.
4. **OTel tracing + session inspection** -- Table stakes for V1. Agno provides the foundation, implementation is integration work not invention.
5. **Thumbs up/down feedback** -- Low complexity, high signal. Captures advisory board value from day one.
6. **CI test execution + Makefile** -- Low complexity, immediate developer experience improvement. Do alongside other work.

Defer to later:
- **Tool result offloading**: High complexity, needs design iteration. Critical for production but not blocking initial enterprise deployment.
- **On-prem deployment validation**: Important but largely documentation + testing work. Can run in parallel.
- **Feedback-driven agent improvement**: The full loop (feedback -> learning updates -> better agents) is the long-term differentiator but requires manual curation first. Don't automate prematurely.
- **All-in-one container**: Build only if an enterprise customer specifically requires it.
- **Multi-system agent routing**: Current per-deployment system support is adequate for initial release.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Release pipeline features | HIGH | Well-understood patterns. dorny/paths-filter, imagetools create, umbrella versioning all have production precedent. Ixora's existing pipeline is close -- this is refinement, not invention. |
| Observability | HIGH | Agno's OpenTelemetry support verified via docs. Langfuse integration documented. 10+ backend integrations available. Implementation is integration work. |
| Entitlement checking | MEDIUM | External dependency on IBM LPP/LPO team. Ixora-side implementation is straightforward (SQL services query), but the entitlement API shape depends on what the IBM i team delivers by June 15. |
| Feedback collection | HIGH | Industry-standard patterns. Thumbs up/down is trivial UI work + DB storage. Session export is standard JSON/S3. |
| Token optimization | MEDIUM | Tool result offloading is well-understood in concept but Agno-specific implementation needs prototyping. Session summarization may have upstream support (Agno issue #19). |
| Deployment hardening | MEDIUM | On-prem is straightforward Docker Compose. All-in-one image has real tradeoffs. Multi-system routing is complex. UBI base images need testing. |

## Sources

- [dorny/paths-filter GitHub](https://github.com/dorny/paths-filter) -- Selective CI builds
- [Agno OpenTelemetry docs](https://docs.agno.com/integrations/observability/overview) -- OTel integration
- [Agno + Langfuse integration](https://langfuse.com/integrations/frameworks/agno-agents) -- Langfuse backend for Agno
- [Agno + SigNoz monitoring](https://signoz.io/docs/agno-monitoring/) -- SigNoz backend for Agno
- [Harness AI Deployment CI/CD](https://www.harness.io/blog/ai-deployment-in-production-orchestrate-llms-rag-agents) -- CI/CD pipeline patterns
- [AI Agent Versioning Medium article](https://medium.com/@nraman.n6/versioning-rollback-lifecycle-management-of-ai-agents-treating-intelligence-as-deployable-deac757e4dea) -- Four-layer versioning model
- [Microsoft AgentOps lifecycle](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/from-zero-to-hero-agentops---end-to-end-lifecycle-management-for-production-ai-a/4484922) -- End-to-end lifecycle management
- [AI Observability tools comparison](https://aimultiple.com/agentic-monitoring) -- 15 observability tools compared
- [Braintrust observability buyer's guide](https://www.braintrust.dev/articles/best-ai-observability-tools-2026) -- 2026 monitoring landscape
- [GitHub Actions monorepo guide](https://dev.to/pockit_tools/github-actions-in-2026-the-complete-guide-to-monorepo-cicd-and-self-hosted-runners-1jop) -- Monorepo CI/CD patterns
