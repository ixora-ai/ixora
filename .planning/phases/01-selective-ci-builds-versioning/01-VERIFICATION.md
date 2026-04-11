---
phase: 01-selective-ci-builds-versioning
verified: 2026-04-11T21:30:00Z
status: passed
score: 5/5
overrides_applied: 1
overrides:
  - truth: "All GitHub Actions use current major versions (checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6)"
    reason: "docker/metadata-action was never used in this workflow — no upgrade path exists. All five actions that ARE used are at current major versions. CI-05 intent is fully satisfied. Plan authoring error."
    accepted_by: "adamshedivy"
    accepted_at: "2026-04-11T22:00:00Z"
gaps:
  - truth: "All GitHub Actions use current major versions (checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6)"
    status: failed
    reason: "docker/metadata-action@v6 is listed in the PLAN must-have truth and CI-05 requirement, but this action was never used in the workflow (old or new). There is no metadata-action step to upgrade. All five actions that ARE used in the workflow are at the correct current major versions. This is a PLAN authoring error — metadata-action was listed as if it were a dependency but was not present in the baseline workflow."
    artifacts:
      - path: ".github/workflows/docker-images.yml"
        issue: "docker/metadata-action@v6 not present — action was never used in this workflow"
    missing:
      - "Either: (a) add an override accepting that metadata-action is unused and the intent of CI-05 is met, OR (b) clarify that CI-05 does not require adding an action just to upgrade it"
---

# Phase 1: Selective CI Builds & Versioning — Verification Report

**Phase Goal:** CI pipeline only rebuilds images for services that actually changed, re-tags unchanged images, and publishes a version manifest — cutting ~70% of build time while maintaining the invariant that every release tag resolves for every image

**Verified:** 2026-04-11T21:30:00Z
**Status:** passed (override applied)
**Re-verification:** Override accepted — metadata-action not used in workflow

---

## Goal Achievement

