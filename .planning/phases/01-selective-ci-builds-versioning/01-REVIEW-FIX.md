---
phase: 01-selective-ci-builds-versioning
fixed_at: 2026-04-11T21:10:00Z
review_path: .planning/phases/01-selective-ci-builds-versioning/01-REVIEW.md
iteration: 1
findings_in_scope: 10
fixed: 10
skipped: 0
status: all_fixed
---

# Phase 1: Code Review Fix Report

**Fixed at:** 2026-04-11T21:10:00Z
**Source review:** .planning/phases/01-selective-ci-builds-versioning/01-REVIEW.md
**Iteration:** 1

**Summary:**
- Findings in scope: 10
- Fixed: 10
- Skipped: 0

## Fixed Issues

### CR-01: `attach-script` job can never trigger -- dead code

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 0a616ce
**Applied fix:** Removed the dead `attach-script` job (which depended on a `release` event that was never configured). Moved `ixora.sh` attachment into the `publish-manifest` job. Changed `:latest` tag conditions in both `manifest` and `manifest-single-arch` from checking `github.event_name == 'release'` to checking `github.ref == refs/tags/v*`. Updated the header comment to reflect the new job graph.

### CR-02: `publish-manifest` runs after upstream failures, producing broken `versions.json`

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 2e082d0
**Applied fix:** Added `!contains(needs.*.result, 'failure')` and `!contains(needs.*.result, 'cancelled')` checks to the `publish-manifest` job condition. Retained `always()` so the job still runs when upstream jobs are skipped (e.g., `build-db` when DB is unchanged).

### CR-03: Unquoted GitHub Actions expressions in shell break `jq --argjson` when values are empty

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 43c188e
**Applied fix:** Quoted all `${{ needs.detect-changes.outputs.*_changed }}` expressions and added `|| 'false'` defaults in both the "Generate versions.json" step and the "Generate release body" step. Added `${2:-false}` default to the `generate_entry` function parameter.

### WR-01: Third-party actions not SHA-pinned (supply chain risk)

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 6abbb00
**Applied fix:** SHA-pinned `softprops/action-gh-release` to commit `c95fe1c2f01ca5c54a4da1ef4ed11cad58c52ea5` (v2.2.2). This was the highest-risk action (third-party, non-GitHub-owned, receives write permissions). Note: WR-06 subsequently replaced this action entirely with `gh` CLI commands, but the pin was applied first for correctness.

### WR-02: `retag` job runs even when `build` fails, creating a partially-tagged release

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 1806c5c
**Applied fix:** Added explicit build result check to `retag` job condition: `(needs.build.result == 'success' || needs.build.result == 'skipped')`. Retained `always()` so `retag` runs when `build` is skipped (nothing to build), but prevents running after build failure.

### WR-03: `workflow_dispatch` produces inconsistent image tags between `build` and `retag`

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 0ae8941
**Applied fix:** Added early exit in "Get previous tag" step that sets `force_build=true` when `GITHUB_REF_NAME` does not match a version tag pattern (`^v[0-9]`). This forces all services to rebuild on `workflow_dispatch` from branches, avoiding the inconsistent tag scenario where built images get `dev-<sha>` tags but re-tagged images get the branch name.

### WR-04: `generate_entry` has no error handling -- silent corruption of `versions.json`

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** d720fd0
**Applied fix:** Added error handling to `generate_entry`: the `docker buildx imagetools inspect` call now has `|| { echo ERROR; exit 1; }` trap, and an explicit check for empty or `"null"` digest values that exits with an error message before producing corrupt JSON.

### WR-05: `manifest` job fails entirely if any single platform build fails

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 30046df
**Applied fix:** Replaced the hardcoded three-platform image list with a dynamic loop that checks each platform image existence via `docker buildx imagetools inspect` before including it in the manifest. Prints a warning for missing platforms, and fails with an error only if zero platform images are found.

### WR-06: `softprops/action-gh-release` overwrites manually-written release notes

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 41262fd
**Applied fix:** Replaced `softprops/action-gh-release` with `gh` CLI commands. The new step creates the release if it does not exist, uploads `versions.json` and `ixora.sh` with `--clobber`, and only updates the release body if it does not already contain `versions.json` reference (preserving manually-written notes). This also consolidated the separate `ixora.sh` upload step from CR-01.

### WR-07: `:latest` tag is never applied -- condition checks for `release` event that never fires

**Files modified:** `.github/workflows/docker-images.yml`
**Commit:** 0a616ce
**Applied fix:** Fixed as part of CR-01. Both `:latest` tag conditions in `manifest` and `manifest-single-arch` were changed from `github.event_name == 'release'` to `github.ref == refs/tags/v*`, which correctly triggers on version tag pushes.

---

_Fixed: 2026-04-11T21:10:00Z_
_Fixer: Claude (gsd-code-fixer)_
_Iteration: 1_
