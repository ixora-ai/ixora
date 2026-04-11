# Project Research Summary

**Project:** Ixora Release Pipeline Improvements
**Domain:** CI/CD selective builds, multi-image versioning, CLI-driven deployment upgrades
**Researched:** 2026-04-11
**Confidence:** HIGH

## Executive Summary

Ixora's current release pipeline rebuilds all three container images (API, UI, MCP server) on every version tag, regardless of what changed. Research confirms this is a well-understood monorepo CI/CD problem with proven solutions. The recommended approach is a four-phase pipeline -- detect changes via `dorny/paths-filter`, build only changed images, re-tag unchanged images via `docker buildx imagetools create`, and publish a version manifest to GitHub Releases. This requires one new GitHub Action dependency and zero new infrastructure. All existing tooling (GHCR, buildx, `gh` CLI, Docker Compose) is sufficient.

The architecture is straightforward: CI decides what changed, the manifest records it, images carry the version tag (built or re-tagged), and the CLI reads the manifest to pull selectively. The umbrella versioning strategy (single `vX.Y.Z` for all images) is the right call for 3-4 images with a small team -- independent per-service semver would add complexity without benefit. The CLI upgrade flow already works correctly and is transparent to selective builds; the enhancement is optional digest-based selective pulls.

The primary risks are concentrated in the CI change detection layer. `dorny/paths-filter` does not work with default settings on tag pushes (requires explicit `base` tag), shared files like `tools/*.yaml` must trigger rebuilds for both API and MCP server images, and re-tagging fails if the previous release tag is missing from the registry. All three risks have clear mitigations documented in the research. Secondary risks around CLI upgrade atomicity (partial pull failures, stale cached images, compose variable traps) should be addressed after the CI pipeline is stable.

## Key Findings

### Recommended Stack

The pipeline uses exclusively existing infrastructure plus one new GitHub Action. All action versions have been verified against April 2026 releases. The current workflow needs version bumps (checkout v4->v6, docker actions v3->v4, build-push v6->v7) but these are Node 24 runtime migrations with no API changes.

**Core technologies:**
- `dorny/paths-filter@v4` (SHA-pinned): change detection between release tags -- only third-party action, single maintainer, pin by SHA
- `docker buildx imagetools create`: re-tag unchanged images server-side in registry -- zero compute, seconds to complete
- `versions.json` (GitHub Release asset): version manifest recording per-image digests and change status -- CLI reads this for selective pulls
- Umbrella `vX.Y.Z` tagging: single version for all images -- matches existing CLI expectations, no compatibility matrix needed
- Registry + GHA dual cache: persistent registry cache primary, GHA 10GB cache fallback -- already in use, already correct

**Critical version requirements:**
- Actions Runner v2.327.1+ for Node 24 actions (GitHub-hosted runners meet this)
- `fetch-depth: 0` required on checkout for tag-to-tag diffs
- Classic PATs for GHCR client pulls (fine-grained tokens do NOT support GHCR)

### Expected Features

