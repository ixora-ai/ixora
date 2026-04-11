---
phase: 01-selective-ci-builds-versioning
reviewed: 2026-04-11T20:52:00Z
depth: deep
files_reviewed: 1
files_reviewed_list:
  - .github/workflows/docker-images.yml
findings:
  critical: 3
  warning: 7
  info: 3
  total: 13
status: issues_found
---

# Phase 1: Code Review Report

**Reviewed:** 2026-04-11T20:52:00Z
**Depth:** deep
**Files Reviewed:** 1
**Status:** issues_found

## Summary

Deep review of `.github/workflows/docker-images.yml` -- a selective multi-architecture Docker build pipeline that detects changed services since the previous git tag, builds only changed images, re-tags unchanged images, creates multiplatform manifests, and publishes a `versions.json` release asset.

The overall structure is well-designed: clear job dependency graph, smart selective-build approach, parallel multi-arch builds, and a zero-rebuild re-tag strategy. However, the review found **3 critical issues** (a dead job that can never trigger, `publish-manifest` running after upstream failures and producing broken output, and unquoted shell variables that break `jq`), **7 warnings** (third-party action pinning gaps, retag proceeding after build failures, workflow_dispatch producing inconsistent tags, missing error handling in shell functions, and manifest creation failing if any single platform build fails), and **3 informational items** (duplicated tag logic, missing lock file in change detection, outdated header comment).

Cross-file analysis confirmed all referenced Dockerfiles exist (`Dockerfile`, `carbon-ui/Dockerfile`, `Dockerfile.mcp-tools`, `Dockerfile.pgvector`) and `deploy/ixora.sh` is present. The `dorny/paths-filter` SHA pin was verified as matching `v4.0.1`.

## Critical Issues

### CR-01: `attach-script` job can never trigger -- dead code

**File:** `.github/workflows/docker-images.yml:162`
**Issue:** The `attach-script` job has `if: github.event_name == 'release'`, but the workflow's `on:` triggers (lines 30-34) only include `push.tags` and `workflow_dispatch`. A `release` event is a separate GitHub event type that must be explicitly listed under `on:`. Since `on.release` is not configured, `github.event_name` will never equal `'release'` in this workflow. This job is dead code.

This means `deploy/ixora.sh` is never attached to releases, contradicting the header comment on line 15: "Attach ixora.sh to release (on release only)."

Additionally, lines 404-406 and 457-459 check `github.event_name == 'release'` to decide whether to add a `:latest` tag. Since the event is never `release`, no image will ever receive a `:latest` tag from this workflow.

**Fix:** The simplest fix is to fold the script attachment into the `publish-manifest` job (which already creates/updates the release) and change the `:latest` tag conditions to use `startsWith(github.ref, 'refs/tags/v')` instead:

```yaml
# In publish-manifest, after "Upload versions.json to release" step:
      - name: Attach ixora.sh to release
        run: |
          TAG="${{ github.ref_name }}"
          if gh release view "$TAG" --repo "${{ github.repository }}" > /dev/null 2>&1; then
            gh release upload "$TAG" deploy/ixora.sh --clobber --repo "${{ github.repository }}"
          fi
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}

# In manifest job, line 404, change:
#   if [ "${{ github.event_name }}" = "release" ]; then
# to:
      if [[ "${{ github.ref }}" == refs/tags/v* ]]; then

# Same change in manifest-single-arch job, line 457
```

Remove the entire `attach-script` job (lines 160-171).

### CR-02: `publish-manifest` runs after upstream failures, producing broken `versions.json`

**File:** `.github/workflows/docker-images.yml:473-474`
**Issue:** The `publish-manifest` job uses:
```yaml
if: always() && startsWith(github.ref, 'refs/tags/v')
```

The `always()` means this job runs even when upstream jobs (`build`, `build-db`, `retag`, `manifest`, `manifest-single-arch`) have **failed** or been **cancelled**. Consider this scenario:

