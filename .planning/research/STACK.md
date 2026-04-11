# Technology Stack: CI/CD Selective Builds & Release Pipeline

**Project:** Ixora Release Pipeline Improvements
**Researched:** 2026-04-11
**Focus:** CI/CD selective builds, multi-image versioning, CLI-driven deployment upgrades

## Recommended Stack

### GitHub Actions (CI/CD Orchestration)

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| `dorny/paths-filter` | `v4` (SHA: `fbd0ab8f3e69293af611ebaee6363fc25e6d187d`) | Detect which services changed between releases | Industry standard for monorepo selective builds. Outputs boolean per filter, enabling conditional job execution. Actively maintained (v4.0.1, March 2025). Node 24 runtime. |
| `docker/build-push-action` | `v7` | Build and push Docker images | Current major version (v7.1.0, April 2025). Node 24 runtime, ESM migration. Generates build summaries with step-by-step execution details. |
| `docker/setup-buildx-action` | `v4` | Set up Docker Buildx builder | Current major version (v4.0.0, March 2025). Node 24 runtime. Required for multi-platform builds and `imagetools create`. |
| `docker/login-action` | `v4` | Authenticate to GHCR | Current major version (v4.1.0, April 2025). Handles GHCR token exchange. |
| `docker/setup-qemu-action` | `v4` | QEMU emulation for ppc64le | Current major version (v4.0.0, March 2025). Required for cross-platform builds (ppc64le on amd64 runners). |
| `docker/metadata-action` | `v6` | Extract version tags from Git refs | Current major version (v6.0.0, March 2025). Optional -- could replace manual tag extraction shell scripts with `type=semver` patterns. |
| `actions/checkout` | `v6` | Checkout code with full history | Current major version (v6.0.2, January 2025). Must use `fetch-depth: 0` for tag-to-tag diff. |

**Confidence: HIGH** -- All versions verified against GitHub release pages (April 2026).

### Docker Buildx (Image Re-tagging)

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| `docker buildx imagetools create` | (bundled with buildx) | Re-tag unchanged images without rebuilding | Creates new manifest tags from existing manifests in-registry. Zero compute, seconds to complete. Preserves multi-arch manifest structure. This is the key enabler for the "only build what changed" strategy. |

**Confidence: HIGH** -- Verified against Docker official documentation. The command operates entirely server-side in the registry -- no image data is downloaded or uploaded.

### Versioning Strategy

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| Git tags (`v0.X.Y`) | N/A | Single umbrella version for all images | All 3 main images share one version. Matches existing CLI behavior (`fetchImageTags` filters `^v\d+\.\d+\.\d+$`). No compatibility matrix needed at this scale. |
| `VERSION` file (root) | N/A | Single source of truth for project version | Read by CI, CLI, and compose templates. Prevents version drift between release tag and embedded version strings. |

**Confidence: HIGH** -- This is the "Strategy 2" already decided in `agent-delivery-strategy.md`. Research confirms it is the right call for 3-4 images with a small team.

### Version Manifest

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| JSON manifest | N/A | Manifest format attached to GitHub Release | Universal parsing, native in Node.js CLI, parseable with `jq` in shell. Contains per-image build status (built vs re-tagged) and digests. |
| GitHub Releases API | N/A | Manifest storage and distribution | Free infrastructure, already used for `ixora.sh` attachment, `gh release download` for authenticated access to private repos. |
| `gh` CLI | latest | Release asset management | Already required, authenticated, handles private repos. |

**Confidence: HIGH** -- Already in use for `ixora.sh` distribution. Extending to version manifests is zero new infrastructure.

### GHCR Distribution

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| GHCR (ghcr.io) | N/A | Private image hosting and distribution | Already in use. Supports multi-arch manifests, OCI artifacts, and fine-grained visibility controls independent of repo visibility. |
| `GITHUB_TOKEN` (workflow) | N/A | CI authentication to GHCR | Use workflow-scoped `GITHUB_TOKEN` with `packages: write` permission. Avoids PAT management overhead. Automatically linked to source repo. |
| PAT (classic, `read:packages`) | N/A | Client-side image pulls | Required for private image pulls from GHCR by `ixora` CLI. Fine-grained tokens do NOT support GHCR -- must use classic PATs with `read:packages` scope. |