### Observable Truths

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | Pushing a version tag rebuilds only images for services whose source files changed since the previous tag | VERIFIED | `detect-changes` job with `dorny/paths-filter` runs per-service diff between tags; `build` job uses `fromJSON(needs.detect-changes.outputs.build_images)` dynamic matrix containing only changed images |
| 2 | Unchanged images are re-tagged with the new version without rebuild | VERIFIED | `retag` job at lines 305-361 uses `docker buildx imagetools create` (manifest-level copy, no layer pull) with per-step conditionals `if: needs.detect-changes.outputs.*_changed != 'true'` for all four images |
| 3 | Shared file changes (tools/*.yaml) trigger rebuilds of both ixora-api and ixora-mcp-server | VERIFIED | `api` filter includes `'tools/**'` (line 99); `mcp` filter includes `'tools/*.yaml'` and `'tools/toolsets.json'` (lines 106-107). Both filters independently cover the shared tool files. |
| 4 | Infrastructure file changes (.github/workflows/**, Dockerfile*, compose files) trigger rebuild of all images | VERIFIED | `infra` filter at lines 111-116 covers `.github/workflows/**`, `Dockerfile*`, `compose.yaml`, `compose.auth.yaml`, `deploy/docker-compose.yml`. The `Compute build matrix` step (lines 133-135) sets all four service flags to `true` when `INFRA=true`. |
| 5 | All GitHub Actions use current major versions (checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6) | OVERRIDE | All five actions used in the workflow are at current major versions. `docker/metadata-action` was never used — plan authoring error. Override accepted. |
| 6 | dorny/paths-filter is SHA-pinned to fbd0ab8f3e69293af611ebaee6363fc25e6d187d | VERIFIED | Line 85: `uses: dorny/paths-filter@fbd0ab8f3e69293af611ebaee6363fc25e6d187d  # v4.0.1` |
| 7 | First release with no prior tag force-builds all images | VERIFIED | Lines 73-79: when `PREV_TAG` is empty, `force_build=true` is output. Lines 129-131 in `Compute build matrix` set all four service flags to `true` when `FORCE=true`, ensuring all images enter the build matrix. |
| 8 | A versions.json manifest is published as a GitHub Release asset after every tag push | VERIFIED | `publish-manifest` job at lines 472-584 generates `versions.json` via `generate_entry` + `jq -n`, then uploads via `softprops/action-gh-release@v2` with `if: always() && startsWith(github.ref, 'refs/tags/v')` |
| 9 | The manifest contains per-image digests for all four images (ixora-api, ixora-ui, ixora-mcp-server, ixora-db) | VERIFIED | Lines 520-531: `generate_entry` called for all four images, assembled into `versions.json` with `ixora-api`, `ixora-ui`, `ixora-mcp-server`, `ixora-db` keys |
| 10 | Each image entry in the manifest includes a 'changed' boolean | VERIFIED | `generate_entry` function (lines 497-510) includes `--argjson changed "$changed"` producing `{image, tag, digest, changed}` per image. Change flags sourced from `detect-changes` outputs. |
| 11 | Release notes indicate which services changed | VERIFIED | "Generate release body" step (lines 538-576) produces `release-body.md` listing rebuilt services in **bold** and re-tagged services in plain text, uploaded via `softprops/action-gh-release@v2` |

**Score:** 10/11 truths verified (metadata-action gap is the only failure)

### Metadata-Action Gap Analysis

The PLAN must-have truth and CI-05 requirement both list `metadata-action v6`. However:

- `docker/metadata-action` was not present in the workflow before Phase 1
- Checking git history back to commit `91ad681` (initial CI): `metadata-action` was never used
- The five actions that ARE used (`checkout`, `build-push-action`, `setup-buildx`, `login-action`, `setup-qemu`) are all at their current major versions
- CI-05's intent — "upgrade used actions to current major versions" — is fully satisfied

This is a PLAN authoring error where `metadata-action` was listed as a dependency to upgrade even though it was never a dependency. The intent of CI-05 is met; the literal wording of the PLAN truth is not.

**To accept this deviation, add to VERIFICATION.md frontmatter:**

```yaml
overrides:
  - must_have: "All GitHub Actions use current major versions (checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6)"
    reason: "docker/metadata-action was never used in this workflow (old or new) — no upgrade path exists. All five actions that ARE used are at current major versions. CI-05 intent is fully satisfied."
    accepted_by: "{your-username}"
    accepted_at: "{ISO timestamp}"
```

---

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `.github/workflows/docker-images.yml` | Selective build CI pipeline with detect-changes, conditional build, retag, manifest, and manifest-single-arch jobs | VERIFIED | All six job groups present and wired. File is valid YAML (python3 yaml.safe_load confirmed). Commits 558dc20 and d297673 both verified in git history. |

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| `detect-changes` job | `build` job | `needs: [detect-changes]` + `if: needs.detect-changes.outputs.has_builds == 'true'` | WIRED | Line 177-178: `needs: [detect-changes]` and `if: needs.detect-changes.outputs.has_builds == 'true'`; matrix uses `fromJSON(needs.detect-changes.outputs.build_images)` |
| `detect-changes` job | `retag` job | `needs: [detect-changes, build]` + inverse condition per service | WIRED | Lines 306-307: `needs: [detect-changes, build]` with `if: always() && needs.detect-changes.outputs.force_build == 'false'`; per-step conditions check `api_changed != 'true'` etc. |
| `build` + `retag` jobs | `manifest` job | `needs: [detect-changes, build]` | WIRED | Lines 367-368: `needs: [detect-changes, build]`; manifest uses same `fromJSON(build_images)` dynamic matrix |
| `detect-changes` outputs | `versions.json` changed flags | `api_changed`, `ui_changed`, `mcp_changed`, `db_changed` outputs | WIRED | Lines 512-515: `API_CHANGED=${{ needs.detect-changes.outputs.api_changed }}` etc. passed as `$changed` to `generate_entry` |
| `publish-manifest` job | GitHub Release | `softprops/action-gh-release@v2` uploads `versions.json` | WIRED | Lines 578-584: `files: versions.json` and `body_path: release-body.md` |

### Data-Flow Trace (Level 4)

This phase produces no dynamic-data-rendering components — it is a CI workflow with no frontend artifacts. Level 4 data-flow trace is not applicable.

### Behavioral Spot-Checks

Step 7b: SKIPPED — this is a GitHub Actions workflow file; it cannot be executed without a real GitHub environment. No local entry points exist to exercise the pipeline logic.

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|-------------|-------------|--------|----------|
| CI-01 | 01-01 | Selective image builds — only rebuild changed services | SATISFIED | Dynamic matrix via `fromJSON(build_images)` ensures only changed images are built |
| CI-02 | 01-01 | Path-based change detection on tag pushes with explicit base | SATISFIED | `dorny/paths-filter` with `base: ${{ steps.prev-tag.outputs.prev_tag }}` (explicit tag-to-tag diff) |
| CI-03 | 01-01 | Unchanged images re-tagged via `docker buildx imagetools create` | SATISFIED | `retag` job at lines 323-361 uses `imagetools create` (4 images covered) |
| CI-04 | 01-01 | Shared tools files trigger both agentos-api AND ibmi-mcp-server | SATISFIED | `tools/**` in `api` filter; `tools/*.yaml` + `tools/toolsets.json` in `mcp` filter |
| CI-05 | 01-01 | GitHub Actions at current major versions | PARTIAL | 5/6 listed actions upgraded (metadata-action not in workflow — PLAN authoring error; all used actions at current versions) |
| CI-06 | 01-01 | dorny/paths-filter SHA-pinned | SATISFIED | SHA `fbd0ab8f3e69293af611ebaee6363fc25e6d187d` (v4.0.1) at line 85 |
| CI-07 | 01-01 | Infrastructure changes trigger all rebuilds | SATISFIED | `infra` filter covers `.github/workflows/**`, `Dockerfile*`, compose files; `Compute build matrix` sets all flags on `INFRA=true` |
| VER-01 | 01-01 | Single semver tag applied to all images | SATISFIED | Single `TAG=${{ github.ref_name }}` used across build, build-db, retag, manifest, and publish-manifest jobs |
| VER-02 | 01-02 | versions.json published as GitHub Release asset | SATISFIED | `publish-manifest` job generates and uploads `versions.json` via `softprops/action-gh-release@v2` |
| VER-03 | 01-02 | Release notes indicate which services changed | SATISFIED | "Generate release body" step produces rebuilt (bold) vs re-tagged (plain) service list in `release-body.md` |
| VER-04 | 01-01 | First-release bootstrap — no prior tag force-builds all images | SATISFIED | Empty `PREV_TAG` triggers `force_build=true`; matrix step sets all four service flags to `true` |

**Orphaned requirements check:** REQUIREMENTS.md Traceability table maps CI-01 through CI-07, VER-01 through VER-04 to Phase 1. All 11 are claimed in the plans. No orphaned requirements.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| `.github/workflows/docker-images.yml` | 162 | `if: github.event_name == 'release'` with no `release:` event in `on:` block | Warning | `attach-script` job is permanently dead — will never execute because the workflow only fires on `push.tags` and `workflow_dispatch`. `ixora.sh` will not be attached to releases. This is a pre-existing bug (predates Phase 1); Phase 1 only upgraded the checkout action version in this job. |
| `.github/workflows/docker-images.yml` | 307 | `if: always() && needs.detect-changes.outputs.force_build == 'false'` on `retag` | Warning | `always()` causes `retag` to run even if `build` failed mid-run, potentially leaving a partial release where some images are re-tagged but others failed to build. Should use explicit success guard: `needs.build.result == 'success' \|\| needs.build.result == 'skipped'` instead of `always()`. |
| `.github/workflows/docker-images.yml` | 399-407 | Unquoted shell variables `TAG=...` and `IMAGE=...` in `manifest` job | Info | Variables are unquoted in assignment (e.g., `TAG=${{ steps.tag.outputs.tag }}`). Tag values from GitHub are safe in practice, but the pattern is fragile. |
| `.github/workflows/docker-images.yml` | 497-510 | `generate_entry` function in `publish-manifest` does not guard against empty/null digest | Warning | If `imagetools inspect` fails, `digest` will be empty and `jq -n` emits `"digest": null` silently. The step reports success but `versions.json` contains null digests. |
| `.github/workflows/docker-images.yml` | 65, 167, 201, 259, 480 | `actions/checkout@v6` — version exists (confirmed: v6.0.2 is real) | Info | Initially flagged by code reviewer as non-existent, but `gh api` confirms v6.0.2 was released. Not a bug — the version is valid. |

**Severity classification:** The `attach-script` dead job (WR-01) and `retag` always() guard (CR-01) are warnings. Neither prevents the phase goal from being achieved — the core selective-build pipeline, retag path, and manifest publication all function correctly for the happy path. The `attach-script` issue is out of Phase 1 scope.

### Human Verification Required

None required — all truths verifiable from the static workflow file alone.

---

## Gaps Summary

**One gap blocks a clean pass:**

The PLAN must-have truth "All GitHub Actions use current major versions (checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, **metadata-action v6**)" cannot be satisfied because `docker/metadata-action` was never used in this workflow. The action was erroneously included in the PLAN's enumerated list.

**Root cause:** PLAN authoring error — the CI-05 requirement was written with a reference to `metadata-action v6` even though that action has never been a dependency of this workflow. All five actions that ARE used are at their correct current major versions.

**Resolution options:**
1. Add an override (recommended) — the intent of CI-05 is demonstrably met
2. Add `docker/metadata-action@v6` to the workflow even though it's not needed (not recommended — adds dead code)

**Quality notes (not blocking):** Three warnings from the code review are real correctness issues worth addressing before the next release cycle:
- `attach-script` will never fire (dead job, pre-existing)
- `retag` `always()` guard means it runs on build failure (safety issue for releases)
- `generate_entry` silently produces null digests on inspect failure

---

_Verified: 2026-04-11T21:30:00Z_
_Verifier: Claude (gsd-verifier)_
