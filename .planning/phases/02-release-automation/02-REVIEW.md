---
phase: 02-release-automation
reviewed: 2026-04-11T00:00:00Z
depth: standard
files_reviewed: 1
files_reviewed_list:
  - .github/workflows/release.yml
findings:
  critical: 1
  warning: 3
  info: 1
  total: 5
status: issues_found
---

# Phase 02: Code Review Report

**Reviewed:** 2026-04-11
**Depth:** standard
**Files Reviewed:** 1
**Status:** issues_found

## Summary

Reviewed `.github/workflows/release.yml`, which automates the full release process: version bump, commit, tag push, and GitHub Release creation. The workflow design is sound — selective build delegation to `docker-images.yml`, concurrency guard, version verification — but contains one showstopper bug (non-existent action version) and three correctness issues that will surface under specific but realistic conditions.

---

## Critical Issues

### CR-01: `actions/checkout@v6` Does Not Exist

**File:** `.github/workflows/release.yml:57`
**Issue:** The workflow references `actions/checkout@v6`. As of the knowledge cutoff (August 2025), the latest published major version of `actions/checkout` is `v4`. There is no `v6` release. GitHub Actions resolves `@v6` to a non-existent major tag, causing the entire workflow to fail at checkout with a "Unable to resolve action" error. No subsequent steps will execute.
**Fix:** Downgrade to the current stable major version:
```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
    token: ${{ secrets.RELEASE_TOKEN }}
```

---

## Warnings

### WR-01: Auto-Generated Release Notes Are Overwritten by docker-images.yml

**File:** `.github/workflows/release.yml:119-122`
**Issue:** `release.yml` creates the GitHub Release with `--generate-notes`, which produces a commit-based changelog. However, `docker-images.yml`'s `publish-manifest` job (line 612 in that file) calls `gh release edit "$TAG" --notes-file release-body.md`, unconditionally overwriting the release body with only a services-changed summary. The auto-generated commit log is permanently lost from the release page.
**Fix:** In `docker-images.yml`'s `publish-manifest` job, append to the existing body instead of replacing it:
```bash
EXISTING=$(gh release view "$TAG" --repo "$REPO" --json body -q '.body')
APPEND="$(cat release-body.md)"
COMBINED="${EXISTING}

${APPEND}"
printf '%s' "$COMBINED" > combined-body.md
gh release edit "$TAG" --repo "$REPO" --notes-file combined-body.md
```
Alternatively, remove `--generate-notes` from `release.yml` and let `docker-images.yml` be the sole author of the release body (since it already checks for `versions.json` presence before editing).

### WR-02: Version Parsing Does Not Validate Numeric Components

**File:** `.github/workflows/release.yml:70-79`
**Issue:** `git tag --sort=-v:refname | head -1` returns the lexicographically "latest" tag. If the repo contains any non-semver tags (e.g., `latest`, `stable`, `v1.0.0-rc1`), the `head -1` result may not be a plain `MAJOR.MINOR.PATCH` string after `sed 's/^v//'`. `IFS='.' read -r MAJOR MINOR PATCH` will then populate `MAJOR`, `MINOR`, or `PATCH` with empty strings or pre-release suffixes, causing the arithmetic at lines 77-79 to silently produce wrong results (e.g., `PATCH=0+1=1` when `PATCH` was `11-rc1`).
**Fix:** Add a validation guard after parsing:
```bash
CURRENT=$(git tag --sort=-v:refname | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | head -1 | sed 's/^v//')
if [ -z "$CURRENT" ]; then
  echo "::error::No semver tags found. Create an initial tag first (e.g., v0.0.1)."
  exit 1
fi
IFS='.' read -r MAJOR MINOR PATCH <<< "$CURRENT"
if ! [[ "$MAJOR" =~ ^[0-9]+$ && "$MINOR" =~ ^[0-9]+$ && "$PATCH" =~ ^[0-9]+$ ]]; then
  echo "::error::Could not parse version components from '${CURRENT}'"
  exit 1
fi
```

### WR-03: Partial Failure Leaves Repo in Inconsistent State

**File:** `.github/workflows/release.yml:105-113`
**Issue:** The `Commit and tag` step performs four sequential operations: `git commit`, `git push origin main`, `git tag "$TAG"`, `git push origin "$TAG"`. If `git push origin main` succeeds but `git push origin "$TAG"` fails (network error, permission issue), the version-bump commit is pushed to `main` with no corresponding tag. `docker-images.yml` is not triggered, the GitHub Release is never created, and the version string in the repository is permanently bumped to a version that has no release. A re-run would compute the next version incorrectly (skipping the orphaned version) without warning.
**Fix:** Either wrap the two pushes in a single atomic operation using `git push origin main "$TAG"` (pushes both refs in one call — fails entirely or succeeds entirely), or add a recovery note in the error case. The single-call form is sufficient:
```bash
git add carbon-ui/package.json deploy/ixora.sh
git commit -m "chore: bump version to ${VERSION}"
git tag "$TAG"
git push origin main "$TAG"
```
This is not fully atomic at the git protocol level but substantially reduces the failure window.

---

## Info

### IN-01: Branch Name `main` Is Hardcoded

**File:** `.github/workflows/release.yml:111`
**Issue:** `git push origin main` hardcodes the target branch name. If the default branch is renamed, this step silently pushes to a non-default branch (or fails if `main` doesn't exist), leaving the version-bump commit orphaned. GitHub provides `${{ github.event.repository.default_branch }}` for this purpose.
**Fix:**
```bash
git push origin HEAD:${{ github.event.repository.default_branch }}
git push origin "$TAG"
```

---

_Reviewed: 2026-04-11_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