1. Tag `v0.0.12` is pushed, API and UI changed, MCP and DB unchanged
2. `build` starts -- API amd64 succeeds, API arm64 fails (network issue)
3. `manifest` is skipped because it requires `build` success (no `always()`)
4. `retag` runs (has `always()`) -- re-tags MCP and DB from previous version to `v0.0.12`
5. `publish-manifest` runs (has `always()`) -- calls `generate_entry ixora-api`
6. `docker buildx imagetools inspect "ghcr.io/.../ixora-api:v0.0.12"` fails because the manifest was never created for that tag
7. The `jq` pipeline gets empty input, `digest` is empty, and `--argjson changed` receives an unquoted `true` which is valid JSON, but the `--arg digest ""` produces `"digest": ""` in `versions.json`
8. The broken `versions.json` is uploaded as a release asset, overwriting any correct previous version

**Fix:** Replace `always()` with explicit failure checks:

```yaml
  publish-manifest:
    needs: [detect-changes, build, build-db, retag, manifest, manifest-single-arch]
    if: |
      always() && startsWith(github.ref, 'refs/tags/v') &&
      !contains(needs.*.result, 'failure') &&
      !contains(needs.*.result, 'cancelled')
```

Note: `always()` is still needed because some upstream jobs may be skipped (e.g., `build-db` when DB is unchanged), and skipped jobs would otherwise prevent `publish-manifest` from running. The `!contains` checks allow skipped but not failed/cancelled.

### CR-03: Unquoted GitHub Actions expressions in shell break `jq --argjson` when values are empty

**File:** `.github/workflows/docker-images.yml:512-515`
**Issue:** The `_CHANGED` variables are assigned from GitHub Actions outputs without quotes:

```bash
API_CHANGED=${{ needs.detect-changes.outputs.api_changed }}
UI_CHANGED=${{ needs.detect-changes.outputs.ui_changed }}
MCP_CHANGED=${{ needs.detect-changes.outputs.mcp_changed }}
DB_CHANGED=${{ needs.detect-changes.outputs.db_changed }}
```

These values are passed to `generate_entry` as `$2`, then used as `--argjson changed "$changed"`. The `--argjson` flag requires valid JSON. When values are `true` or `false`, this works. But if any output is empty (e.g., because `detect-changes` was cancelled, or the `matrix` step did not set the output), the shell expands `${{ ... }}` to an empty string, producing `API_CHANGED=` (empty assignment). Then `generate_entry ixora-api ` is called with `$2` as empty, and `jq --argjson changed ""` fails with:

```
jq: Invalid JSON text passed to --argjson
```

This is not hypothetical -- if `publish-manifest` runs via `always()` after `detect-changes` is cancelled, all outputs are empty strings.

The same unquoted pattern appears on lines 544-547 in the "Generate release body" step.

**Fix:** Quote all expressions and add defaults:

```bash
API_CHANGED="${{ needs.detect-changes.outputs.api_changed || 'false' }}"
UI_CHANGED="${{ needs.detect-changes.outputs.ui_changed || 'false' }}"
MCP_CHANGED="${{ needs.detect-changes.outputs.mcp_changed || 'false' }}"
DB_CHANGED="${{ needs.detect-changes.outputs.db_changed || 'false' }}"
```

And in `generate_entry`, add a default for `$2`:

```bash
generate_entry() {
  local name=$1
  local changed=${2:-false}
  # ...
}
```

## Warnings

### WR-01: Third-party actions not SHA-pinned (supply chain risk)

**File:** `.github/workflows/docker-images.yml:65,167,201,215,220,223,230,259,272,277,280,287,314,317,389,392,441,444,480,483,486,579`
**Issue:** Only `dorny/paths-filter` is pinned to a commit SHA (line 85, verified as `v4.0.1`). All other actions use floating version tags:

