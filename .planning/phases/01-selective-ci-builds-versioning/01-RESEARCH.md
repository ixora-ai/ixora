# Phase 1: Selective CI Builds & Versioning - Research

**Researched:** 2026-04-11
**Domain:** GitHub Actions CI/CD, Docker multi-arch builds, change detection, image re-tagging
**Confidence:** HIGH

## Summary

This phase transforms the existing `docker-images.yml` workflow from "rebuild everything on every tag push" to a selective pipeline that detects which services changed, rebuilds only those, re-tags unchanged images, and publishes a version manifest. The existing workflow is well-structured (matrix-based parallel builds, multiplatform manifests, GHCR publishing) and needs surgical modification rather than rewriting.

The core technical pattern is: (1) `dorny/paths-filter` compares the tag push against the previous tag to identify changed file paths, (2) changed paths map to service names via filter rules, (3) changed services go through the existing build matrix, (4) unchanged services get re-tagged via `docker buildx imagetools create --tag`, (5) a final job generates `versions.json` with per-image digests and uploads it as a GitHub Release asset.

**Primary recommendation:** Restructure the existing `docker-images.yml` into five sequential job groups: detect-changes -> build (conditional) -> re-tag (conditional) -> manifest -> publish-manifest. Use `dorny/paths-filter@v4` SHA-pinned for change detection with explicit `base` set to the previous git tag. Upgrade all GitHub Actions to current major versions per CI-05.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CI-01 | Selective image builds -- only rebuild container images for services whose source files changed | dorny/paths-filter v4 with path-to-service mapping; conditional build matrix |
| CI-02 | Path-based change detection handles tag pushes correctly (dorny/paths-filter with explicit base tag resolution) | Use `base` parameter set to previous tag via git command; fetch-depth: 0 on checkout |
| CI-03 | Unchanged images are re-tagged with new version via `docker buildx imagetools create` (zero rebuild) | `docker buildx imagetools create --tag NEW OLD` copies manifest without rebuild |
| CI-04 | Shared file changes (tools/*.yaml, tools/toolsets.json) trigger rebuilds of both agentos-api AND ibmi-mcp-server | Filter rules include shared paths in both service filters |
| CI-05 | GitHub Actions upgraded to current major versions | checkout v6, build-push-action v7, setup-buildx v4, login-action v4, setup-qemu v4, metadata-action v6 |
| CI-06 | Third-party actions (dorny/paths-filter) are SHA-pinned | Pin to `dorny/paths-filter@fbd0ab8f3e69293af611ebaee6363fc25e6d187d` (v4.0.1) |
| CI-07 | Infrastructure file changes trigger rebuild of all images | Filter rules detect `.github/workflows/**`, `Dockerfile*`, `compose.yaml`, `docker-compose*.yml` |
| VER-01 | Umbrella version -- single semver tag applied to all images per release | Tag push triggers workflow; all images (built or re-tagged) get the same version tag |
| VER-02 | Version manifest (versions.json) published as GitHub Release asset | Final job generates JSON, uploads via `softprops/action-gh-release` or `gh release upload` |
| VER-03 | Release notes indicate which services actually changed | `detect-changes` job outputs feed into release body generation |
| VER-04 | First-release bootstrap -- CI detects "no prior version" and force-builds all images | If previous tag resolution fails, set `force_build=true` flag for all services |
</phase_requirements>

## Standard Stack

### Core

| Tool | Version | Purpose | Why Standard |
|------|---------|---------|--------------|
| `dorny/paths-filter` | v4.0.1 (SHA: `fbd0ab8f3e69293af611ebaee6363fc25e6d187d`) | Path-based change detection in GitHub Actions | De facto standard for monorepo change detection; supports tag-to-tag comparison via `base` parameter; actively maintained [VERIFIED: github.com/dorny/paths-filter/releases] |
| `actions/checkout` | v6 | Repository checkout | Current major version, required for workflow [VERIFIED: github.com/actions/checkout/releases] |
| `docker/build-push-action` | v7 | Build and push Docker images | Current major version with buildx support [VERIFIED: github.com/docker/build-push-action] |
| `docker/setup-buildx-action` | v4 | Set up Docker Buildx | Current major version (Node 24 runtime) [VERIFIED: github.com/docker/setup-buildx-action/releases] |
| `docker/login-action` | v4 | GHCR authentication | Current major version [VERIFIED: github.com/docker/login-action/releases] |
| `docker/setup-qemu-action` | v4 | QEMU for ppc64le emulation | Current major version [VERIFIED: github.com/docker/setup-qemu-action/releases] |
| `docker/metadata-action` | v6 | Docker image metadata extraction | Current major version [VERIFIED: github.com/docker/metadata-action/releases] |
| `softprops/action-gh-release` | v2 | Create/update GitHub Releases with assets | Standard action for release asset upload [VERIFIED: github.com/softprops/action-gh-release/releases] |
| `docker buildx imagetools create` | (CLI) | Re-tag existing images without rebuild | Official Docker method for manifest manipulation [CITED: docs.docker.com/reference/cli/docker/buildx/imagetools/create/] |
| `docker buildx imagetools inspect` | (CLI) | Extract image digests | Official Docker method for manifest inspection [CITED: docs.docker.com/reference/cli/docker/buildx/imagetools/inspect/] |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `dorny/paths-filter` | `tj-actions/changed-files` | **REJECTED** -- compromised in supply chain attack (CVE-2025-30066), explicitly listed in Out of Scope in REQUIREMENTS.md [VERIFIED: CISA advisory] |
| `dorny/paths-filter` | Native `paths:` trigger filter in GitHub Actions | Cannot detect changes between tags; only filters at workflow trigger level, not per-job |
| `softprops/action-gh-release` | `gh release upload` CLI | Both work; `gh release upload` is simpler for single-file uploads but `softprops/action-gh-release` handles release creation + asset upload atomically |

## Architecture Patterns

### Current Workflow Structure (docker-images.yml)

```
on: push tags v*
  |
  +-- attach-script (release event only)
  +-- build (matrix: 3 images x 3 platforms = 9 jobs)
  +-- manifest (needs: build; matrix: 3 images)
  +-- manifest-single-arch (needs: build; matrix: ixora-db)
```

### Target Workflow Structure

```
on: push tags v*
  |
  +-- detect-changes          # NEW: dorny/paths-filter, outputs per-service booleans
  |
  +-- build                   # MODIFIED: conditional on detect-changes outputs
  |     (only changed services x platforms)
  |
  +-- retag                   # NEW: re-tag unchanged services with new version
  |     (only unchanged services)
  |
  +-- manifest                # EXISTING: create multiplatform manifests
  |     (all services -- both built and re-tagged)
  |
  +-- manifest-single-arch    # EXISTING: ixora-db (ppc64le only)
  |
  +-- publish-manifest        # NEW: generate versions.json, upload to release
```

### Path-to-Service Mapping

Based on analysis of the codebase, Dockerfiles, and build contexts:

```yaml
# dorny/paths-filter configuration
filters: |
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
  ui:
    - 'carbon-ui/**'
  mcp:
    - 'tools/*.yaml'
    - 'tools/toolsets.json'
    - 'Dockerfile.mcp-tools'
  db:
    - 'Dockerfile.pgvector'
  infra:
    - '.github/workflows/**'
    - 'Dockerfile*'
    - 'compose.yaml'
    - 'compose.auth.yaml'
    - 'deploy/docker-compose.yml'
```

**Key insight -- shared files:** `tools/*.yaml` and `tools/toolsets.json` appear in both `api` and `mcp` filters because:
- `Dockerfile` (api) does `COPY . .` which includes `tools/`
- `Dockerfile.mcp-tools` explicitly copies `tools/*.yaml` and `tools/toolsets.json`

This satisfies CI-04 (shared file changes trigger both rebuilds).

**Key insight -- infra filter:** The `infra` filter is a "rebuild all" trigger. When any file in this filter changes, all services are force-rebuilt. This satisfies CI-07.

### Re-tagging Pattern

For unchanged services, use `docker buildx imagetools create` to copy the existing multiplatform manifest under the new tag:

```bash
# Re-tag an unchanged service (zero rebuild, ~2-3 seconds)
PREV_TAG="v0.0.11"
NEW_TAG="v0.0.12"
IMAGE="ghcr.io/ibmi-agi/ixora-api"

docker buildx imagetools create \
  --tag "${IMAGE}:${NEW_TAG}" \
  "${IMAGE}:${PREV_TAG}"
```

This creates a new manifest tag pointing to the same underlying image layers. No download, no rebuild, no re-push of layers. [CITED: docs.docker.com/reference/cli/docker/buildx/imagetools/create/]

### Digest Extraction Pattern

After building or re-tagging, extract the manifest digest for `versions.json`:

```bash
# Extract digest from a manifest
DIGEST=$(docker buildx imagetools inspect "${IMAGE}:${TAG}" \
  --format '{{json .Manifest}}' | jq -r '.digest')
```

Or use `--metadata-file` with `imagetools create`:

```bash
docker buildx imagetools create \
  --tag "${IMAGE}:${NEW_TAG}" \
  --metadata-file /tmp/metadata.json \
  "${IMAGE}:${PREV_TAG}"

DIGEST=$(jq -r '.["containerimage.descriptor"].digest' /tmp/metadata.json)
```

[CITED: docs.docker.com/reference/cli/docker/buildx/imagetools/inspect/]

### versions.json Manifest Schema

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
    "ixora-ui": {
      "image": "ghcr.io/ibmi-agi/ixora-ui",
      "tag": "v0.0.12",
      "digest": "sha256:def456...",
      "changed": false
    },
    "ixora-mcp-server": {
      "image": "ghcr.io/ibmi-agi/ixora-mcp-server",
      "tag": "v0.0.12",
      "digest": "sha256:789abc...",
      "changed": false
    },
    "ixora-db": {
      "image": "ghcr.io/ibmi-agi/ixora-db",
      "tag": "v0.0.12",
      "digest": "sha256:fed321...",
      "changed": false
    }
  }
}
```

### Previous Tag Resolution

For tag pushes, `dorny/paths-filter` needs the previous tag as `base`. GitHub Actions does not provide this automatically.

```bash
# Get the previous tag before the current one
CURRENT_TAG="${GITHUB_REF_NAME}"  # e.g., v0.0.12
PREV_TAG=$(git tag --sort=-v:refname | grep -v "^${CURRENT_TAG}$" | head -1)

# If no previous tag exists (first release), force-build all
if [ -z "$PREV_TAG" ]; then
  echo "force_build=true" >> $GITHUB_OUTPUT
else
  echo "prev_tag=${PREV_TAG}" >> $GITHUB_OUTPUT
  echo "force_build=false" >> $GITHUB_OUTPUT
fi
```

This satisfies VER-04 (first-release bootstrap).

### Anti-Patterns to Avoid

- **Using `paths:` trigger filtering**: GitHub Actions' native `paths:` filter only works at trigger time, not for comparing between tags. It cannot detect which files changed between two tags.
- **Using `tj-actions/changed-files`**: Compromised in supply chain attack (CVE-2025-30066). Explicitly out of scope per REQUIREMENTS.md.
- **Rebuilding all images on every release**: The current approach. Wastes ~70% of CI time when only one service changed.
- **Pulling and re-pushing images for re-tagging**: `docker pull` + `docker tag` + `docker push` downloads all layers. `docker buildx imagetools create` operates at the manifest level without downloading layers.
- **Shallow checkout for tag comparison**: `actions/checkout` defaults to `fetch-depth: 1`. Change detection between tags requires `fetch-depth: 0` to have both tags available.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Path-based change detection | Custom shell script diffing `git diff --name-only` and parsing paths | `dorny/paths-filter` | Handles glob patterns, multiple filter groups, edge cases with merge commits, outputs boolean per filter; battle-tested in thousands of repos |
| Image re-tagging | `docker pull` + `docker tag` + `docker push` | `docker buildx imagetools create --tag` | Operates at manifest level without downloading layers; handles multi-arch manifests correctly |
| Release asset upload | Custom `curl` calls to GitHub API | `softprops/action-gh-release` or `gh release upload` | Handles auth, content-type, error handling, retry |
| Semver tag sorting | Custom regex parsing | `git tag --sort=-v:refname` | Git's built-in version sort handles semver correctly |
| SHA-pinning verification | Manual SHA lookup | StepSecurity's action-advisor or manual release page check | [CITED: app.stepsecurity.io/action-advisor/dorny/paths-filter] |

**Key insight:** The workflow's complexity is in orchestration (conditional jobs, matrix filtering, artifact passing), not in any single step. Every individual step has a standard tool.

## Common Pitfalls

### Pitfall 1: Shallow Checkout Breaks Tag Comparison
**What goes wrong:** `dorny/paths-filter` cannot find the previous tag because `actions/checkout` defaults to `fetch-depth: 1`.
**Why it happens:** Tag pushes only fetch the tagged commit, not history.
**How to avoid:** Set `fetch-depth: 0` in the `detect-changes` job's checkout step. This fetches all tags and history needed for comparison.
**Warning signs:** `paths-filter` reports all files as changed (falls back to treating everything as new).

### Pitfall 2: Re-tagging Fails When Previous Tag Doesn't Exist in Registry
**What goes wrong:** `docker buildx imagetools create --tag NEW OLD` fails because `OLD` tag doesn't exist in GHCR.
**Why it happens:** First release after migrating the workflow -- old tags may have been pushed under a different workflow or with different tag naming.
**How to avoid:** The `force_build` flag from VER-04 bootstrap handles this. If previous tag doesn't exist, build all images.
**Warning signs:** `imagetools create` exits with "manifest not found" error.

### Pitfall 3: Matrix Conditional Execution with Dynamic Includes
**What goes wrong:** GitHub Actions doesn't support runtime-conditional matrix entries cleanly. You can't conditionally include/exclude matrix entries based on another job's outputs without a workaround.
**Why it happens:** Matrix is defined statically at workflow parse time.
**How to avoid:** Use `if:` conditions on the build job itself, checking the detect-changes outputs per image name. Or use a dynamic matrix generated by a setup job that outputs a JSON array.
**Warning signs:** All images build even when only one changed; or no images build because conditions are wrong.

### Pitfall 4: Permissions for Release Asset Upload
**What goes wrong:** The `publish-manifest` job fails to upload `versions.json` to the release.
**Why it happens:** The workflow has `contents: read` at the top level. Uploading release assets requires `contents: write`.
**How to avoid:** Set `permissions: contents: write` on the `publish-manifest` job (the existing `attach-script` job already does this correctly).
**Warning signs:** 403 Forbidden when uploading release assets.

### Pitfall 5: Race Condition Between Build and Re-tag
**What goes wrong:** The `retag` job runs before the `build` job completes, or the `manifest` job starts before both are done.
**Why it happens:** Incorrect `needs:` dependencies.
**How to avoid:** `manifest` must `needs: [build, retag]`. Both build and retag can run in parallel since they operate on different images.
**Warning signs:** `manifest` fails because platform-specific images aren't ready.

### Pitfall 6: ixora-db Image is ppc64le-Only
**What goes wrong:** Re-tagging logic assumes all images have the same platform set (amd64, arm64, ppc64le).
**Why it happens:** `ixora-db` builds only for ppc64le (it's a custom pgvector build only needed on IBM i).
**How to avoid:** The re-tag and manifest jobs must handle `ixora-db` separately, just as the current workflow does with `manifest-single-arch`. The path filter for `db` only watches `Dockerfile.pgvector`.
**Warning signs:** `imagetools create` fails trying to reference amd64/arm64 images for ixora-db.

## Code Examples

### detect-changes Job

```yaml
# Source: pattern based on dorny/paths-filter README
detect-changes:
  runs-on: ubuntu-latest
  outputs:
    api: ${{ steps.filter.outputs.api }}
    ui: ${{ steps.filter.outputs.ui }}
    mcp: ${{ steps.filter.outputs.mcp }}
    db: ${{ steps.filter.outputs.db }}
    infra: ${{ steps.filter.outputs.infra }}
    force_build: ${{ steps.prev-tag.outputs.force_build }}
    prev_tag: ${{ steps.prev-tag.outputs.prev_tag }}
  steps:
    - uses: actions/checkout@v6
      with:
        fetch-depth: 0

    - name: Get previous tag
      id: prev-tag
      run: |
        CURRENT_TAG="${GITHUB_REF_NAME}"
        PREV_TAG=$(git tag --sort=-v:refname | grep -v "^${CURRENT_TAG}$" | head -1)
        if [ -z "$PREV_TAG" ]; then
          echo "force_build=true" >> $GITHUB_OUTPUT
          echo "prev_tag=" >> $GITHUB_OUTPUT
        else
          echo "force_build=false" >> $GITHUB_OUTPUT
          echo "prev_tag=${PREV_TAG}" >> $GITHUB_OUTPUT
        fi

    - name: Detect changed paths
      if: steps.prev-tag.outputs.force_build == 'false'
      id: filter
      uses: dorny/paths-filter@fbd0ab8f3e69293af611ebaee6363fc25e6d187d  # v4.0.1
      with:
        base: ${{ steps.prev-tag.outputs.prev_tag }}
        filters: |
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
          ui:
            - 'carbon-ui/**'
          mcp:
            - 'tools/*.yaml'
            - 'tools/toolsets.json'
            - 'Dockerfile.mcp-tools'
          db:
            - 'Dockerfile.pgvector'
          infra:
            - '.github/workflows/**'
            - 'Dockerfile*'
            - 'compose.yaml'
            - 'compose.auth.yaml'
            - 'deploy/docker-compose.yml'
```

### Re-tag Job

```yaml
# Source: docker buildx imagetools create docs
retag:
  needs: [detect-changes, build]
  if: needs.detect-changes.outputs.force_build == 'false'
  runs-on: ubuntu-latest
  permissions:
    contents: read
    packages: write
  strategy:
    matrix:
      include:
        - image: ixora-api
          changed: ${{ needs.detect-changes.outputs.api }}
        - image: ixora-ui
          changed: ${{ needs.detect-changes.outputs.ui }}
        - image: ixora-mcp-server
          changed: ${{ needs.detect-changes.outputs.mcp }}
  steps:
    - name: Skip if changed (already built)
      if: matrix.changed == 'true' || needs.detect-changes.outputs.infra == 'true'
      run: echo "Image was rebuilt, skipping re-tag"

    - name: Set up Docker Buildx
      if: matrix.changed == 'false' && needs.detect-changes.outputs.infra == 'false'
      uses: docker/setup-buildx-action@v4

    - name: Log in to GHCR
      if: matrix.changed == 'false' && needs.detect-changes.outputs.infra == 'false'
      uses: docker/login-action@v4
      with:
        registry: ghcr.io
        username: ${{ github.actor }}
        password: ${{ secrets.GITHUB_TOKEN }}

    - name: Re-tag with new version
      if: matrix.changed == 'false' && needs.detect-changes.outputs.infra == 'false'
      run: |
        IMAGE="ghcr.io/${{ github.repository_owner }}/${{ matrix.image }}"
        PREV_TAG="${{ needs.detect-changes.outputs.prev_tag }}"
        NEW_TAG="${{ github.ref_name }}"
        docker buildx imagetools create \
          --tag "${IMAGE}:${NEW_TAG}" \
          "${IMAGE}:${PREV_TAG}"
```

### versions.json Generation

```yaml
# Source: custom pattern for version manifest
publish-manifest:
  needs: [detect-changes, manifest, manifest-single-arch]
  runs-on: ubuntu-latest
  permissions:
    contents: write
    packages: read
  steps:
    - uses: actions/checkout@v6

    - name: Set up Docker Buildx
      uses: docker/setup-buildx-action@v4

    - name: Log in to GHCR
      uses: docker/login-action@v4
      with:
        registry: ghcr.io
        username: ${{ github.actor }}
        password: ${{ secrets.GITHUB_TOKEN }}

    - name: Generate versions.json
      run: |
        TAG="${{ github.ref_name }}"
        NAMESPACE="${{ github.repository_owner }}"
        FORCE="${{ needs.detect-changes.outputs.force_build }}"

        generate_entry() {
          local name=$1
          local changed=$2
          local image="ghcr.io/${NAMESPACE}/${name}"
          local digest
          digest=$(docker buildx imagetools inspect "${image}:${TAG}" \
            --format '{{json .Manifest}}' | jq -r '.digest')
          jq -n \
            --arg image "$image" \
            --arg tag "$TAG" \
            --arg digest "$digest" \
            --argjson changed "$changed" \
            '{image: $image, tag: $tag, digest: $digest, changed: $changed}'
        }

        API_CHANGED=$( [ "${{ needs.detect-changes.outputs.api }}" = "true" ] || \
                       [ "${{ needs.detect-changes.outputs.infra }}" = "true" ] || \
                       [ "$FORCE" = "true" ] && echo "true" || echo "false" )
        UI_CHANGED=$( [ "${{ needs.detect-changes.outputs.ui }}" = "true" ] || \
                      [ "${{ needs.detect-changes.outputs.infra }}" = "true" ] || \
                      [ "$FORCE" = "true" ] && echo "true" || echo "false" )
        MCP_CHANGED=$( [ "${{ needs.detect-changes.outputs.mcp }}" = "true" ] || \
                       [ "${{ needs.detect-changes.outputs.infra }}" = "true" ] || \
                       [ "$FORCE" = "true" ] && echo "true" || echo "false" )
        DB_CHANGED=$( [ "${{ needs.detect-changes.outputs.db }}" = "true" ] || \
                      [ "${{ needs.detect-changes.outputs.infra }}" = "true" ] || \
                      [ "$FORCE" = "true" ] && echo "true" || echo "false" )

        jq -n \
          --arg version "$TAG" \
          --arg timestamp "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
          --argjson api "$(generate_entry ixora-api $API_CHANGED)" \
          --argjson ui "$(generate_entry ixora-ui $UI_CHANGED)" \
          --argjson mcp "$(generate_entry ixora-mcp-server $MCP_CHANGED)" \
          --argjson db "$(generate_entry ixora-db $DB_CHANGED)" \
          '{
            version: $version,
            timestamp: $timestamp,
            images: {
              "ixora-api": $api,
              "ixora-ui": $ui,
              "ixora-mcp-server": $mcp,
              "ixora-db": $db
            }
          }' > versions.json

        cat versions.json

    - name: Upload versions.json to release
      uses: softprops/action-gh-release@v2
      with:
        files: versions.json
      env:
        GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

## State of the Art

| Old Approach (Current) | New Approach (This Phase) | Impact |
|-------------------------|---------------------------|--------|
| Rebuild all 3 images x 3 platforms = 9 builds on every tag | Build only changed services; re-tag unchanged | ~70% CI time reduction when 1 service changes |
| No version manifest | `versions.json` with per-image digests and change flags | Enables Phase 2 release automation and Phase 3 CLI verification |
| `actions/checkout@v4` | `actions/checkout@v6` | Node 24 runtime, future-proofed |
| `docker/build-push-action@v6` | `docker/build-push-action@v7` | Current major, Node 24 |
| `docker/setup-buildx-action@v3` | `docker/setup-buildx-action@v4` | Current major, Node 24 |
| `docker/login-action@v3` | `docker/login-action@v4` | Current major |
| `docker/setup-qemu-action@v3` | `docker/setup-qemu-action@v4` | Current major |
| No change detection | `dorny/paths-filter` SHA-pinned | Supply chain safe, precise detection |
| Tag reference for third-party actions | SHA-pinned third-party actions | Prevents tag hijacking (lesson from tj-actions CVE-2025-30066) |

**Deprecated/outdated:**
- `docker/build-push-action@v6`: Superseded by v7 (Node 24 runtime) [VERIFIED: github.com/docker/build-push-action]
- `docker/setup-buildx-action@v3`: Superseded by v4 [VERIFIED: github.com/docker/setup-buildx-action/releases]
- `docker/login-action@v3`: Superseded by v4 [VERIFIED: github.com/docker/login-action/releases]
- `docker/setup-qemu-action@v3`: Superseded by v4 [VERIFIED: github.com/docker/setup-qemu-action/releases]
- `actions/checkout@v4`: Superseded by v6 [VERIFIED: github.com/actions/checkout/releases]
- `tj-actions/changed-files`: Compromised, do not use (CVE-2025-30066) [VERIFIED: CISA advisory, NVD]

## Assumptions Log

> List all claims tagged [ASSUMED] in this research. The planner and discuss-phase use this
> section to identify decisions that need user confirmation before execution.

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | The `api` filter path list covers all directories that end up in the ixora-api image via `COPY . .` | Path-to-Service Mapping | Missing a directory means changes to that dir won't trigger API rebuild; user may need to verify directory list |
| A2 | `dorny/paths-filter` v4 `base` parameter works correctly with tag references (not just branch refs) | Architecture Patterns | If tags aren't supported as base, need alternative approach for tag-to-tag diff |
| A3 | `docker buildx imagetools create` correctly handles re-tagging multiplatform manifests that include ppc64le QEMU-built images | Re-tagging Pattern | If there's an issue with re-tagging QEMU-built manifests, may need per-platform re-tagging |

**Note on A1:** The `Dockerfile` uses `COPY . .` which copies the entire repo into the image. The filter list is based on directories that contain meaningful Python/config code. Files in root (like `README.md`, `.planning/`, `docs/`) are copied but don't affect runtime behavior. The filter intentionally excludes these to avoid unnecessary rebuilds. If a new top-level directory is added that contains runtime code, the filter must be updated.

## Open Questions

1. **ixora-db rebuild frequency**
   - What we know: `ixora-db` is a ppc64le-only pgvector build that changes extremely rarely (only when Dockerfile.pgvector changes or PostgreSQL/pgvector versions are bumped).
   - What's unclear: Should `ixora-db` be included in the versions.json manifest? The deploy `docker-compose.yml` references it conditionally.
   - Recommendation: Include it in versions.json for completeness. It's already in the workflow matrix and the re-tag cost is negligible.

2. **Release creation timing**
   - What we know: The current workflow triggers on `push: tags: v*` and the release is created manually via `gh release create` (per the ixora-release skill).
   - What's unclear: Should `publish-manifest` create the release if it doesn't exist, or should it assume the release was already created?
   - Recommendation: Use `softprops/action-gh-release` which creates the release if it doesn't exist, or updates it if it does. This is idempotent.

3. **Cache invalidation on re-tag**
   - What we know: The current workflow uses both registry and GHA caches for builds.
   - What's unclear: Do cache references need updating when re-tagging?
   - Recommendation: No. Re-tagging doesn't interact with build caches. Caches are only used during `docker build`, not during `imagetools create`.

## Environment Availability

> Step 2.6: SKIPPED (no external dependencies identified). This phase modifies GitHub Actions workflow files only -- all execution happens in GitHub-hosted runners, not locally.

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | N/A |
| V3 Session Management | no | N/A |
| V4 Access Control | yes | GITHUB_TOKEN scoped permissions per job |
| V5 Input Validation | no | N/A |
| V6 Cryptography | no | N/A |

### Known Threat Patterns for GitHub Actions CI/CD

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Supply chain attack via compromised action tags | Tampering | SHA-pin third-party actions (CI-06); only use major version tags for first-party GitHub/Docker actions |
| Secret exfiltration via malicious action code | Information Disclosure | SHA-pin (prevents tag reassignment); review action source before adopting |
| Overly broad `GITHUB_TOKEN` permissions | Elevation of Privilege | Per-job `permissions:` blocks with minimum required scopes |
| Tag-based workflow trigger injection | Spoofing | Workflow only triggers on tag push to the repo; `dorny/paths-filter` compares against git state, not untrusted input |

## Sources

### Primary (HIGH confidence)
- [docker/build-push-action](https://github.com/docker/build-push-action) - version, outputs, usage
- [docker/setup-buildx-action](https://github.com/docker/setup-buildx-action/releases) - v4.0.0 release
- [docker/setup-qemu-action](https://github.com/docker/setup-qemu-action/releases) - v4.0.0 release
- [docker/login-action](https://github.com/docker/login-action/releases) - v4 release
- [docker/metadata-action](https://github.com/docker/metadata-action/releases) - v6.0.0 release
- [Docker Docs: buildx imagetools create](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/) - re-tagging syntax, --metadata-file
- [Docker Docs: buildx imagetools inspect](https://docs.docker.com/reference/cli/docker/buildx/imagetools/inspect/) - digest extraction, --format
- [actions/checkout releases](https://github.com/actions/checkout/releases) - v6 current version
- [dorny/paths-filter releases](https://github.com/dorny/paths-filter/releases/tag/v4.0.1) - v4.0.1, SHA fbd0ab8f
- [CISA Advisory: CVE-2025-30066](https://www.cisa.gov/news-events/alerts/2025/03/18/supply-chain-compromise-third-party-github-action-cve-2025-30066) - tj-actions compromise
- [softprops/action-gh-release](https://github.com/softprops/action-gh-release) - v2.6.1 release asset upload

### Secondary (MEDIUM confidence)
- [StepSecurity: Action Advisor](https://app.stepsecurity.io/action-advisor/dorny/paths-filter) - SHA pinning guidance
- [Docker Docs: Multi-platform builds with GitHub Actions](https://docs.docker.com/build/ci/github-actions/multi-platform/) - workflow patterns

### Tertiary (LOW confidence)
- None

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH - all action versions verified against GitHub releases pages and Docker docs
- Architecture: HIGH - based on analysis of existing workflow, Dockerfiles, and directory structure in this repo
- Pitfalls: HIGH - derived from Docker/GitHub Actions documentation and known CVEs

**Research date:** 2026-04-11
**Valid until:** 2026-05-11 (stable domain; GitHub Actions major versions change infrequently)