**Confidence: HIGH** -- Verified against GitHub official documentation. Fine-grained token limitation for GHCR is a documented constraint.

### Build Caching

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| Registry cache (`type=registry`) | N/A | Primary cache backend | Persistent, no eviction policy, no 10GB limit, shareable across workflow runs. Works well with multi-platform builds where GHA cache per-branch isolation causes misses. Already in use in current workflow. |
| GHA cache (`type=gha`) | N/A | Secondary/fallback cache | Fast retrieval from GitHub infrastructure. Subject to 10GB limit and branch-scoped eviction. Good as fallback when registry cache misses. Already in use as secondary in current workflow. |

**Confidence: HIGH** -- The dual-cache strategy (registry primary + GHA fallback) that the current workflow already uses is the recommended approach for multi-platform builds.

### CLI Tooling (No Changes Needed)

| Technology | Version | Purpose | Why |
|------------|---------|---------|-----|
| Node.js (ixora-cli) | 18+ | CLI runtime | Already the chosen platform, TypeScript, native JSON handling. |
| `execa` | 9.x | Docker command execution | Already in ixora-cli. |
| `commander` | 13.x | CLI argument parsing | Already in ixora-cli. |
| `@inquirer/prompts` | 7.x | Interactive version selection | Already in upgrade command. |

**Confidence: HIGH** -- The CLI upgrade flow is already well-designed. The selective build pipeline is transparent to the CLI.

## Critical Design: Tag Push + Selective Builds

**Problem:** GitHub Actions native `paths:` filters do NOT evaluate on tag pushes. When you push `v0.6.0`, the workflow triggers regardless of which files changed. This means `dorny/paths-filter` must run as a job step (not a workflow trigger filter) to detect changes at runtime.

**Solution pattern:**

```yaml
# Workflow triggers on tag push (no native path filtering available)
on:
  push:
    tags: ['v*']

jobs:
  detect-changes:
    runs-on: ubuntu-latest
    outputs:
      api: ${{ steps.filter.outputs.api }}
      ui: ${{ steps.filter.outputs.ui }}
      mcp: ${{ steps.filter.outputs.mcp }}
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0  # Full history required for tag-to-tag diff

      - name: Find previous release tag
        id: prev
        run: |
          PREV=$(git tag --sort=-v:refname | grep '^v[0-9]' | sed -n '2p')
          echo "tag=${PREV}" >> $GITHUB_OUTPUT

      - uses: dorny/paths-filter@v4
        id: filter
        with:
          base: ${{ steps.prev.outputs.tag }}
          filters: |
            api:
              - 'app/**'
              - 'agents/**'
              - 'teams/**'
              - 'workflows/**'
              - 'Dockerfile'
              - 'pyproject.toml'
              - 'uv.lock'
            ui:
              - 'carbon-ui/**'
            mcp:
              - 'Dockerfile.mcp-tools'
              - 'tools/**'

  build-api:
    needs: detect-changes
    if: needs.detect-changes.outputs.api == 'true'
    # ... build ixora-api (existing matrix build)

  retag-api:
    needs: detect-changes
    if: needs.detect-changes.outputs.api == 'false'
    # ... docker buildx imagetools create --tag image:vNEW image:vOLD
```

**Confidence: HIGH** -- The `base` parameter for `dorny/paths-filter` accepts tags. `git tag --sort=-v:refname` for finding the previous release tag is a proven pattern. `fetch-depth: 0` requirement is documented.

## Security: Pin Third-Party Actions by SHA

After the `tj-actions/changed-files` supply chain attack (CVE-2025-30066, March 2025), SHA pinning is a strong recommendation. Tags can be maliciously re-pointed; commit SHAs cannot.

**Pragmatic tiered approach for Ixora:**

| Action | Pin Strategy | Rationale |
|--------|-------------|-----------|
| `dorny/paths-filter` | SHA pin (`fbd0ab8...`) | Single maintainer, third-party. Higher risk profile. |
| `docker/*` actions | Version tag (`@v4`, `@v7`) | Maintained by Docker Inc. with strong governance and multi-reviewer merge requirements. |
| `actions/checkout` | Version tag (`@v6`) | Maintained by GitHub itself. Lowest risk. |