- `actions/checkout@v6` (5 uses)
- `docker/setup-qemu-action@v4` (2 uses)
- `docker/setup-buildx-action@v4` (6 uses)
- `docker/login-action@v4` (6 uses)
- `docker/build-push-action@v7` (2 uses)
- `softprops/action-gh-release@v2` (1 use)

If any repo is compromised and the major version tag is force-pushed, this workflow executes the malicious code with `packages: write` and `contents: write` permissions. The `softprops/action-gh-release` is third-party (not GitHub-owned) and receives the `GITHUB_TOKEN` with write permissions, making it the highest-risk action to leave unpinned.

**Fix:** Pin all actions to commit SHAs. At minimum, pin the third-party non-GitHub actions:

```yaml
- uses: softprops/action-gh-release@c95fe1c2f01ca5c54a4da1ef4ed11cad58c52ea5  # v2.2.2
```

For GitHub-owned actions, the risk is lower but pinning is still best practice for a private distribution pipeline:

```yaml
- uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683  # v4.2.2
- uses: docker/setup-buildx-action@b5ca514318bd6ebac0fb2aedd5d36ec1b5c232a2  # v3.10.0
```

### WR-02: `retag` job runs even when `build` fails, creating a partially-tagged release

**File:** `.github/workflows/docker-images.yml:306-307`
**Issue:** The `retag` job has `needs: [detect-changes, build]` with `if: always() && ...`. The `always()` means `retag` executes even if `build` **failed**. Scenario:

1. API and UI both changed, MCP and DB unchanged
2. `build` starts -- API builds succeed, UI ppc64le build fails
3. `retag` runs (due to `always()`) -- re-tags MCP and DB to the new version tag
4. `manifest` is skipped because `build` failed (no `always()`)

Result: The new version tag `v0.0.12` exists for MCP and DB (re-tagged), but API and UI only have per-platform tags without a unified manifest. The `publish-manifest` job then runs (also `always()`) and tries to inspect `ixora-api:v0.0.12` which does not exist. Partial release state.

**Fix:** Add a build success check:

```yaml
  retag:
    needs: [detect-changes, build]
    if: |
      always() &&
      needs.detect-changes.outputs.force_build == 'false' &&
      (needs.build.result == 'success' || needs.build.result == 'skipped')
```

The `always()` is still needed so `retag` can run when `build` is `skipped` (nothing to build), but the explicit result check prevents running after `build` failure.

### WR-03: `workflow_dispatch` produces inconsistent image tags between `build` and `retag`

**File:** `.github/workflows/docker-images.yml:34,72-73,206-211,326-331`
**Issue:** When triggered via `workflow_dispatch` on a branch (e.g., `main`):

1. `GITHUB_REF_NAME` = `main`
2. `Get previous tag` finds `v0.0.11` as PREV_TAG, sets `force_build=false`
3. `dorny/paths-filter` compares `main` vs `v0.0.11` -- reasonable
4. `build` extracts tag as `dev-<sha>` (line 209, the else branch)
5. Built images get tagged `ixora-api:amd64-dev-abc1234`
6. `retag` uses `NEW_TAG="${{ github.ref_name }}"` = `main` (line 328)
7. Re-tagged images get tagged `ixora-mcp-server:main`

The inconsistency: built images use `dev-<sha>` tags, re-tagged images use `main` tag. The `manifest` job then tries to assemble `IMAGE:amd64-dev-<sha>` + `IMAGE:arm64-dev-<sha>` + `IMAGE:ppc64le-dev-<sha>` into `IMAGE:dev-<sha>` -- that works. But `retag` created `IMAGE:main` pointing to `v0.0.11` content. No unified tagging scheme.

**Fix:** Force-build on non-tag refs to avoid the retag path entirely:

```bash
# In "Get previous tag" step:
CURRENT_TAG="${GITHUB_REF_NAME}"
# Force build when not on a version tag (workflow_dispatch on branches)
if [[ ! "$CURRENT_TAG" =~ ^v[0-9] ]]; then
  echo "force_build=true" >> $GITHUB_OUTPUT
  echo "prev_tag=" >> $GITHUB_OUTPUT
  exit 0
fi
```

