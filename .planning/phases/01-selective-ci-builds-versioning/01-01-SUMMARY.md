---
phase: 01-selective-ci-builds-versioning
plan: 01
subsystem: ci-pipeline
tags: [github-actions, docker, ci-cd, selective-builds, change-detection]
dependency_graph:
  requires: []
  provides: [selective-build-pipeline, detect-changes-job, retag-job, dynamic-matrix]
  affects: [01-02]
tech_stack:
  added: [dorny/paths-filter@v4.0.1]
  patterns: [dynamic-matrix-generation, tag-to-tag-diff, zero-rebuild-retag]
key_files:
  created: []
  modified:
    - .github/workflows/docker-images.yml
decisions:
  - Used dynamic matrix via fromJSON instead of per-step if conditions for cleaner selective builds
  - Extracted ixora-db into separate build-db job rather than conditional matrix exclude
  - Retag job uses per-step if conditions (one step per image) for clarity over matrix approach
metrics:
  duration: 2m 7s
  completed: 2026-04-11T20:58:00Z
  tasks_completed: 1
  tasks_total: 1
  files_modified: 1
requirements_covered: [CI-01, CI-02, CI-03, CI-04, CI-05, CI-06, CI-07, VER-01, VER-04]
---

# Phase 1 Plan 1: Selective CI Build Pipeline Summary

Restructured docker-images.yml from rebuild-all-on-every-tag to selective pipeline with dorny/paths-filter change detection, dynamic build matrix, zero-rebuild retag for unchanged images, and all GitHub Actions upgraded to current major versions.

## What Changed

The single-file `docker-images.yml` workflow was transformed from a monolithic 9-job build matrix (3 images x 3 platforms every time) into a selective pipeline with 6 job groups:

1. **detect-changes** -- New job using `dorny/paths-filter` (SHA-pinned to `fbd0ab8f3e69293af611ebaee6363fc25e6d187d`, v4.0.1) that compares the current tag push against the previous tag. Outputs per-service change flags (api, ui, mcp, db, infra) and a computed dynamic build matrix as JSON.

2. **build** -- Modified to use `fromJSON(needs.detect-changes.outputs.build_images)` for dynamic matrix. Only images whose source files changed (or force_build/infra triggered) enter the build matrix. Still builds across 3 platforms (amd64, arm64, ppc64le).

3. **build-db** -- New job extracted from the build matrix. Handles ixora-db (ppc64le-only) separately with its own conditional (`db_changed == 'true'`).

4. **retag** -- New job that re-tags unchanged images via `docker buildx imagetools create`. Operates at the manifest level without downloading layers (~2-3 seconds per image). Per-step conditionals ensure only unchanged services are re-tagged.

5. **manifest** -- Modified to use dynamic matrix from detect-changes (only creates manifests for built images). Re-tagged images already have their manifest created by the retag job.

6. **manifest-single-arch** -- Modified to depend on `[detect-changes, build-db]` with conditional execution.

### Action Version Upgrades

| Action | Before | After |
|--------|--------|-------|
| actions/checkout | v4 | v6 |
| docker/build-push-action | v6 | v7 |
| docker/setup-buildx-action | v3 | v4 |
| docker/login-action | v3 | v4 |
| docker/setup-qemu-action | v3 | v4 |

### Path-to-Service Mapping

| Service | Watched Paths |
|---------|--------------|
| api (ixora-api) | app/**, agents/**, auth/**, db/**, knowledge/**, learnings/**, teams/**, workflows/**, scripts/**, tools/**, Dockerfile, requirements*.txt, pyproject.toml |
| ui (ixora-ui) | carbon-ui/** |
| mcp (ixora-mcp-server) | tools/*.yaml, tools/toolsets.json, Dockerfile.mcp-tools |
| db (ixora-db) | Dockerfile.pgvector |
| infra (triggers all) | .github/workflows/**, Dockerfile*, compose.yaml, compose.auth.yaml, deploy/docker-compose.yml |

### Key Design Decisions

- **Dynamic matrix via JSON output**: The detect-changes job computes a JSON array of images to build, consumed by `fromJSON()` in the build and manifest jobs. This avoids GitHub Actions' limitation of not supporting dynamic output access via matrix keys.

- **Separate build-db job**: ixora-db is ppc64le-only and was previously handled via matrix exclude. Extracting it into its own job simplifies the main build matrix and makes the conditional logic explicit.

- **Per-step retag conditions**: The retag job uses individual steps with `if:` conditions per image rather than a matrix. This avoids the complexity of matrix includes with expressions and keeps the logic readable.

- **force_build bootstrap**: When no previous tag exists (first release), all services are force-built. This satisfies VER-04.

## Commits

| Task | Commit | Description |
|------|--------|-------------|
| 1 | 558dc20 | Restructure docker-images.yml with selective builds |

## Deviations from Plan

None -- plan executed exactly as written.

## Threat Model Compliance

| Threat ID | Mitigation | Status |
|-----------|-----------|--------|
| T-01-01 | dorny/paths-filter SHA-pinned to fbd0ab8f3e69293af611ebaee6363fc25e6d187d | Implemented |
| T-01-02 | Per-job permissions blocks with minimum scopes (contents: read + packages: write) | Implemented |
| T-01-03 | tj-actions/changed-files excluded; using dorny/paths-filter instead | Implemented |
| T-01-04 | Accepted -- repository access control is the mitigation | N/A |
| T-01-05 | Accepted -- no secrets in build logs | N/A |

## Verification Results

- YAML syntax: VALID
- Zero occurrences of old action versions (checkout@v4, build-push-action@v6, setup-buildx@v3, login-action@v3, setup-qemu@v3): PASS
- detect-changes job with all required outputs: PASS
- dorny/paths-filter SHA-pinned: PASS
- fetch-depth: 0 in detect-changes checkout: PASS
- Dynamic matrix via fromJSON: PASS
- retag job with imagetools create: PASS
- build-db job for ppc64le-only: PASS
- Shared files (tools/**) in both api and mcp filters: PASS
- Infrastructure changes in infra filter: PASS

## Self-Check: PASSED

- .github/workflows/docker-images.yml: FOUND
- .planning/phases/01-selective-ci-builds-versioning/01-01-SUMMARY.md: FOUND
- Commit 558dc20: FOUND