**Confidence: MEDIUM** -- SHA pinning is objectively more secure, but the pragmatic tier approach balances security with maintainability. Full SHA pinning is ideal but increases update friction.

## Version Upgrade Path for Current Workflow

The current workflow (`.github/workflows/docker-images.yml`) uses older action versions that should be upgraded:

| Action | Current | Recommended | Notes |
|--------|---------|-------------|-------|
| `actions/checkout` | `@v4` | `@v6` | Persist-creds behavior changed. Test with `fetch-depth: 0`. |
| `docker/setup-qemu-action` | `@v3` | `@v4` | Node 24 runtime. Requires Actions Runner v2.327.1+. GitHub-hosted runners meet this. |
| `docker/setup-buildx-action` | `@v3` | `@v4` | Node 24 runtime. Same runner requirement. |
| `docker/login-action` | `@v3` | `@v4` | Node 24 runtime. Same runner requirement. |
| `docker/build-push-action` | `@v6` | `@v7` | Node 24 runtime, ESM migration. No API changes affecting current usage. |
| (new) `dorny/paths-filter` | N/A | `@v4` | New addition for selective builds. |
| (new) `docker/metadata-action` | N/A | `@v6` | Optional. Could replace manual tag extraction shell scripts. |

**Confidence: HIGH** -- All v4/v6/v7 releases are Node 24 migrations, not API-breaking. The current workflow's matrix strategy and build args will work without changes.

## CLI Upgrade Pattern Analysis

The current `ixora upgrade` command already implements the correct pattern:

1. Fetch available tags from GHCR registry API
2. User selects version (or passes explicitly)
3. `docker compose down --remove-orphans`
4. Update `.env` with `IXORA_VERSION=vX.Y.Z`
5. Regenerate `docker-compose.yml` from template
6. `docker compose pull`
7. `docker compose up -d`
8. Wait for health checks

**No changes needed to the CLI upgrade flow.** The selective build pipeline is transparent to the CLI -- it pulls images by tag and does not care whether they were freshly built or re-tagged from a previous version.

**How other tools handle multi-service upgrades (for reference):**

| Tool | Approach | Relevance to Ixora |
|------|----------|---------------------|
| Supabase | Independent semver per service. 13+ services justify the complexity. Compose file has pinned image tags. | Too complex for 3-4 images. |
| Coolify | Merges base + custom compose files. Upgrades overwrite base, preserve custom. Web UI driven. | Interesting custom-overlay pattern, but Ixora uses env-based templating which is simpler. |
| PhotoPrism / LinuxServer | `docker compose pull && docker compose up -d`. Version pinned in compose file or `.env`. | Closest to Ixora's pattern. Validates the approach. |

## Alternatives Considered

| Category | Recommended | Alternative | Why Not |
|----------|-------------|-------------|---------|
| Change detection | `dorny/paths-filter@v4` | `tj-actions/changed-files` | **Supply chain attack (CVE-2025-30066, March 2025).** All tags were compromised to exfiltrate CI secrets. Even though patched (v46+), the trust is broken. dorny/paths-filter has a cleaner security history and smaller attack surface. |
| Change detection | `dorny/paths-filter@v4` | Native GitHub `paths:` filter | Does not work on tag push events. Cannot be used for job-level filtering in tag-triggered workflows. |
| Change detection | `dorny/paths-filter@v4` | Raw `git diff --name-only` shell script | Works, but reinvents what paths-filter does with pattern matching, boolean outputs, and job conditioning. More code to maintain. |
| Image re-tagging | `docker buildx imagetools create` | `skopeo copy` | Adds a dependency. `imagetools create` is built into buildx which is already set up in the workflow. Same server-side operation. |
| Image re-tagging | `docker buildx imagetools create` | `crane copy` (google/go-containerregistry) | Extra binary to install. No advantage over built-in imagetools. |
| Versioning | Umbrella (single `vX.Y.Z`) | Independent semver per service | Overkill for 3-4 images. Three version numbers, three release processes, compatibility matrix. Supabase does this with 13+ services -- Ixora does not need it. |
| Versioning | Umbrella (single `vX.Y.Z`) | Per-service git tags (`api/v1.0.0`) | Breaks existing CLI. `fetchImageTags` filters for `^v\d+\.\d+\.\d+$`. Would require CLI changes for zero benefit. |
| Release automation | Manual `git tag` + push | `release-please` / `changesets` | Designed for npm/package monorepos, not Docker image monorepos. The release lifecycle here is "tag -> CI builds images -> done". These tools add PR-based ceremony that does not match the workflow. |
| Build cache | Registry + GHA dual | GHA only | 10GB limit, branch-scoped eviction. With 3 images x 3 platforms, cache footprint is large. |
| GHCR auth (CI) | `GITHUB_TOKEN` | Personal Access Token | `GITHUB_TOKEN` is auto-provisioned, auto-scoped, auto-rotated. PATs are a security liability in CI. |
| GHCR auth (clients) | Classic PAT | Fine-grained PAT | Fine-grained tokens do NOT support GHCR. Documented GitHub limitation. |