### WR-04: `generate_entry` has no error handling -- silent corruption of `versions.json`

**File:** `.github/workflows/docker-images.yml:497-510`
**Issue:** The `generate_entry` shell function calls `docker buildx imagetools inspect` piped to `jq`, but has no error handling. If the image tag does not exist (build failed, retag skipped), the function silently produces empty or null digest values. GitHub Actions runs bash with `set -e` by default (`shell: /usr/bin/bash -e {0}`), so `imagetools inspect` failure will terminate the step. But the error message will be cryptic (Docker CLI error, not identifying which image failed).

More subtly, if `imagetools inspect` succeeds but the `--format '{{json .Manifest}}'` output does not contain a `.digest` field (e.g., it returns a manifest list without a top-level digest), `jq -r '.digest'` returns `null`, and `--arg digest "null"` embeds the literal string `"null"` as the digest in `versions.json`.

**Fix:**

```bash
generate_entry() {
  local name=$1
  local changed=${2:-false}
  local image="ghcr.io/${NAMESPACE}/${name}"
  local digest
  digest=$(docker buildx imagetools inspect "${image}:${TAG}" \
    --format '{{json .Manifest}}' | jq -r '.digest') || {
    echo "ERROR: Failed to inspect ${image}:${TAG}" >&2
    exit 1
  }
  if [ -z "$digest" ] || [ "$digest" = "null" ]; then
    echo "ERROR: No digest found for ${image}:${TAG}" >&2
    exit 1
  fi
  jq -n \
    --arg image "$image" \
    --arg tag "$TAG" \
    --arg digest "$digest" \
    --argjson changed "$changed" \
    '{image: $image, tag: $tag, digest: $digest, changed: $changed}'
}
```

### WR-05: `manifest` job fails entirely if any single platform build fails

**File:** `.github/workflows/docker-images.yml:398-407`
**Issue:** The manifest creation hardcodes all three platform suffixes:

```bash
IMAGES="${IMAGE}:amd64-${TAG} ${IMAGE}:arm64-${TAG} ${IMAGE}:ppc64le-${TAG}"
```

The `build` job uses `fail-fast: false` (line 184), so individual platform builds can fail while others succeed. If ppc64le fails (common for QEMU-emulated builds -- timeouts, memory), the `manifest` job still tries to include the ppc64le image in the manifest. `imagetools create` will fail because the source image does not exist, blocking the manifest for that image entirely -- even though amd64 and arm64 succeeded.

Since `manifest` depends on `build` without `always()`, it will be skipped if any `build` matrix entry fails. But if all `build` entries succeed except one that is cancelled (e.g., workflow cancellation), `manifest` may still run and fail.

**Fix:** If all-platform-or-nothing is the intended policy, this is correct but should be documented. If partial manifests are acceptable, dynamically build the image list:

```bash
IMAGES=""
for suffix in amd64 arm64 ppc64le; do
  if docker buildx imagetools inspect "${IMAGE}:${suffix}-${TAG}" > /dev/null 2>&1; then
    IMAGES="${IMAGES} ${IMAGE}:${suffix}-${TAG}"
  else
    echo "WARNING: ${IMAGE}:${suffix}-${TAG} not found, excluding from manifest"
  fi
done
if [ -z "$IMAGES" ]; then
  echo "ERROR: No platform images found for manifest" >&2
  exit 1
fi
docker buildx imagetools create ${TAGS} ${IMAGES}
```

### WR-06: `softprops/action-gh-release` overwrites manually-written release notes

**File:** `.github/workflows/docker-images.yml:578-584`
**Issue:** The `softprops/action-gh-release@v2` action with `body_path: release-body.md` will **replace** the entire release body if a release already exists for the tag. If releases are created manually via GitHub UI with custom release notes before the workflow runs (or if the workflow is re-run), the auto-generated body overwrites the manual notes.

