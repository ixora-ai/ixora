---
phase: 01-selective-ci-builds-versioning
plan: 02
subsystem: ci-pipeline
tags: [github-actions, versions-manifest, release-automation, docker-digests]
dependency_graph:
  requires: [01-01]
  provides: [versions-json-manifest, release-notes-generation]
  affects: []
tech_stack:
  added: [softprops/action-gh-release@v2]
  patterns: [imagetools-digest-extraction, release-asset-upload, change-flag-propagation]
key_files:
  created: []
  modified:
    - .github/workflows/docker-images.yml
decisions:
  - Used docker buildx imagetools inspect with --format json for digest extraction over docker manifest inspect
  - Used softprops/action-gh-release@v2 for release asset upload over gh release upload CLI
  - Scoped contents:write to publish-manifest job only, keeping top-level permissions at contents:read
metrics:
  duration: 1m 38s
  completed: 2026-04-11T21:03:03Z
  tasks_completed: 1
  tasks_total: 1
  files_modified: 1
requirements_covered: [VER-02, VER-03]
---

# Phase 1 Plan 2: Version Manifest & Release Notes Summary

Added publish-manifest job that generates versions.json with per-image sha256 digests and change flags via docker buildx imagetools inspect, then uploads it as a GitHub Release asset with auto-generated release notes differentiating rebuilt vs re-tagged services.

## What Changed

A single new job `publish-manifest` was added to `.github/workflows/docker-images.yml` after all build, retag, and manifest jobs. The job has 6 steps:

1. **Checkout** -- `actions/checkout@v6` for repository access.

2. **Set up Docker Buildx** -- Required for `imagetools inspect` command.

3. **Log in to GHCR** -- Required to read image manifests from the private registry.

4. **Generate versions.json** -- A `generate_entry` shell function calls `docker buildx imagetools inspect` with `--format '{{json .Manifest}}'` to extract the sha256 digest for each image. The function builds a JSON object per image with fields: `image`, `tag`, `digest`, `changed`. The outer `jq -n` command assembles the final manifest with `version`, `timestamp`, and an `images` object containing entries for all four images (ixora-api, ixora-ui, ixora-mcp-server, ixora-db).

5. **Generate release body** -- Reads the `api_changed`, `ui_changed`, `mcp_changed`, `db_changed` outputs from the `detect-changes` job. Rebuilt services are listed in bold (`**ixora-api** - rebuilt`), re-tagged services in plain text (`ixora-ui - re-tagged (unchanged)`). Output written to `release-body.md`.

6. **Upload to release** -- `softprops/action-gh-release@v2` creates or updates the GitHub Release, attaching `versions.json` as an asset and setting the release body from `release-body.md`.

### Job Configuration

| Property | Value |
|----------|-------|
| needs | `[detect-changes, build, build-db, retag, manifest, manifest-single-arch]` |
| if | `always() && startsWith(github.ref, 'refs/tags/v')` |
| permissions | `contents: write`, `packages: read` |
| runs-on | `ubuntu-latest` |

The `if: always()` ensures the job runs even when upstream jobs were skipped (e.g., retag skipped on force_build, build skipped when nothing changed). The `startsWith(github.ref, 'refs/tags/v')` limits execution to tag pushes only (not workflow_dispatch dev builds).

### versions.json Schema

```json
{
  "version": "v0.0.12",
  "timestamp": "2026-04-11T15:30:00Z",
  "images": {
    "ixora-api": {
      "image": "ghcr.io/ibmi-agi/ixora-api",
      "tag": "v0.0.12",
      "digest": "sha256:abc123...",
      "changed": true
    },
    "ixora-ui": { "..." : "..." },
    "ixora-mcp-server": { "..." : "..." },
    "ixora-db": { "..." : "..." }
  }
}
```

### Security Design

The `contents: write` permission is scoped to the `publish-manifest` job only via per-job `permissions:` block. The top-level workflow permissions remain `contents: read, packages: write`. This follows the principle of least privilege -- only the job that needs to create/modify releases has write access to repository contents.

## Commits

| Task | Commit | Description |
|------|--------|-------------|
| 1 | d297673 | Add publish-manifest job for versions.json release asset |

## Deviations from Plan

None -- plan executed exactly as written.

## Threat Model Compliance

| Threat ID | Mitigation | Status |
|-----------|-----------|--------|
| T-01-06 | softprops/action-gh-release@v2 used as specified (widely adopted, first-party-quality action) | Accepted |
| T-01-07 | contents:write scoped to publish-manifest job only via per-job permissions block | Implemented |
| T-01-08 | Image digests are public metadata for verification, not secrets | Accepted |
| T-01-09 | if: always() ensures job runs; imagetools inspect failure causes step failure but release still created | Accepted |

## Verification Results

- YAML syntax: VALID
- publish-manifest job exists: PASS
- needs array correct (6 dependencies): PASS
- if condition (always + startsWith): PASS
- permissions block (contents:write, packages:read): PASS
- generate_entry function with imagetools inspect: PASS
- versions.json schema (version, timestamp, images with 4 entries): PASS
- Per-image fields (image, tag, digest, changed): PASS
- Release body differentiates rebuilt (bold) vs re-tagged (plain): PASS
- softprops/action-gh-release@v2 with files + body_path: PASS
- Top-level permissions unchanged (contents:read): PASS

## Self-Check: PASSED

- .github/workflows/docker-images.yml: FOUND
- .planning/phases/01-selective-ci-builds-versioning/01-02-SUMMARY.md: FOUND
- Commit d297673: FOUND