**Must have (table stakes):**
- Selective CI builds + image re-tagging -- unblocks fast iteration, every subsequent feature benefits
- Umbrella versioning in CI -- completes the release pipeline, already decided
- Automated release workflow -- tag push triggers everything, no manual steps beyond tagging
- Entitlement checking (GitHub #61) -- MVP label, hard external dependency (June 15 deadline)
- OTel tracing + session inspection (GitHub #62) -- non-negotiable for enterprise; Agno has built-in support
- CI test execution + Makefile (GitHub #78, #83) -- basic developer experience, do alongside other work

**Should have (competitive):**
- Thumbs up/down feedback (GitHub #63) -- low complexity, captures advisory board signal from day one
- Token budget management + tool result offloading (GitHub #65) -- critical for production IBM i queries returning 10K+ rows
- Agent version metadata + drift detection -- IBM i ops teams expect configuration management
- Version rollback (explicit `ixora rollback` command) -- store previous version in `.env`

**Defer (v2+):**
- Feedback-driven agent improvement automation -- start with manual curation, automate later
- All-in-one container image -- build only if a customer requires it
- Multi-system agent routing -- current per-deployment system support is adequate
- On-prem deployment validation -- largely documentation + testing, can run in parallel
- Python package agent delivery -- zero proven need, container rebuild is sufficient

### Architecture Approach

The release pipeline has four components communicating through a version manifest: CI Pipeline (detects changes, builds/re-tags, publishes manifest), Version Manifest (records per-image digests and change status as a GitHub Release asset), Compose Template (generates docker-compose.yml with `${IXORA_VERSION}` -- no structural changes needed), and CLI Upgrade (fetches manifest, compares digests, pulls selectively). The key invariant is that every release tag resolves for every image, maintained by the re-tag step.

**Major components:**
1. **CI Pipeline** (`.github/workflows/docker-images.yml`) -- detect-changes -> build (changed) -> retag (unchanged) -> manifest -> publish
2. **Version Manifest** (`versions.json` in GitHub Release) -- per-image digest, changed flag, previous_tag, cli_min_version, breaking_changes
3. **CLI Upgrade** (`ixora-cli/src/commands/upgrade.ts`) -- fetch manifest, compare local digests, pull selectively, health check
4. **Compose Template** (unchanged) -- `${IXORA_VERSION:-latest}` interpolation continues to work as-is

### Critical Pitfalls

1. **paths-filter fails on tag pushes** -- must set explicit `base` parameter to previous release tag; default behavior returns all files as changed. This is the single most important thing to get right.
2. **Shared files missed by path filters** -- `tools/*.yaml` affects both API and MCP server images. Must map every file to which image(s) it affects. Miscategorization causes tool definition drift between images.
3. **Re-tagging non-existent previous tag** -- first release, deleted tag, or failed previous build breaks the re-tag chain. Verify source exists before re-tagging; fall back to full build.
4. **Partial upgrade failure leaves mixed versions** -- CLI updates `.env` BEFORE pulling images. If a pull fails, client is stuck with mismatched versions. Reverse the order: pull first, then update config.
5. **ppc64le QEMU builds are fragile** -- 2-5x slower, prone to segfaults during C extension compilation. Wheel server health check before build; consider making ppc64le optional for releases.

## Implications for Roadmap

Based on research, the work divides into four natural phases ordered by dependency chain and risk profile.

### Phase 1: CI Selective Builds + Re-tagging
**Rationale:** Everything downstream depends on accurate change detection and working re-tags. Pure CI infrastructure with zero client-facing impact. If anything breaks, revert to building everything.
**Delivers:** detect-changes job, conditional build/retag matrix, `versions.json` manifest published to GitHub Releases, workflow_dispatch override for force-builds
**Addresses:** Selective CI builds, image re-tagging, umbrella versioning in CI, automated release workflow
**Avoids:** paths-filter tag push failure (Pitfall #1), shared file miscategorization (Pitfall #3), missing previous tag (Pitfall #2), manifest type conversion (Pitfall #13)
**Includes:** Action version upgrades (checkout v6, docker actions v4, build-push v7), SHA pinning for dorny/paths-filter

### Phase 2: CLI Manifest Consumption + Upgrade Hardening
**Rationale:** Depends on Phase 1 producing manifests. The CLI enhancement is additive -- falls back to full pull if manifest unavailable. Also addresses the existing vulnerability where `.env` is updated before pulls succeed.
**Delivers:** `fetchVersionManifest()` in CLI, digest-based selective pull, `cli_min_version` check, upgrade output showing changed vs skipped, pull-before-config-update ordering fix
**Addresses:** Version rollback, service-level health checks, upgrade pre-flight checks, breaking change handling
**Avoids:** Partial upgrade failure (Pitfall #4), stale cached images (Pitfall #5), compose variable substitution traps (Pitfall #9)

### Phase 3: Observability + Entitlement
**Rationale:** These are the two highest-priority non-pipeline features. Entitlement has a hard external deadline (June 15). Observability is table stakes for enterprise V1. Both are independent of each other and of the pipeline work, but benefit from faster releases enabled by Phases 1-2.
**Delivers:** Agno OTel tracing integration, session inspection UI, LLM audit logging, basic cost tracking, license validation on IBM i connection, license status API/UI
**Addresses:** OTel tracing (GitHub #62), entitlement checking (GitHub #61), session inspection, cost tracking
**Avoids:** No critical pipeline pitfalls; standard integration work

### Phase 4: Feedback + Developer Experience
**Rationale:** Lower urgency, high value. Feedback collection captures advisory board signal. Developer experience items (Makefile, CI tests, env cleanup) are low complexity and can be interleaved with other work.
**Delivers:** Thumbs up/down UI component, feedback storage API, session data export mechanism, Makefile, CI pytest execution, env var cleanup
**Addresses:** Feedback collection (GitHub #63), Makefile (GitHub #83), CI tests (GitHub #78), env config (GitHub #82)

### Phase 5 (Future): Token Optimization + Deployment Hardening
**Rationale:** High complexity features that need design iteration. Not blocking initial enterprise deployment but critical for production scale.
**Delivers:** Tool result offloading for large SQL results, session summarization, token budget management, on-prem deployment validation, optional all-in-one container
**Addresses:** Token optimization (GitHub #65), deployment hardening (GitHub #64)

### Phase Ordering Rationale

- Phase 1 before Phase 2: The CLI cannot consume manifests that do not exist yet. CI produces, CLI consumes.
- Phase 1-2 before Phase 3-4: Faster release cycle from selective builds accelerates all subsequent feature delivery. Every bug fix, every feature addition benefits from not rebuilding 3 images.
- Phase 3 (entitlement) has an external deadline: June 15 dependency on IBM LPP/LPO team means work should start early even if the API shape is uncertain. Start with stub implementation.
- Phase 4 is interleave-friendly: Feedback UI and Makefile are small, independent items that can fill gaps between larger phases.
- Phase 5 deferred deliberately: Tool result offloading and session summarization need prototyping against Agno's internals. Attempting them before the pipeline is stable creates too many moving parts.

### Research Flags

Phases likely needing deeper research during planning:
- **Phase 1 (CI Selective Builds):** The GitHub Actions matrix `if` conditions cannot dynamically reference matrix variables. The actual implementation needs `fromJSON()` or per-image job separation. Research the exact YAML syntax before writing the workflow.
- **Phase 3 (Entitlement):** External dependency on IBM LPP/LPO registration API. The Ixora-side implementation is straightforward, but the entitlement API shape depends on what the IBM i team delivers. Research needed once API spec is available.
- **Phase 3 (Observability):** Agno OTel integration is documented but the specific Langfuse self-hosted deployment alongside the existing Docker Compose stack needs validation. Research whether Langfuse can share the existing PostgreSQL instance.
- **Phase 5 (Token Optimization):** Tool result offloading pattern against Agno's tool result handling needs prototyping. Session summarization may have upstream support (Agno issue #19). Check before building.

Phases with standard patterns (skip research-phase):
- **Phase 2 (CLI Manifest):** Well-documented Node.js patterns. `docker image inspect`, JSON parsing, digest comparison are all standard.
- **Phase 4 (Feedback + DX):** Thumbs up/down is a trivial UI + API pattern. Makefile and CI pytest are boilerplate.

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | HIGH | All action versions verified against GitHub release pages (April 2026). `dorny/paths-filter` base parameter for tags confirmed in issue tracker. `imagetools create` verified against Docker docs. No ambiguity. |
| Features | HIGH | Table stakes features well-understood from industry patterns and GitHub issues. Entitlement checking drops to MEDIUM due to external dependency. Token optimization is MEDIUM due to Agno-specific implementation unknowns. |
| Architecture | HIGH | Four-component architecture (CI, manifest, compose, CLI) has clear boundaries and proven patterns. The key design decisions (umbrella version, manifest as release asset, re-tag via imagetools) are all well-documented. |
| Pitfalls | HIGH | 13 pitfalls identified with specific prevention strategies. Critical pitfalls (#1-#5) all have GitHub issue references or Docker documentation confirming the failure modes. ppc64le fragility (#6) is directly observed in the current build. |

**Overall confidence:** HIGH

### Gaps to Address

- **GitHub Actions matrix dynamic `if` conditions:** The architecture describes conditional build vs retag per image, but the exact YAML syntax for dynamically conditioning matrix jobs needs validation. May require separate jobs per image instead of a single matrix.
- **Entitlement API shape:** Depends on IBM LPP/LPO team (June 15). Start with interface definition, implement against stub, swap to real API when available.
- **Langfuse deployment model:** Can Langfuse share the existing PostgreSQL instance or does it need its own? Does it fit within the existing Docker Compose stack or require a separate profile?
- **Shell script (`ixora.sh`) deprecation timeline:** Two CLIs are drifting (Pitfall #11). Need a decision: backport selective pull to shell script, or set a cutover date and deprecate.
- **ppc64le as optional platform:** Research suggests making ppc64le non-blocking for releases. Need to validate with stakeholders whether any current clients depend on ppc64le images.

## Sources

### Primary (HIGH confidence)
- [dorny/paths-filter v4](https://github.com/dorny/paths-filter) -- change detection, base parameter for tags
- [Docker buildx imagetools create](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/) -- registry-side re-tagging
- [Docker build-push-action v7](https://github.com/docker/build-push-action/releases) -- current build action
- [GHCR Container Registry docs](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) -- registry constraints
- [Docker build cache backends](https://docs.docker.com/build/cache/backends/) -- registry vs GHA cache
- [CVE-2025-30066 CISA advisory](https://www.cisa.gov/news-events/alerts/2025/03/18/supply-chain-compromise-third-party-github-action-cve-2025-30066) -- tj-actions compromise
- [Agno OpenTelemetry docs](https://docs.agno.com/integrations/observability/overview) -- OTel integration
- [Agno + Langfuse integration](https://langfuse.com/integrations/frameworks/agno-agents) -- observability backend

### Secondary (MEDIUM confidence)
- [GitHub Actions monorepo guide (2026)](https://dev.to/pockit_tools/github-actions-in-2026-the-complete-guide-to-monorepo-cicd-and-self-hosted-runners-1jop) -- CI/CD patterns
- [STN-DTS selective CI guide](https://stn-dts.github.io/2025/10/21/monorepo-github-actions.html) -- monorepo filtering
- [docker/buildx#2481](https://github.com/docker/buildx/issues/2481) -- manifest type conversion
- [docker/buildx#2229](https://github.com/docker/buildx/issues/2229) -- imagetools concurrent map panic
- [docker/compose#8548](https://github.com/docker/compose/issues/8548) -- pull abort behavior
- [GitHub community #177617](https://github.com/orgs/community/discussions/177617) -- classic PAT sunset

### Tertiary (LOW confidence)
- Agno issue #19 (session summarization) -- upstream feature, status unknown
- ppc64le self-hosted runner feasibility -- no concrete investigation yet

---
*Research completed: 2026-04-11*
*Ready for roadmap: yes*
