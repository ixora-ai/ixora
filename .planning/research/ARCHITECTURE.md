# Architecture Patterns: Release Pipeline & CLI Upgrade

**Domain:** CI/CD pipeline, version manifest, and CLI upgrade architecture for multi-image monorepo
**Researched:** 2026-04-11

## Recommended Architecture

The release pipeline has four distinct components that communicate through a version manifest stored in the Git repository and published to GHCR as image labels. The design principle is: **CI decides what changed, the manifest records it, images carry it, and the CLI reads it.**

```
Developer tags vX.Y.Z
        |
        v
  +------------------+
  | CI: detect-changes|  (dorny/paths-filter)
  +------------------+
        |
  changed: [api, ui]   unchanged: [mcp-server]
        |                    |
        v                    v
  +----------+    +---------------------+
  | Build &  |    | Re-tag: imagetools  |
  | push new |    | create vX.Y.Z from |
  | images   |    | previous tag        |
  +----------+    +---------------------+
        |                    |
        v                    v
  +--------------------------------------+
  | Manifest job: write versions.json    |
  | to release assets & embed in images  |
  +--------------------------------------+
        |
        v
  +--------------------------------------+
  | CLI: ixora upgrade                   |
  | 1. Fetch versions.json from release  |
  | 2. Compare digests with running      |
  | 3. Pull only changed images          |
  | 4. Regenerate compose, restart       |
  +--------------------------------------+
```

### Component Boundaries

| Component | Responsibility | Communicates With | Lives In |
|-----------|---------------|-------------------|----------|
| **CI Pipeline** | Detect changes, build/re-tag images, publish manifest | GHCR registry, GitHub Releases | `.github/workflows/docker-images.yml` |
| **Version Manifest** | Record which image digest belongs to which release | CI (writes), CLI (reads), Release assets (stores) | `versions.json` in GitHub Release assets |
| **Compose Template** | Generate docker-compose.yml with correct image tags | CLI (generates), Docker runtime (consumes) | `ixora-cli/src/lib/templates/` and `deploy/ixora.sh` |
| **CLI Upgrade** | Detect what changed, pull selectively, validate health | GHCR registry (digest check), Docker runtime (pull/restart) | `ixora-cli/src/commands/upgrade.ts` |

### Data Flow: Tag to Running Containers

```
1. Developer pushes tag v0.1.0
2. CI: dorny/paths-filter compares v0.1.0..v0.0.9 (previous tag)
   Output: { api: true, ui: false, mcp: false }
3. CI build job: builds ixora-api for amd64/arm64/ppc64le
4. CI re-tag job: docker buildx imagetools create --tag ixora-ui:v0.1.0 ixora-ui:v0.0.9
5. CI re-tag job: docker buildx imagetools create --tag ixora-mcp-server:v0.1.0 ixora-mcp-server:v0.0.9
6. CI manifest job: builds versions.json with per-image digests
7. CI manifest job: attaches versions.json + ixora.sh to GitHub Release
8. User runs: ixora upgrade (or ixora upgrade v0.1.0)
9. CLI fetches versions.json from latest release
10. CLI compares remote digests against local running container digests
11. CLI pulls only ixora-api:v0.1.0 (ui and mcp unchanged, skip pull)
12. CLI updates IXORA_VERSION in .env, regenerates compose, restarts
13. CLI runs health checks, reports status
```

## Component 1: CI Pipeline Architecture

### Current State

The current pipeline (`.github/workflows/docker-images.yml`) triggers on all `v*` tags and builds all 3 images (api, ui, mcp-server) plus the ppc64le-only db image every time. It uses a build matrix of 3 images x 3 platforms = 9 builds, plus 3 manifest creation jobs. Every release rebuilds everything regardless of what changed.

### Target Architecture: Selective Builds

**Job structure:**

```
detect-changes  -->  build (matrix: changed images x platforms)
                -->  retag (matrix: unchanged images)
                -->  manifest (matrix: all images)
                -->  publish-manifest (versions.json to release)
                -->  attach-script (ixora.sh to release)
```

**Change detection job:**

Uses `dorny/paths-filter@v3` to compare the tagged commit against the previous release tag. Path filters for each image:

