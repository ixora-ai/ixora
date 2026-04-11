# Requirements: Ixora

**Defined:** 2026-04-11
**Core Value:** An agent runtime that allows AI agents to safely operate enterprise systems within IBM i's governed environment

## v1 Requirements

Requirements for the first milestone: Release Pipeline & Deployment Hardening.

### CI/CD Pipeline

- [ ] **CI-01**: Selective image builds — only rebuild container images for services whose source files changed
- [ ] **CI-02**: Path-based change detection handles tag pushes correctly (dorny/paths-filter with explicit base tag resolution)
- [ ] **CI-03**: Unchanged images are re-tagged with the new version via `docker buildx imagetools create` (zero rebuild, seconds to complete)
- [ ] **CI-04**: Shared file changes (tools/*.yaml, tools/toolsets.json) trigger rebuilds of both agentos-api AND ibmi-mcp-server images
- [ ] **CI-05**: GitHub Actions upgraded to current major versions (build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6, checkout v6)
- [ ] **CI-06**: Third-party actions (dorny/paths-filter) are SHA-pinned to prevent supply chain attacks
- [ ] **CI-07**: Infrastructure file changes (.github/workflows/**, Dockerfile*, docker-compose.yml) trigger rebuild of all images

### Release Process

- [ ] **REL-01**: Update `/ixora-release` skill to work with selective build pipeline (version manifest generation, selective build awareness, updated verification steps)
- [ ] **REL-02**: Automatic release structure on merges to main — CI builds and tags images on merge, reducing manual release steps (exact trigger strategy needs further discussion)
- [ ] **REL-03**: Release process is simple enough that cutting a new release is a single command or automatic on merge

### Versioning & Distribution

- [ ] **VER-01**: Umbrella version — single semver tag (e.g., v0.6.0) applied to all images per release
- [ ] **VER-02**: Version manifest (versions.json) published as GitHub Release asset, containing per-service image digests
- [ ] **VER-03**: Release notes indicate which services actually changed in each release
- [ ] **VER-04**: First-release bootstrap — CI detects "no prior version" and force-builds all images

### CLI Upgrade Hardening

- [ ] **CLI-01**: Pull-before-update ordering — download images before writing new version to .env (fix current vulnerability)
- [ ] **CLI-02**: Rollback on partial failure — if any image pull fails, revert .env to previous version
- [ ] **CLI-03**: Post-upgrade health validation — verify all services start and respond after upgrade
- [ ] **CLI-04**: Previous version persisted in .env for explicit rollback support

## v2 Requirements

Deferred to future milestones. Tracked but not in current roadmap.

### Observability (GH #62)

- **OBS-01**: Agent execution tracing via Agno's built-in OTel support
- **OBS-02**: Session inspection — drill into conversation + tool history
- **OBS-03**: LLM request audit logging with timestamps, token counts, tool calls
- **OBS-04**: Basic cost tracking — token usage per agent, per session, per user

### Entitlement Checking (GH #61)

- **ENT-01**: License validation on first IBM i connection (per-LPAR model)
- **ENT-02**: License status visibility for admins
- **ENT-03**: Block agent operations if system is unlicensed

### Feedback Collection (GH #63)

- **FBK-01**: Thumbs up/down rating per agent response
- **FBK-02**: Optional comment field on negative feedback
- **FBK-03**: Feedback stored in PostgreSQL, queryable via API

### Agent Design & Evals

- **AGT-01**: Agent-tool architecture redesign (GH #87)
- **AGT-02**: Agent evaluation framework and benchmarks
- **AGT-03**: Security Posture Assessment Team — domain-specialized agents (GH #73)
- **AGT-04**: YAML manifest-driven agent definitions with factory builder (GH #25)

### Agent Studio (GH #56, #57, #58)

- **STU-01**: Agent Factory & Registry backend
- **STU-02**: Tool Builder UI
- **STU-03**: Agent Builder UI

### Developer Experience (GH #78, #80, #82, #83)

- **DX-01**: Makefile for common workflows
- **DX-02**: Rename IAASSIST_ env vars to IXORA_
- **DX-03**: Consolidate environment config and gitignore
- **DX-04**: Add pytest to CI validation workflow
- **DX-05**: Promote auth overlay to a compose profile (GH #77)

### Token Optimization (GH #19, #48, #65)

- **TOK-01**: Tool result offloading for multi-agent workflows
- **TOK-02**: Session summaries for long conversations
- **TOK-03**: Agno tool result compression

### Deployment Hardening (GH #64)

- **DEP-01**: On-prem deployment validation
- **DEP-02**: Upgrade pre-flight checks (disk space, Docker running)
- **DEP-03**: Service-level health checks in `ixora status`

### Multi-System (GH #34, #45, #66)

- **MSY-01**: Multi-system agent routing at tool-call level
- **MSY-02**: Multi-system IBM i auth in ixora.sh/CLI

## Out of Scope

| Feature | Reason |
|---------|--------|
| Wallaroo AI Starterkit integration | Separate delivery vehicle, not in scope |
| S112 platform packaging | Handled by separate team |
| Python package agent delivery | Deferred unless container rebuild cycle becomes bottleneck |
| Kubernetes support | Docker Compose serves IBM i customer base; K8s adds complexity without clear demand |
| Custom observability infrastructure | Use Agno's built-in OTel + Langfuse, don't build from scratch |
| Open source distribution | Agents are private IP, distributed via GHCR with token auth |
| `tj-actions/changed-files` | Compromised in supply chain attack (CVE-2025-30066), do not use |

## Traceability

Which phases cover which requirements. Updated during roadmap creation.

| Requirement | Phase | Status |
|-------------|-------|--------|
| CI-01 | Phase 1 | Pending |
| CI-02 | Phase 1 | Pending |
| CI-03 | Phase 1 | Pending |
| CI-04 | Phase 1 | Pending |
| CI-05 | Phase 1 | Pending |
| CI-06 | Phase 1 | Pending |
| CI-07 | Phase 1 | Pending |
| VER-01 | Phase 1 | Pending |
| VER-02 | Phase 1 | Pending |
| VER-03 | Phase 1 | Pending |
| VER-04 | Phase 1 | Pending |
| REL-01 | Phase 2 | Pending |
| REL-02 | Phase 2 | Pending |
| REL-03 | Phase 2 | Pending |
| CLI-01 | Phase 3 | Pending |
| CLI-02 | Phase 3 | Pending |
| CLI-03 | Phase 3 | Pending |
| CLI-04 | Phase 3 | Pending |

**Coverage:**
- v1 requirements: 18 total
- Mapped to phases: 18
- Unmapped: 0

---
*Requirements defined: 2026-04-11*
*Last updated: 2026-04-11 after roadmap creation*
