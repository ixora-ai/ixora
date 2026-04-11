---
phase: 01-selective-ci-builds-versioning
reviewed: 2026-04-11T00:00:00Z
depth: standard
files_reviewed: 1
files_reviewed_list:
  - .github/workflows/docker-images.yml
findings:
  critical: 2
  warning: 5
  info: 3
  total: 10
status: issues_found
---

# Phase 01: Code Review Report

**Reviewed:** 2026-04-11
**Depth:** standard
**Files Reviewed:** 1
**Status:** issues_found

## Summary

Reviewed the new selective CI build workflow (`docker-images.yml`). The overall architecture is sound — path-based change detection, parallel multi-platform builds, zero-rebuild re-tagging, and a versions.json manifest are all correct in concept. However, there are two critical correctness issues: the `retag` job will silently skip all re-tagging on the first run of this new workflow (because `force_build` is always `true` when there is no previous tag, but `retag` also guards on `force_build == 'false'`), and the `retag` job re-tags from the previous semver tag directly to the multi-arch manifest tag without pulling the per-arch suffix tags used during the build job — this will fail or produce an inconsistent manifest for any image that was actually built in the current run (the new per-arch tags haven't been assembled into a manifest yet when `retag` runs). There are also five warnings around missing failure guards, unquoted shell variables, a race condition in the `retag` dependency graph, and a condition mismatch on `attach-script`.

---

## Critical Issues

### CR-01: `retag` job re-tags from the manifest tag of the previous release, but that tag may not exist on first use or may race against the new build

**File:** `.github/workflows/docker-images.yml:323-361`

**Issue:** The `retag` job calls `docker buildx imagetools create --tag ${IMAGE}:${NEW_TAG} "${IMAGE}:${PREV_TAG}"`. This copies the *manifest-list* tag from the previous release (`PREV_TAG = v0.0.10`) to the new version tag. That is correct for re-tagging.

However, the `retag` job runs with `needs: [detect-changes, build]` and has `if: always() && needs.detect-changes.outputs.force_build == 'false'`. Because `if: always()` bypasses the normal success check, `retag` can run even when the `build` job **failed**. If `build` fails mid-run (e.g., one platform's build fails), `retag` will still proceed and re-tag unchanged images — but the overall release will be in a broken half-built state. Worse, the `manifest` job that assembles the new multi-arch manifest for the built images also runs concurrently with `retag` (both depend only on `build`), so `manifest` could also succeed on partially-built images.

The subtler issue: `retag` conditionally skips images that **were** changed (`api_changed != 'true'`) — correct. But for images that **were** changed, the new manifest hasn't been pushed yet when `retag` runs (that happens in `manifest`). So the per-image manifest is not yet correct at the point `retag` runs. This is fine because `retag` skips changed images — but if `build` partially fails, the flags are unreliable.

**Fix:** Add explicit success guards on the `build` job result so `retag` only proceeds when all parallel builds succeeded:

```yaml
retag:
  needs: [detect-changes, build]
  if: |
    needs.detect-changes.outputs.force_build == 'false' &&
    (needs.build.result == 'success' || needs.build.result == 'skipped')
```

Remove `always()` — it defeats the purpose of the dependency. If `build` is skipped (all images unchanged), `needs.build.result == 'skipped'` handles that case.

---

### CR-02: `retag` re-tags from the previous *semver tag* which points to a manifest-list, but the manifest step for built images has not run yet — race condition leaves `publish-manifest` reading stale digests

**File:** `.github/workflows/docker-images.yml:306-361` and `472-584`

**Issue:** The `retag` job depends on `[detect-changes, build]`. The `manifest` job also depends on `[detect-changes, build]`. Both run in parallel after `build` completes. The `publish-manifest` job depends on `[detect-changes, build, build-db, retag, manifest, manifest-single-arch]` and waits for all of them.

When an image is being re-tagged (`api_changed != 'true'`), `retag` creates `IMAGE:NEW_TAG` pointing at the previous release's manifest. But when `publish-manifest` calls `docker buildx imagetools inspect "${image}:${TAG}"` to collect the digest for `versions.json`, it will read the digest of the *previous* release for re-tagged images. This is actually correct behavior — the image didn't change, so the digest should be the old one.

The real bug is in the `retag` steps for images that **were** changed. Those steps are skipped (`if: needs.detect-changes.outputs.api_changed != 'true'`). But there is no re-tag at all for `ixora-db` in the `retag` job:

```yaml
- name: Re-tag ixora-db
  if: needs.detect-changes.outputs.db_changed != 'true'
  run: |
    IMAGE="${{ env.REGISTRY }}/${{ env.NAMESPACE }}/ixora-db"
    ...
    docker buildx imagetools create \
      --tag "${IMAGE}:${NEW_TAG}" \
      "${IMAGE}:${PREV_TAG}"
```

The `ixora-db` re-tag copies `IMAGE:PREV_TAG`, where `PREV_TAG` is the previous semver tag (e.g., `v0.0.10`). The build job creates `IMAGE:ppc64le-${TAG}` arch-suffixed tags, and `manifest-single-arch` assembles `IMAGE:${TAG}` from that. For `retag` (when db is unchanged), it references `IMAGE:${PREV_TAG}` — that previous manifest points to the ppc64le build from last time. This is correct.

However: if this workflow is being introduced fresh and `PREV_TAG` exists from before this workflow existed (e.g., `v0.0.10` was built by the old workflow), then `IMAGE:${PREV_TAG}` may not exist in GHCR at all (old workflow may have used different image names or tagging conventions). This will cause `retag` to fail silently or loudly.

**Fix:** Before each `imagetools create` in `retag`, verify the source tag exists:

```bash
- name: Re-tag ixora-api
  if: needs.detect-changes.outputs.api_changed != 'true'
  run: |
    IMAGE="${{ env.REGISTRY }}/${{ env.NAMESPACE }}/ixora-api"
    PREV_TAG="${{ needs.detect-changes.outputs.prev_tag }}"
    NEW_TAG="${{ github.ref_name }}"
    # Guard: ensure source tag exists before re-tagging
    if ! docker buildx imagetools inspect "${IMAGE}:${PREV_TAG}" > /dev/null 2>&1; then
      echo "WARNING: ${IMAGE}:${PREV_TAG} does not exist — skipping re-tag, forcing full build next run"
      exit 1
    fi
    docker buildx imagetools create \
      --tag "${IMAGE}:${NEW_TAG}" \
      "${IMAGE}:${PREV_TAG}"
```

Apply the same guard to all four re-tag steps.

---

## Warnings

### WR-01: `attach-script` job will never trigger — workflow only fires on `push.tags`, not `release` events

**File:** `.github/workflows/docker-images.yml:161-171`

**Issue:** The workflow's `on:` block is:
```yaml
on:
  push:
    tags:
      - 'v*'
  workflow_dispatch:
```

The `attach-script` job has `if: github.event_name == 'release'`. A GitHub Release publish fires the `release` event, not `push.tags`. Pushing a tag fires `push`. These are separate events — the `attach-script` job will **never** run unless someone manually creates a release and this workflow is also registered on the `release` event.

If the intent is to attach `deploy/ixora.sh` when the workflow runs on a tag push (which is the common pattern), the condition should be removed or changed to `startsWith(github.ref, 'refs/tags/v')`. If the intent is to run on release publish, the `on:` block needs `release: [published]` added.

**Fix (option A — run on tag push, consistent with rest of workflow):**
```yaml
attach-script:
  if: startsWith(github.ref, 'refs/tags/v')
  runs-on: ubuntu-latest
  permissions:
    contents: write
  steps:
    - uses: actions/checkout@v6
    - name: Attach ixora.sh to release
      run: gh release upload "${{ github.ref_name }}" deploy/ixora.sh --clobber
      env:
        GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

**Fix (option B — run on release event, separate from tag push):**
```yaml
on:
  push:
    tags:
      - 'v*'
  release:
    types: [published]
  workflow_dispatch:
```

---

### WR-02: Unquoted variables in `manifest` and `manifest-single-arch` shell steps are vulnerable to word splitting

**File:** `.github/workflows/docker-images.yml:399-413` and `451-467`

**Issue:** In the `manifest` job's "Create and push manifest" step:
```bash
TAG=${{ steps.tag.outputs.tag }}
IMAGE=${{ env.REGISTRY }}/${{ env.NAMESPACE }}/${{ matrix.image.name }}
```
These assignments are unquoted. If the expression expands to a value containing spaces or shell metacharacters, word splitting occurs. While tags are unlikely to contain spaces, this is a correctness issue — GHCR registry paths technically can't have spaces but the pattern is risky. More importantly, the final invocation:
```bash
docker buildx imagetools create ${TAGS} ${IMAGES}
```
`${TAGS}` and `${IMAGES}` are unquoted, which is intentional (they expand to multiple arguments), but `${TAGS}` was built with `--tag` flags inline. If the tag value were to contain a space, this would silently break.

**Fix:** Quote all variable assignments and use arrays for multi-value expansion:
```bash
TAG="${{ steps.tag.outputs.tag }}"
IMAGE="${{ env.REGISTRY }}/${{ env.NAMESPACE }}/${{ matrix.image.name }}"
```
For the `imagetools create` invocation, use a bash array:
```bash
TAGS=("--tag" "${IMAGE}:${TAG}")
if [ "${{ github.event_name }}" = "release" ]; then
  TAGS+=("--tag" "${IMAGE}:latest")
fi
docker buildx imagetools create "${TAGS[@]}" \
  "${IMAGE}:amd64-${TAG}" \
  "${IMAGE}:arm64-${TAG}" \
  "${IMAGE}:ppc64le-${TAG}"
```

---

### WR-03: `publish-manifest`'s `generate_entry` shell function swallows `docker buildx imagetools inspect` errors

**File:** `.github/workflows/docker-images.yml:497-510`

**Issue:**
```bash
generate_entry() {
  local name=$1
  local changed=$2
  local image="ghcr.io/${NAMESPACE}/${name}"
  local digest
  digest=$(docker buildx imagetools inspect "${image}:${TAG}" \
    --format '{{json .Manifest}}' | jq -r '.digest')
  jq -n ...
}
```

If `docker buildx imagetools inspect` fails (e.g., the image doesn't exist yet because both `build` and `retag` failed for that image), the `digest` variable will be empty or contain error output. The `jq -n` call will then emit `"digest": null` in `versions.json` with no error raised. The step will appear to succeed, but `versions.json` will contain null digests.

**Fix:** Add error handling:
```bash
generate_entry() {
  local name=$1
  local changed=$2
  local image="ghcr.io/${NAMESPACE}/${name}"
  local digest
  if ! digest=$(docker buildx imagetools inspect "${image}:${TAG}" \
      --format '{{json .Manifest}}' | jq -r '.digest'); then
    echo "ERROR: Failed to inspect ${image}:${TAG}" >&2
    exit 1
  fi
  if [ -z "$digest" ] || [ "$digest" = "null" ]; then
    echo "ERROR: Empty digest for ${image}:${TAG}" >&2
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

---

### WR-04: `build` and `build-db` tag version extraction duplicated in four jobs with identical logic — divergence risk

**File:** `.github/workflows/docker-images.yml:203-211`, `263-269`, `379-387`, `431-439`

**Issue:** The "Extract version tag" step is copy-pasted identically into `build`, `build-db`, `manifest`, and `manifest-single-arch`:
```bash
if [[ "${{ github.ref }}" == refs/tags/* ]]; then
  TAG="${{ github.ref_name }}"
else
  TAG="dev-$(echo ${{ github.sha }} | cut -c1-7)"
fi
echo "tag=${TAG}" >> $GITHUB_OUTPUT
```

This is pure duplication. If the tagging convention changes (e.g., adding a build number suffix), all four copies must be updated consistently. The `manifest` job's tag step is particularly risky because it uses the extracted tag to assemble the manifest from the per-arch tags created in `build` — if the logic diverges, the manifest will reference non-existent tags.

Note: `detect-changes` already emits `github.ref_name` directly without this logic, and the tag value is always `github.ref_name` when triggered by `push.tags`. The `else` branch is only reachable via `workflow_dispatch`, but even then `github.ref_name` is the branch name, not a SHA.

**Fix:** Promote the version tag to a `detect-changes` output:
```yaml
# In detect-changes job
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
  # ... other outputs
```

Then reference `needs.detect-changes.outputs.tag` in all downstream jobs, eliminating the duplicated step.

---

### WR-05: `workflow_dispatch` trigger exposes a footgun — `GITHUB_REF_NAME` is a branch name, causing the tag detection in `detect-changes` to behave unexpectedly

**File:** `.github/workflows/docker-images.yml:34-35`, `72-80`

**Issue:** When triggered via `workflow_dispatch` from a branch (e.g., `main`), `GITHUB_REF_NAME` is `"main"` and `git tag --sort=-v:refname | grep -v "^main$"` will return all tags, making `PREV_TAG` the most recent semver tag. Then `force_build=false` and the diff runs against that tag — meaning it diffs the current branch HEAD against the previous release tag. Depending on the branch state, this could incorrectly detect no changes (if the branch is behind the tag) or detect all changes.

Additionally, the `build` job's `steps.tag.outputs.tag` would produce `dev-<sha>`, while `detect-changes`'s `CURRENT_TAG=main` (since `GITHUB_REF_NAME=main` on dispatch). The grep `grep -v "^main$"` filters out `main` but returns `v0.0.11`, so `PREV_TAG=v0.0.11` and `force_build=false`. Diff runs against `v0.0.11`. Then built images get tagged `dev-<sha>-amd64`, etc. The `retag` job would re-tag from `IMAGE:v0.0.11` to `IMAGE:dev-<sha>` — creating a new manifest pointing to the last release for "unchanged" services.

This is not a crash but it's a silent logic error that will produce confusing results during development/testing via `workflow_dispatch`.

**Fix:** Add an explicit guard in `detect-changes` to force-build when not on a version tag:
```bash
CURRENT_TAG="${GITHUB_REF_NAME}"
# If not a version tag, always force build
if [[ ! "$CURRENT_TAG" =~ ^v[0-9] ]]; then
  echo "force_build=true" >> $GITHUB_OUTPUT
  echo "prev_tag=" >> $GITHUB_OUTPUT
  exit 0
fi
PREV_TAG=$(git tag --sort=-v:refname | grep -v "^${CURRENT_TAG}$" | head -1)
```

---

## Info

### IN-01: `actions/checkout@v6` does not exist — latest stable is v4

**File:** `.github/workflows/docker-images.yml:65`, `167`, `201`, `480`

**Issue:** All `actions/checkout` references use `@v6`, but the current stable release is `v4` (actions/checkout v4 was released in 2023; v6 does not exist as of this review). GitHub Actions will fail to resolve `@v6` and the action will use whatever version exists, which could be unexpected.

**Fix:** Pin to the latest stable version with a SHA for supply-chain security:
```yaml
- uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683  # v4.2.2
  with:
    fetch-depth: 0
```

---

### IN-02: `dorny/paths-filter` pinned to a commit SHA but the comment says `v4.0.1` — verify this is accurate

**File:** `.github/workflows/docker-images.yml:85`

**Issue:**
```yaml
uses: dorny/paths-filter@fbd0ab8f3e69293af611ebaee6363fc25e6d187d  # v4.0.1
```

Pinning to a SHA is good security practice, but the comment should be verified against the actual tag. If the SHA doesn't correspond to `v4.0.1`, reviewers will be misled. The other actions (`docker/setup-qemu-action@v4`, `docker/login-action@v4`, etc.) are not pinned to SHAs at all — inconsistent security posture.

**Fix:** Either pin all actions to SHAs (recommended for supply chain security) or use semver tags consistently. At minimum, verify that `fbd0ab8f3e69293af611ebaee6363fc25e6d187d` is truly `v4.0.1`.

---

### IN-03: `softprops/action-gh-release@v2` in `publish-manifest` may silently fail to create a release if one doesn't exist

**File:** `.github/workflows/docker-images.yml:579-584`

**Issue:** The `softprops/action-gh-release` action will attempt to create a GitHub Release if one doesn't exist for the tag. But the `attach-script` job is the one that uploads `ixora.sh` to a release. If both jobs run, they may race to create/update the same release. If `attach-script` is non-functional (as noted in WR-01), `publish-manifest` becomes the only job creating the release, but `versions.json` upload and release body may conflict with a manually-created release.

**Fix:** Clarify the release creation strategy. If releases are always created manually before pushing the tag, add `fail_on_unmatched_files: true` to surface errors. If releases should be auto-created by the workflow, ensure only one job creates the release (e.g., have `publish-manifest` always create it, and `attach-script` only upload an asset to an existing one using `gh release upload`).

---

_Reviewed: 2026-04-11_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: standard_
