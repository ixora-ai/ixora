# Roadmap: Ixora

## Overview

Transform Ixora's release pipeline from "rebuild everything on every tag" to selective builds with smart re-tagging, automated releases, and a hardened CLI upgrade path. The work flows along a strict dependency chain: CI must produce version manifests before releases can consume them, and releases must exist before CLI upgrades can be hardened against them. Three phases, each delivering a complete, independently verifiable capability.

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3): Planned milestone work
- Decimal phases (2.1, 2.2): Urgent insertions (marked with INSERTED)

Decimal phases appear between their surrounding integers in numeric order.

- [ ] **Phase 1: Selective CI Builds & Versioning** - Change detection, conditional builds, image re-tagging, version manifest, action upgrades
- [ ] **Phase 2: Release Automation** - Update /ixora-release skill, automate release workflow, single-command releases
- [ ] **Phase 3: CLI Upgrade Hardening** - Pull-before-update, rollback on failure, health validation, previous version tracking

## Phase Details

### Phase 1: Selective CI Builds & Versioning
**Goal**: CI pipeline only rebuilds images for services that actually changed, re-tags unchanged images, and publishes a version manifest -- cutting ~70% of build time while maintaining the invariant that every release tag resolves for every image
**Depends on**: Nothing (first phase)
**Requirements**: CI-01, CI-02, CI-03, CI-04, CI-05, CI-06, CI-07, VER-01, VER-02, VER-03, VER-04
**Success Criteria** (what must be TRUE):
  1. Pushing a version tag when only agent code changed rebuilds only the agentos-api image; carbon-ui and ibmi-mcp-server images are re-tagged without rebuild
  2. Changing a shared file (tools/*.yaml) triggers rebuilds of both agentos-api and ibmi-mcp-server images
  3. A versions.json manifest is published as a GitHub Release asset containing per-image digests and which services changed
  4. All GitHub Actions use current major versions and dorny/paths-filter is SHA-pinned
  5. First release after pipeline migration (no prior tag) force-builds all images successfully
**Plans:** 2 plans

Plans:
- [x] 01-01-PLAN.md -- Selective builds: change detection, conditional build matrix, re-tagging, action upgrades
- [x] 01-02-PLAN.md -- Version manifest: generate and publish versions.json with per-image digests and change flags

### Phase 2: Release Automation
**Goal**: Releasing a new version is a single command that leverages the selective build pipeline -- no manual image verification, no multi-step process
**Depends on**: Phase 1
**Requirements**: REL-01, REL-02, REL-03
**Success Criteria** (what must be TRUE):
  1. The /ixora-release skill produces correct releases that work with selective builds (version manifest generation, selective build awareness, updated verification)
  2. Release notes accurately indicate which services changed and which were re-tagged
  3. Cutting a release requires at most a single command from the developer
**Plans:** 1 plan

Plans:
- [x] 02-01-PLAN.md -- Release workflow + skill update: workflow_dispatch release.yml with version bump automation, updated /ixora-release skill with selective-build-aware verification

### Phase 3: CLI Upgrade Hardening
**Goal**: The ixora CLI upgrade path is resilient to partial failures -- images are pulled before config is written, failures trigger rollback, and post-upgrade health checks confirm the system is operational
**Depends on**: Phase 1 (version manifests must exist for digest comparison)
**Requirements**: CLI-01, CLI-02, CLI-03, CLI-04
**Success Criteria** (what must be TRUE):
  1. Running ixora upgrade downloads all images before writing the new version to .env -- a pull failure leaves the previous version intact
  2. If any image pull fails mid-upgrade, the CLI reverts .env to the previous version and reports which pulls failed
  3. After a successful upgrade, the CLI verifies all services start and respond before reporting success
  4. The previous version is persisted in .env so that explicit rollback is possible
**Plans:** 2 plans

Plans:
- [x] 03-01-PLAN.md -- Infrastructure: add throwOnError to runCompose, add IXORA_PREVIOUS_VERSION to KNOWN_KEYS
- [x] 03-02-PLAN.md -- Upgrade rewrite: hardened upgrade flow with rollback on pull/start/health failure, test coverage

## Progress

**Execution Order:**
Phases execute in numeric order: 1 -> 2 -> 3

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Selective CI Builds & Versioning | 0/2 | Planning complete | - |
| 2. Release Automation | 0/1 | Planning complete | - |
| 3. CLI Upgrade Hardening | 0/2 | Planning complete | - |