```yaml
filters:
  api:
    - 'app/**'
    - 'agents/**'
    - 'auth/**'
    - 'db/**'
    - 'knowledge/**'
    - 'learnings/**'
    - 'skills/**'
    - 'teams/**'
    - 'workflows/**'
    - 'tools/**'
    - 'scripts/**'
    - 'Dockerfile'
    - 'requirements*.txt'
    - 'pyproject.toml'
  ui:
    - 'carbon-ui/**'
  mcp-server:
    - 'tools/*.yaml'
    - 'tools/toolsets.json'
    - 'Dockerfile.mcp-tools'
```

**Key design decision:** The `tools/*.yaml` files affect both `api` (copied into the API image) and `mcp-server` (baked into the MCP image). Both must rebuild when tool definitions change.

**Re-tagging unchanged images:**

For images that did not change, use `docker buildx imagetools create` to create a new tag pointing at the previous release's manifest without any rebuild:

```bash
# Example: mcp-server unchanged between v0.0.9 and v0.1.0
docker buildx imagetools create \
  --tag ghcr.io/ibmi-agi/ixora-mcp-server:v0.1.0 \
  ghcr.io/ibmi-agi/ixora-mcp-server:v0.0.9
```

This is a registry-level operation. No image data is transferred. It creates a new manifest list tag pointing to the same layer digests. This means every release tag resolves for every image, maintaining the current invariant that `IXORA_VERSION=v0.1.0` works for all three images.

**Previous tag resolution:**

The detect-changes job needs to know the previous release tag to compute the diff. Approach:

```bash
# Get the tag before the current one
PREV_TAG=$(git tag --sort=-version:refname | grep '^v' | sed -n '2p')
```

For the first run or when no previous tag exists, fall back to building everything.

### Build Matrix Optimization

**Current cost:** 9 parallel builds + 3 manifest jobs = 12 jobs per release (all images always).

**Optimized cost (typical agent-only change):** 3 builds (api x 3 platforms) + 2 re-tags (ui, mcp) + 3 manifests + 1 versions.json = 9 jobs, but the 2 re-tag jobs take seconds vs. minutes for builds.

**ppc64le consideration:** The API image is the most expensive to build on ppc64le (~43s cached, up to 1h15m uncached when heavy deps change). The heavy-deps cache layer strategy already in place continues to apply. Re-tagging avoids ppc64le entirely for unchanged images.

### Workflow Dispatch Override

Add a `workflow_dispatch` input to force-build specific images regardless of change detection. This is needed for:
- Cache-seeding builds after heavy dependency updates
- Debugging build issues for a specific image
- Manual recovery if a re-tag goes wrong

```yaml
on:
  workflow_dispatch:
    inputs:
      force_build:
        description: 'Force build specific images (comma-separated: api,ui,mcp-server,all)'
        required: false
        default: ''
```

## Component 2: Version Manifest Architecture

### The Problem

Today, all images share a single `IXORA_VERSION` tag. The CLI has no way to know which images actually changed in a release. It pulls all three images every time, even if only one changed.

### The Manifest: `versions.json`

A JSON file published as a GitHub Release asset that records the exact state of each image for a given release:

```json
{
  "version": "v0.1.0",
  "released": "2026-04-11T14:30:00Z",
  "images": {
    "ixora-api": {
      "tag": "v0.1.0",
      "digest": "sha256:abc123...",
      "changed": true,
      "build_sha": "a1b2c3d"
    },
    "ixora-ui": {
      "tag": "v0.1.0",
      "digest": "sha256:def456...",
      "changed": false,
      "previous_tag": "v0.0.9",
      "build_sha": "e4f5g6h"
    },
    "ixora-mcp-server": {
      "tag": "v0.1.0",
      "digest": "sha256:ghi789...",
      "changed": false,
      "previous_tag": "v0.0.9",
      "build_sha": "e4f5g6h"
    }
  },
  "cli_min_version": "0.1.0",
  "breaking_changes": []
}
```

**Fields explained:**

- `digest`: The multi-platform manifest digest from GHCR. This is the authoritative identity of the image content.
- `changed`: Whether this image was rebuilt (true) or re-tagged (false) in this release.
- `previous_tag`: For re-tagged images, which release they were copied from.
- `build_sha`: The git commit that produced the image content.
- `cli_min_version`: Minimum CLI version required for this release. Enables the CLI to warn users to update the CLI itself before upgrading images.
- `breaking_changes`: Array of structured breaking change descriptions (empty in most releases).

### How CI Produces the Manifest

After the build and re-tag jobs complete, a `publish-manifest` job:

1. Queries GHCR for the digest of each image at the release tag using `docker buildx imagetools inspect`
2. Reads the detect-changes outputs to populate `changed` flags
3. Constructs the JSON
4. Attaches it to the GitHub Release via `gh release upload`

```bash
# Get digest without pulling
docker buildx imagetools inspect ghcr.io/ibmi-agi/ixora-api:v0.1.0 --format '{{json .Manifest.Digest}}'
```

### How the CLI Consumes the Manifest

The CLI fetches the manifest to make smart upgrade decisions:

```typescript
// Fetch manifest from GitHub Release
const manifest = await fetchVersionManifest("v0.1.0");

// Compare digests against running containers
for (const [name, info] of Object.entries(manifest.images)) {
  const localDigest = await getLocalImageDigest(name);
  if (localDigest === info.digest) {
    // Skip pull — same image content
  } else {
    // Pull this image
  }
}
```

### Manifest Storage Location

**Primary:** GitHub Release asset. The CLI already uses `gh` or GHCR token auth, so this is free infrastructure.

**Fallback:** For environments without GitHub API access, the CLI falls back to pulling all images (current behavior). No regression for air-gapped users.

**Not recommended:** Storing the manifest inside an image (OCI label or layer). This creates a chicken-and-egg problem — you'd need to pull the image to check if you need to pull it.

### Rollback via Manifest

Because every release tag points to valid images (either newly built or re-tagged), rollback is straightforward:

```bash
ixora upgrade v0.0.9   # Pins to previous release, pulls those tags
```

The manifest for v0.0.9 tells the CLI exactly which digests to expect, so it can verify the rollback succeeded.

## Component 3: CLI Upgrade Architecture

### Current State

Both the shell script (`deploy/ixora.sh`) and the Node.js CLI (`ixora-cli/`) implement upgrade as:

1. Write compose file
2. Optionally pin `IXORA_VERSION`
3. `docker compose pull` (pulls ALL images)
4. `docker compose up -d`
5. Wait for health checks

This is correct but wasteful — pulling 3 images when only 1 changed.

### Target: Selective Pull

The upgraded `ixora upgrade` command flow:

```
1. Fetch versions.json for target version
2. Check cli_min_version — warn if CLI needs update
3. Compare each image digest against local Docker
4. Pull only images whose digest differs
5. Update IXORA_VERSION in .env
6. Regenerate docker-compose.yml
7. docker compose up -d (recreates only changed services)
8. Health check all services
9. Report what changed
```

### Detecting Local Image Digests

The CLI can query the local Docker daemon for image digests:

```typescript
// Get the digest of the locally-pulled image
const result = await execa("docker", [
  "image", "inspect",
  `ghcr.io/ibmi-agi/ixora-api:${currentVersion}`,
  "--format", "{{index .RepoDigests 0}}"
]);
// Returns: ghcr.io/ibmi-agi/ixora-api@sha256:abc123...
```

Compare this against the manifest's `digest` field. If they match, skip the pull.

### Handling Breaking Changes

The `breaking_changes` field in the manifest enables the CLI to warn before destructive upgrades:

```json
{
  "breaking_changes": [
    {
      "component": "api",
      "description": "Database migration required",
      "action": "Run: docker compose exec api python -m app.migrate"
    }
  ]
}
```

The CLI displays these and asks for confirmation before proceeding. For non-interactive environments (scripts), `--yes` flag bypasses the prompt.

### Upgrade Output

```
ixora upgrade v0.1.0

==> Checking for updates...
  ixora-api:        v0.0.9 -> v0.1.0 (changed)
  ixora-ui:         v0.0.9 -> v0.1.0 (unchanged, skip pull)
  ixora-mcp-server: v0.0.9 -> v0.1.0 (unchanged, skip pull)

==> Pulling ixora-api:v0.1.0...
==> Restarting services...
==> All services healthy

Upgrade complete!
  Version: v0.1.0
  Pulled:  1 of 3 images
```

### Shell Script vs. Node.js CLI

Two CLIs exist today:

| Feature | `deploy/ixora.sh` (POSIX shell) | `ixora-cli` (Node.js/TypeScript) |
|---------|--------------------------------|----------------------------------|
| Distribution | Single file, embedded compose heredoc | npm package (`@ibm/ixora`) |
| Dependencies | None (POSIX sh + docker) | Node.js 18+, npm packages |
| Registry query | Would need `curl` + JSON parsing | Already has `fetchImageTags()` |
| Manifest parsing | Fragile with `grep`/`sed` | Native JSON parsing |
| Target audience | Advisory board, quick start | Power users, automation |