## What NOT to Use

| Tool | Why Not |
|------|---------|
| `tj-actions/changed-files` | Supply chain attack (CVE-2025-30066). All tags compromised March 2025. Even post-patch, avoid for new projects. |
| Watchtower / compose-updater | Auto-update daemons for production containers. Ixora clients need explicit version control via `ixora upgrade`, not silent background updates. |
| Turborepo / Nx | Designed for JS/TS monorepo task orchestration. Ixora is a Python+Docker project, not an npm workspace. |
| `release-please` / `changesets` | Designed for package publishing workflows. Ixora's release is "tag -> build images -> done". These add ceremony without value. |
| Docker Compose `pull_policy: always` | Forces pulls on every `up`. Clients should pull explicitly during `ixora upgrade`, not on every container start. |
| Helm / Kubernetes | Ixora deploys via Docker Compose to on-prem IBM i environments. Kubernetes is out of scope. |

## No New Infrastructure Required

The entire pipeline enhancement uses tools already available:
- GitHub Actions (existing)
- Docker buildx (existing in CI runners)
- `gh` CLI (existing dependency)
- GHCR (existing registry)
- Node.js + existing npm packages (ixora-cli already built)

The only new GitHub Action dependency is `dorny/paths-filter@v4`.

## Sources

### Verified (HIGH confidence)
- [dorny/paths-filter GitHub repo](https://github.com/dorny/paths-filter) -- v4.0.1 release, SHA verified
- [docker/build-push-action releases](https://github.com/docker/build-push-action/releases) -- v7.1.0 confirmed April 2025
- [docker/setup-buildx-action releases](https://github.com/docker/setup-buildx-action/releases) -- v4.0.0 confirmed March 2025
- [docker/login-action releases](https://github.com/docker/login-action/releases) -- v4.1.0 confirmed April 2025
- [docker/setup-qemu-action releases](https://github.com/docker/setup-qemu-action/releases) -- v4.0.0 confirmed March 2025
- [docker/metadata-action releases](https://github.com/docker/metadata-action/releases) -- v6.0.0 confirmed March 2025
- [actions/checkout releases](https://github.com/actions/checkout/releases) -- v6.0.2 confirmed January 2025
- [docker buildx imagetools create docs](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/) -- Official Docker documentation
- [GitHub Actions paths filter limitation on tags](https://github.com/orgs/community/discussions/165354) -- Native path filters skip tag pushes
- [GHCR working with container registry](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) -- Official GitHub docs
- [Docker build cache backends](https://docs.docker.com/build/cache/backends/) -- Official Docker docs on GHA vs registry cache
- [Supabase Docker Compose](https://github.com/supabase/supabase/blob/master/docker/docker-compose.yml) -- Multi-service versioning reference

### Security References
- [CVE-2025-30066: tj-actions/changed-files compromise](https://www.cisa.gov/news-events/alerts/2025/03/18/supply-chain-compromise-third-party-github-action-cve-2025-30066) -- CISA advisory
- [GitHub Actions SHA pinning](https://docs.github.com/en/actions/reference/security/secure-use) -- Official GitHub security guidance
- [GitHub Actions SHA pinning enforcement](https://github.blog/changelog/2025-08-15-github-actions-policy-now-supports-blocking-and-sha-pinning-actions/) -- Org-level policy support