**Fix:** Use `gh release upload` for the asset and `gh release edit` to append (not replace) the body:

```yaml
      - name: Upload versions.json to release
        run: |
          TAG="${{ github.ref_name }}"
          gh release upload "$TAG" versions.json --clobber || true
          # Append manifest info only if not already present
          EXISTING=$(gh release view "$TAG" --json body -q '.body')
          if ! echo "$EXISTING" | grep -q "versions.json"; then
            gh release edit "$TAG" --notes-file release-body.md
          fi
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

### WR-07: `:latest` tag is never applied -- condition checks for `release` event that never fires

**File:** `.github/workflows/docker-images.yml:404-406,457-459`
**Issue:** Both `manifest` and `manifest-single-arch` jobs contain:

```bash
if [ "${{ github.event_name }}" = "release" ]; then
  TAGS="${TAGS} --tag ${IMAGE}:latest"
fi
```

As established in CR-01, `github.event_name` is never `release` in this workflow. The `:latest` tag is never applied to any image, which may be surprising for consumers who expect `ghcr.io/.../ixora-api:latest` to track the latest release.

**Fix:** Change the condition to check for a version tag push:

```bash
if [[ "${{ github.ref }}" == refs/tags/v* ]]; then
  TAGS="${TAGS} --tag ${IMAGE}:latest"
fi
```

## Info

### IN-01: Duplicated "Extract version tag" logic in 4 jobs

**File:** `.github/workflows/docker-images.yml:203-211,262-269,378-386,430-438`
**Issue:** Identical tag extraction logic appears in `build`, `build-db`, `manifest`, and `manifest-single-arch`. If the convention changes, all four must be updated. Divergence between these copies could cause the manifest to reference non-existent tags.

**Fix:** Compute the tag once in `detect-changes` and expose as a job output:

```yaml
# In detect-changes job:
      - name: Compute version tag
        id: version
        run: |
          if [[ "${{ github.ref }}" == refs/tags/* ]]; then
            echo "tag=${{ github.ref_name }}" >> $GITHUB_OUTPUT
          else
            echo "tag=dev-$(echo ${{ github.sha }} | cut -c1-7)" >> $GITHUB_OUTPUT
          fi

# Add to detect-changes outputs:
    outputs:
      tag: ${{ steps.version.outputs.tag }}
```

Then use `needs.detect-changes.outputs.tag` in all downstream jobs.

### IN-02: `uv.lock` and `agent_models.yaml` not tracked in API change detection

**File:** `.github/workflows/docker-images.yml:88-102`
**Issue:** The `api` change filter includes `pyproject.toml` and `requirements*.txt`, but does not include `uv.lock` (dependency lockfile) or `agent_models.yaml` (model configuration). If `uv.lock` is committed and changes without `pyproject.toml` changing (e.g., `uv lock --upgrade`), the API image would not be rebuilt, shipping stale dependencies. Similarly, `agent_models.yaml` changes affect runtime behavior but would not trigger a rebuild.

**Fix:**

```yaml
api:
  - 'app/**'
  - 'agents/**'
  - 'auth/**'
  - 'db/**'
  - 'knowledge/**'
  - 'learnings/**'
  - 'teams/**'
  - 'workflows/**'
  - 'scripts/**'
  - 'tools/**'
  - 'Dockerfile'
  - 'requirements*.txt'
  - 'pyproject.toml'
  - 'uv.lock'
  - 'agent_models.yaml'
```

### IN-03: Header comment documents a job graph that does not match the implementation

**File:** `.github/workflows/docker-images.yml:18-24`
**Issue:** The header comment says `attach-script` runs "on release event" and `retag` runs "if not force_build, after build completes." The actual behavior is that `attach-script` never runs (CR-01), and `retag` runs even when `build` fails (WR-02). The comment should be updated after the issues are fixed to accurately reflect the dependency graph.

**Fix:** Update the comment block after applying fixes.

---

_Reviewed: 2026-04-11T20:52:00Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