**Recommendation:** Implement selective upgrade in the Node.js CLI first. It has proper JSON parsing, async HTTP, and a test suite. The shell script continues to work as-is (pulls everything) and gains selective pull later or is deprecated in favor of the Node CLI.

## Component 4: Compose Template Changes

### Current Mechanism

Both CLIs generate `docker-compose.yml` dynamically from templates. The key pattern:

```yaml
image: ghcr.io/ibmi-agi/ixora-api:${IXORA_VERSION:-latest}
```

All images use the same `IXORA_VERSION` variable. This is correct and should not change. The umbrella version means every image has the same tag at every release (either from a build or a re-tag).

### What Needs to Change

**Nothing structural.** The compose template already works correctly with the umbrella version model. The key invariant — every release tag resolves for every image — is maintained by the re-tag step in CI.

The only potential change is adding image digest pinning as an optional security feature:

```yaml
# Current (tag-based, mutable)
image: ghcr.io/ibmi-agi/ixora-api:${IXORA_VERSION:-latest}

# Future option (digest-pinned, immutable)
image: ghcr.io/ibmi-agi/ixora-api@${IXORA_API_DIGEST:-sha256:abc123}
```

This is a "nice to have" for security-conscious deployments and should not be in the initial implementation.

## Patterns to Follow

### Pattern 1: Detect-Build-Retag-Manifest Pipeline

**What:** A four-phase CI pipeline where detection precedes building, unchanged images are re-tagged (not rebuilt), and a manifest records the result.

**When:** Every release (tag push).

**Why:** Avoids rebuilding images whose source did not change. A typical agent-code-only change rebuilds only the API image, saving ~70% of CI time and avoiding unnecessary image pulls for clients.

**Structure:**

```yaml
jobs:
  detect-changes:
    # Runs dorny/paths-filter, outputs per-image booleans
    outputs:
      api: ${{ steps.filter.outputs.api }}
      ui: ${{ steps.filter.outputs.ui }}
      mcp-server: ${{ steps.filter.outputs.mcp-server }}

  build:
    needs: detect-changes
    if: needs.detect-changes.outputs[matrix.image.filter_key] == 'true'
    strategy:
      matrix:
        image: [api, ui, mcp-server]
        platform: [amd64, arm64, ppc64le]

  retag:
    needs: detect-changes
    if: needs.detect-changes.outputs[matrix.image.filter_key] == 'false'
    strategy:
      matrix:
        image: [api, ui, mcp-server]

  manifest:
    needs: [build, retag]
    # Creates multi-platform manifest tags

  publish-manifest:
    needs: manifest
    # Writes versions.json to release
```

**Important nuance:** GitHub Actions matrix `if` conditions cannot dynamically reference matrix variables. The actual implementation will need to pass the change flags as a JSON string and use `fromJSON()` or a separate build-vs-retag determination per image.

### Pattern 2: Digest-Based Change Detection in CLI

**What:** Compare image content by digest rather than tag name to determine if a pull is needed.

**When:** During `ixora upgrade`.

**Why:** Tags are mutable pointers. Two different releases might have the same tag for unchanged images, but the digest is the content-addressable hash of the actual image layers. Comparing digests avoids unnecessary downloads.

### Pattern 3: Manifest-Gated Breaking Changes

**What:** Use the version manifest to communicate breaking changes before they take effect.

**When:** During `ixora upgrade` when `breaking_changes` is non-empty.

**Why:** Clients may be running unattended. Silent breaking changes cause support incidents. Explicit warnings with remediation steps let users prepare.

## Anti-Patterns to Avoid

### Anti-Pattern 1: Per-Image Independent Semver

**What:** Giving each image its own version number (api:1.2.3, ui:0.8.1, mcp:2.0.0).

**Why bad:** Creates a combinatorial explosion of compatibility. Which api version works with which ui version? The CLI would need a compatibility matrix. Users would need to understand three version numbers.

**Instead:** Umbrella version (one tag for all images) with the CI handling build-vs-retag behind the scenes. Users see one version number. The manifest tracks which images actually changed.

### Anti-Pattern 2: Storing Manifest Inside Images

**What:** Embedding `versions.json` as an OCI label or layer inside one of the images.

**Why bad:** Chicken-and-egg problem. To read the manifest, you'd need to pull the image. But the whole point of the manifest is to decide whether to pull.

**Instead:** Publish manifest as a GitHub Release asset (lightweight HTTP fetch) with fallback to full pull for air-gapped environments.

### Anti-Pattern 3: Path Filters in Workflow `on:` Triggers

**What:** Using `on.push.paths` to skip the entire workflow when certain files change.

**Why bad:** On tag pushes, path filters don't work (tags reference a commit, not a diff). Also, you still need the re-tag and manifest jobs even when nothing needs building.

**Instead:** Always trigger the workflow on tags. Use `dorny/paths-filter` inside the workflow to conditionally run build vs. re-tag jobs.

### Anti-Pattern 4: Trusting Tags Without Digest Verification

**What:** Assuming that pulling `ixora-api:v0.1.0` always gets the same image.

**Why bad:** Tags are mutable. A compromised registry or accidental re-push changes what a tag points to. In security-sensitive IBM i environments, this is a real concern.

**Instead:** Record digests in the manifest. The CLI can optionally verify that the pulled image matches the expected digest.

## Scalability Considerations

| Concern | Current (3 images) | At 5+ images | At 10+ images |
|---------|--------------------|--------------|----|
| CI build time | ~5min cached, all images | Path filter critical, re-tag saves most time | Consider splitting into per-image reusable workflows |
| Manifest complexity | Flat JSON, simple | Same structure, more entries | Same structure, maybe group by service type |
| CLI upgrade time | Pull 3 images | Selective pull essential | Parallel pulls, progress per image |
| Compose template | Hardcoded 3 services | Template handles dynamic count already (multi-system) | No change needed |
| Cache management | 3 images x 3 platforms = 9 cache entries | Registry cache scales well | May hit GHA cache size limits (10GB), prefer registry cache |

## Suggested Build Order

**Phase 1: CI Selective Builds (implement first)**

This delivers the most value with the least risk. The CI pipeline changes are internal to the development team — no client-facing changes.

1. Add `detect-changes` job with `dorny/paths-filter`
2. Add `retag` job using `docker buildx imagetools create`
3. Modify `build` job to only build changed images
4. Add `publish-manifest` job to create `versions.json`
5. Test with workflow_dispatch before the first real release

Rationale: This is pure CI infrastructure. If anything goes wrong, you can revert to building everything. No client impact.

**Phase 2: CLI Manifest Consumption (implement second)**

1. Add `fetchVersionManifest()` to `ixora-cli/src/lib/registry.ts`
2. Add `getLocalImageDigest()` helper
3. Modify `cmdUpgrade` to compare digests and pull selectively
4. Add upgrade output showing what changed vs. skipped
5. Implement `cli_min_version` check

Rationale: Depends on Phase 1 producing manifests. Additive change to CLI — falls back to full pull if manifest unavailable.

**Phase 3: Breaking Change Handling (implement third)**

1. Add `breaking_changes` parsing to CLI
2. Add interactive confirmation for breaking upgrades
3. Add `--yes` flag for non-interactive use
4. Document the breaking change format for CI to produce

Rationale: Depends on Phase 2's manifest infrastructure. Low urgency until the first actual breaking change.

**Phase 4: Shell Script Alignment (implement last, or deprecate)**

1. Either backport selective pull to `deploy/ixora.sh` (complex shell JSON parsing)
2. Or deprecate the shell script in favor of the Node.js CLI
3. The shell script continues working as-is in the meantime

Rationale: The shell script works fine today. Its limitation (pulls everything) is a performance issue, not a correctness issue.

## Sources

- [Docker buildx imagetools create documentation](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/) - Official Docker docs, HIGH confidence
- [dorny/paths-filter GitHub repository](https://github.com/dorny/paths-filter) - Official action docs, HIGH confidence
- [GHCR Working with Container Registry](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) - GitHub official docs, HIGH confidence
- [GitHub Actions monorepo path filtering guide (2026)](https://dev.to/pockit_tools/github-actions-in-2026-the-complete-guide-to-monorepo-cicd-and-self-hosted-runners-1jop) - Community guide, MEDIUM confidence
- [Selective CI for monorepos](https://stn-dts.github.io/2025/10/21/monorepo-github-actions.html) - Community guide, MEDIUM confidence
- [Docker Registry HTTP API V2](https://distribution.github.io/distribution/spec/api/) - CNCF specification, HIGH confidence
