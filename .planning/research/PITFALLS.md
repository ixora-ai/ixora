# Domain Pitfalls

**Domain:** Multi-image Docker monorepo CI/CD with selective builds, umbrella versioning, multi-arch (amd64/arm64/ppc64le), private GHCR distribution, and CLI-managed upgrades.
**Researched:** 2026-04-11

---

## Critical Pitfalls

Mistakes that cause broken releases, client-facing outages, or require rearchitecting.

### Pitfall 1: `dorny/paths-filter` Does Not Work on Tag Pushes

**What goes wrong:** The current CI workflow triggers on `push: tags: ['v*']`. `dorny/paths-filter` compares against a base commit to detect changed files. On tag pushes and `workflow_dispatch`, there is no natural base commit -- the action either fails outright with "No merge base found" or marks ALL files as added, causing every image to rebuild every time and defeating the entire purpose of selective builds.

**Why it happens:** `paths-filter` is designed for PR and branch push events where git history provides a natural comparison point. Tags are detached references without an obvious "before" state.

**Consequences:** Either CI always rebuilds everything (no savings) or path detection silently returns wrong results, causing unchanged images to rebuild or changed images to be skipped.

**Prevention:**
- Use an explicit `base` input pointing to the previous release tag. This requires the workflow to resolve the prior tag (e.g., `git describe --tags --abbrev=0 HEAD~1` or querying the GitHub API for the previous release).
- Alternative: Compare against the commit that the previous version tag points to, using `git diff --name-only <prev-tag> <current-tag>`.
- Test path detection logic in a dry-run mode before trusting it for selective builds.

**Detection:** CI build times stay flat regardless of what changed. Unchanged images are rebuilt every release.

**Phase:** Selective CI builds (first implementation phase). This is the very first thing to get right -- everything else depends on accurate change detection.

**Confidence:** HIGH -- documented in [dorny/paths-filter issue #235](https://github.com/dorny/paths-filter/issues/235) and [issue #100](https://github.com/dorny/paths-filter/issues/100).

---

### Pitfall 2: Re-Tagging a Non-Existent Previous Version

**What goes wrong:** The umbrella versioning strategy re-tags unchanged images from the previous version to the new version using `docker buildx imagetools create --tag image:v0.6.0 image:v0.5.0`. If the source tag (`v0.5.0`) does not exist in the registry -- because it was the first release, because it was deleted, or because a previous build failed partway -- the re-tag command fails. If `fail-fast: false` is set, the manifest job may appear to succeed while producing an incomplete manifest.

**Why it happens:** The re-tag strategy assumes a continuous chain of releases. Any gap in that chain (first release, deleted tag, failed previous release) breaks the assumption.

**Consequences:** Release is broken or partially broken. The manifest points to missing architecture digests, causing pull failures on some platforms. Client's `ixora upgrade` pulls successfully on amd64 but fails on ppc64le.

**Prevention:**
- Before re-tagging, verify the source tag exists: `docker buildx imagetools inspect image:v0.5.0` and fall back to a full rebuild if it does not.
- For the very first release, all images must build. The CI must detect "no prior version" and skip re-tagging entirely.
- Store the "last known good version" as a workflow output or in a file in the repo so the re-tag step has an authoritative source.

**Detection:** `imagetools create` exits non-zero. Add a verification step after manifest creation that inspects each architecture in the manifest.

**Phase:** Selective CI builds / re-tagging implementation.

**Confidence:** HIGH -- this is a direct consequence of the re-tag design described in `agent-delivery-strategy.md`.

---

### Pitfall 3: Shared File Changes Cause Invisible Compatibility Breaks

**What goes wrong:** Files that affect multiple images but don't match any single service's path filter cause silent compatibility drift. Examples from this codebase:
- `requirements.txt` / `requirements-heavy.txt` -- used by `ixora-api` but if a transitive dependency also affects agent behavior, the MCP server's tool expectations may shift.
- `tools/*.yaml` + `tools/toolsets.json` -- copied into BOTH `ixora-api` (via `COPY . .`) and `ixora-mcp-server` (via `Dockerfile.mcp-tools`). If tools change, both images need to rebuild, but a naive path filter for `ixora-mcp-server` might only watch `Dockerfile.mcp-tools` and `tools/`.
- `pyproject.toml` / `uv.lock` -- changing Python metadata affects the API image but not the MCP server or UI.

**Why it happens:** Path filters are pattern-based. Shared files that straddle component boundaries are easy to miscategorize or miss entirely.

**Consequences:** Version N's ixora-api ships with new tool definitions but ixora-mcp-server is re-tagged from version N-1 with old tool definitions. Agents call tools that don't exist on the MCP server, producing cryptic runtime errors for clients.

**Prevention:**
- Map every file in the repo to which image(s) it affects. Create an explicit "shared" filter that triggers rebuilds of ALL affected images when shared files change.
- The `tools/` directory MUST trigger rebuilds of both `ixora-api` and `ixora-mcp-server`.
- `Dockerfile`, `Dockerfile.mcp-tools`, `docker-compose.yml`, `.dockerignore`, and CI workflow files should trigger full rebuilds.
- Document the path filter mapping in a comment block at the top of the workflow file.

**Detection:** Integration test that verifies tool definitions match between the API and MCP server images at the same version tag. Manual review of the path filter configuration during every workflow change.

**Phase:** Selective CI builds. Must be correct from the start -- this is the highest-risk aspect of selective builds.

**Confidence:** HIGH -- this is the classic monorepo selective build mistake documented widely ([STN-DTS guide](https://stn-dts.github.io/2025/10/21/monorepo-github-actions.html), [OneUpTime blog](https://oneuptime.com/blog/post/2025-12-20-monorepo-path-filters-github-actions/view)).

---

### Pitfall 4: Partial Upgrade Failure Leaves Client in Mixed-Version State

**What goes wrong:** During `ixora upgrade`, the CLI runs `docker compose pull` which pulls all 3 images. If one pull fails (network timeout, GHCR rate limit, auth token expired) but others succeed, the client ends up with a mix of old and new images. `docker compose up -d` then starts services at incompatible versions.

The current `ixora.sh` (line 962) runs `run_compose pull` without `--ignore-pull-failures`, so a single failure aborts the entire pull. This is actually the SAFER behavior -- but `docker compose pull` in v2 changed to abort-on-error (previously it was ignore-on-error), so the behavior depends on which compose version the client has.

**Why it happens:** Docker Compose `pull` is not atomic. Images are pulled independently. The CLI has no rollback mechanism -- once `IXORA_VERSION` is updated in `.env`, the compose file references the new version even if pulls failed.

**Consequences:** Client's system is broken. API expects MCP server features from the new version, but MCP server is still on the old version. Or UI makes API calls that the old API doesn't support.

**Prevention:**
- Verify all images are available BEFORE updating `IXORA_VERSION` in `.env`. Use `docker manifest inspect` or registry API calls to check that all 3 images exist at the target version for the client's architecture.
- If pull fails, roll back `IXORA_VERSION` to the previous value and restart with old images.
- The Node.js CLI (`upgrade.ts`) currently updates the env key (line 80) and writes the compose file (line 81) BEFORE pulling (line 96). Reverse this order: pull first, then update config.
- Add a `--dry-run` flag that checks registry availability without pulling.

**Detection:** `ixora status` should compare running image digests against the expected version tag. Warn if mismatched.

**Phase:** CLI upgrade hardening. Address after selective builds are working.

**Confidence:** HIGH -- documented in [docker/compose#8548](https://github.com/docker/compose/issues/8548). The current CLI code at `/Users/adamshedivy/Documents/IBM/sandbox/ai/ibmi-agi/ixora-cli/src/commands/upgrade.ts` confirms the vulnerable ordering.

---

### Pitfall 5: `docker compose up -d` Uses Stale Locally Cached Images

**What goes wrong:** If a client previously pulled `ixora-api:v0.5.0` and then runs `ixora upgrade` to `v0.6.0`, but the pull step is skipped (`--no-pull` flag) or fails silently, `docker compose up -d` will use whatever is locally cached. If the local cache has `ixora-api:v0.5.0` tagged as `latest` or the compose file still references `latest`, the old image runs despite the version bump.

The `ixora.sh` single-system compose template uses `${IXORA_VERSION:-latest}` as the fallback. If `IXORA_VERSION` is empty or unset (e.g., corrupted `.env` file), ALL images fall back to `latest`, which may be stale or nonexistent locally.

**Why it happens:** Docker does not automatically pull when `up -d` runs. It uses whatever image matching the tag is already present. The `:-latest` fallback is a safety net that becomes a trap if the `.env` file is corrupted.

**Consequences:** Client thinks they upgraded but is running old code. Bugs that should be fixed persist. New features don't appear.

**Prevention:**
- Always run `docker compose pull` before `up -d` during upgrades (the current CLI does this correctly when `--no-pull` is not used).
- Add post-upgrade verification: compare running container image digests against the expected registry digests.
- Validate `.env` file integrity before operations. If `IXORA_VERSION` is empty, refuse to start and prompt for reinstall.
- Consider using image digests (`image: ghcr.io/ibmi-agi/ixora-api@sha256:...`) instead of tags for pinning, though this adds complexity.

**Detection:** `ixora status` should display both the configured version and the actual running image digest.

**Phase:** CLI upgrade hardening.

**Confidence:** HIGH -- documented in [docker/compose#3574](https://github.com/docker/compose/issues/3574) with 200+ reactions.

---

## Moderate Pitfalls

### Pitfall 6: ppc64le QEMU Builds Are Fragile and Slow

**What goes wrong:** The current CI builds ppc64le images via QEMU emulation on `ubuntu-latest` (x86_64). QEMU emulation for ppc64le is 2-5x slower than native builds and prone to:
- Random segfaults during compilation of native extensions (numpy, cryptography, uvloop).
- OOM kills when the runner's memory is exhausted under emulation overhead.
- Timeout failures on GitHub Actions' 6-hour job limit for complex builds.

The `requirements-heavy.txt` lists numpy, uvloop, httptools, sqlalchemy, pyyaml, and other packages with C extensions. The `PPC64LE_WHEELS` build arg points to a custom wheel server (`wheels.developerfirst.ibm.com`) to mitigate this, but if that server is down or missing a wheel version, builds fall back to source compilation under QEMU.

**Why it happens:** There is no native ppc64le CI runner available on GitHub Actions. QEMU user-mode emulation is inherently fragile for complex compilation workloads.

**Prevention:**
- Keep `requirements-heavy.txt` aggressively up to date with the custom wheel server. Every new native-extension dependency must have a pre-built ppc64le wheel.
- Add a health check for the wheel server in CI before starting the ppc64le build. If the wheel server is down, skip ppc64le and warn rather than failing the entire release.
- Set explicit timeouts on the ppc64le build job shorter than GitHub's 6-hour limit to fail fast.
- Consider caching the ppc64le builder stage separately and more aggressively (the current workflow already does registry + GHA cache, which is good).
- Long term: investigate IBM Power servers as self-hosted runners for native ppc64le builds.

**Detection:** ppc64le build times that are >3x the amd64 build time. Flaky CI failures that only occur on ppc64le.

**Phase:** Multi-architecture build hardening. Can be addressed in parallel with selective builds.

**Confidence:** HIGH -- directly observed in the current Dockerfile and workflow configuration. [pyca/cryptography#6086](https://github.com/pyca/cryptography/issues/6086) and [pyca/cryptography#7723](https://github.com/pyca/cryptography/issues/7723) document ppc64le wheel issues.

---

### Pitfall 7: Manifest Creation Race with Parallel Platform Builds

**What goes wrong:** The current workflow builds each `image x platform` combination in parallel, then creates manifests in a separate job. If one platform build (typically ppc64le, the slowest) fails or times out, the manifest job runs with only 2 of 3 platform digests. The current manifest creation command hardcodes all 3 platforms:

```bash
IMAGES="${IMAGE}:amd64-${TAG} ${IMAGE}:arm64-${TAG} ${IMAGE}:ppc64le-${TAG}"
```

If any platform-specific tag is missing, `imagetools create` fails entirely.

Additionally, `docker buildx imagetools create` has a known concurrent map writes panic ([docker/buildx#2229](https://github.com/docker/buildx/issues/2229)) that can occur during manifest creation.

**Why it happens:** `fail-fast: false` in the build matrix means individual platform builds can fail without stopping others. The manifest job depends on the build job completing, but "completing" includes failure.

**Consequences:** Release pipeline fails at the manifest step even though 2 of 3 platforms built successfully. Or worse, the release is blocked entirely by a transient ppc64le failure.

**Prevention:**
- Add a pre-manifest verification step that checks which platform tags actually exist in the registry before attempting manifest creation.
- Build the manifest command dynamically based on which platforms succeeded, with a minimum threshold (e.g., amd64 + arm64 required, ppc64le optional).
- For the `imagetools create` panic: pin to a known-stable buildx version and add retry logic.
- Consider making ppc64le an optional platform that doesn't block releases.

**Detection:** Manifest job fails despite most platform builds succeeding. Check build job statuses individually.

**Phase:** Multi-architecture build hardening.

**Confidence:** MEDIUM -- the `imagetools create` panic is documented but may be fixed in newer versions. The hardcoded platform list is directly visible in the current workflow (line 182-183).

---

### Pitfall 8: `COPY . .` in Dockerfile Invalidates Layer Cache on Any File Change

**What goes wrong:** The `ixora-api` Dockerfile's final stage copies the entire application directory with `COPY --chown=${USER}:${USER} . .` (line 66). This means ANY file change in the repo -- a README edit, a docs change, a CI workflow tweak -- invalidates the application layer cache. On ppc64le under QEMU, this means the entire image must be rebuilt from that layer forward, adding minutes to builds.

**Why it happens:** The `COPY . .` pattern is simple but cache-hostile. Docker checksums all files to determine cache validity.

**Consequences:** Builds are slower than necessary. Selective builds help (unchanged images won't rebuild) but when a shared file triggers a rebuild, the cache miss cascade makes it more expensive than it needs to be.

**Prevention:**
- Use a `.dockerignore` file that excludes non-runtime files: `docs/`, `.github/`, `.planning/`, `*.md` (except those needed at runtime), test files.
- Consider splitting the COPY into targeted layers: `COPY app/ app/`, `COPY agents/ agents/`, etc. This allows Docker to cache layers independently.
- Verify `.dockerignore` exists and is comprehensive. Check whether the current one excludes enough.

**Detection:** Build logs show the `COPY . .` layer rebuilding even when only documentation changed.

**Phase:** Build optimization. Low urgency but compounds with selective build savings.

**Confidence:** HIGH -- standard Docker build optimization. [Docker docs on cache optimization](https://docs.docker.com/build/cache/optimize/).

---

### Pitfall 9: Docker Compose Variable Substitution Traps

**What goes wrong:** The compose file uses `${IXORA_VERSION:-latest}` for image tags. Docker Compose has subtle differences between `${VAR:-default}` (uses default when VAR is unset OR empty) and `${VAR-default}` (uses default only when VAR is unset). If `IXORA_VERSION=''` (empty string, not unset) is written to `.env`, the behavior differs:
- `${IXORA_VERSION:-latest}` resolves to `latest` (empty treated as unset)
- `${IXORA_VERSION-latest}` resolves to `''` (empty string, resulting in `ghcr.io/ibmi-agi/ixora-api:` -- an invalid image reference)

The multi-system compose template (`_write_multi_system_compose`, line 256) resolves `IXORA_VERSION` in the shell BEFORE writing the heredoc, meaning the version is baked into the file rather than using compose-time interpolation. This creates a different behavior than the single-system template where the version is interpolated at compose runtime.

**Why it happens:** Shell heredoc variable expansion and Docker Compose variable interpolation are different systems with different escaping rules. The two compose templates use different approaches.

**Consequences:** After an upgrade that somehow writes an empty version, services pull `latest` (which may be an older cached image) instead of the intended version. Or worse, the compose file contains a bare `:` in the image reference, causing a parse error.

**Prevention:**
- Validate `IXORA_VERSION` is non-empty and matches `^v\d+\.\d+\.\d+$` before writing to `.env`.
- Use the same interpolation approach in both single-system and multi-system templates.
- Add a `config` validation step that parses the generated compose file and checks all image references resolve to valid tags.

**Detection:** `docker compose config` after generating the compose file. This validates all interpolations.

**Phase:** CLI upgrade hardening.

**Confidence:** HIGH -- directly observable in the current `ixora.sh` source. [docker/compose#5185](https://github.com/docker/compose/issues/5185) documents the empty-default trap.

---

### Pitfall 10: GHCR Token Expiry Breaks Client Pulls Silently

**What goes wrong:** Clients pull private images from GHCR using a personal access token (PAT). Classic PATs (which many existing clients may use) are being sunsetted by GitHub. Fine-grained PATs have mandatory expiration dates. When a token expires:
- `docker compose pull` fails with an authentication error, but the error message from GHCR is often unhelpful ("unauthorized" without specifying which token or why).
- If the client previously pulled images, `docker compose up -d` may still work with stale cached images, masking the auth failure until they actually need a new version.

**Why it happens:** GitHub is transitioning from classic PATs (which can be infinite-lifetime) to fine-grained PATs (which must expire). The `ixora` CLI does not manage or monitor token health.

**Consequences:** Client cannot upgrade. Error messages are confusing. Support burden increases.

**Prevention:**
- Add a `ixora auth check` command that validates the GHCR token before attempting pulls.
- On auth failure during `ixora upgrade`, provide a clear message: "Your GHCR access token has expired. Generate a new one at https://github.com/settings/tokens and run `ixora config set GHCR_TOKEN <new-token>`."
- Document token rotation in the CLI's help output.
- Consider using a GitHub App installation token for distribution (longer-lived, auto-refreshing) instead of user PATs.

**Detection:** `ixora upgrade` fails with "unauthorized". `ixora auth check` (if implemented) proactively warns before expiry.

**Phase:** CLI auth hardening. Can be deferred until after core pipeline changes.

**Confidence:** MEDIUM -- the classic token sunset timeline is still evolving. [GitHub community discussion #177617](https://github.com/orgs/community/discussions/177617) and [discussion #36441](https://github.com/orgs/community/discussions/36441).

---

## Minor Pitfalls

### Pitfall 11: Two CLIs Drifting Out of Sync

**What goes wrong:** There are two CLI implementations: the original `ixora.sh` (shell script, `deploy/ixora.sh` in the main repo) and the new Node.js `ixora-cli` (separate `ixora-cli` repo). The shell script is attached to GitHub Releases and used by existing clients. The Node.js CLI is the replacement. During the transition, features or bug fixes may be applied to one but not the other.

**Why it happens:** Parallel implementations exist during migration. No automated test ensures feature parity.

**Prevention:**
- Define a cutover date after which only the Node.js CLI receives updates.
- Until cutover, maintain a feature parity checklist.
- The release workflow attaches `ixora.sh` to releases -- add a check that the shell script version matches the release tag.

**Detection:** Client reports a bug that only reproduces on one CLI version.

**Phase:** Not directly related to the pipeline milestone, but worth tracking.

**Confidence:** HIGH -- directly observed. `ixora.sh` has `SCRIPT_VERSION="0.0.10"` while `ixora-cli` has `SCRIPT_VERSION = "0.1.3"`.

---

### Pitfall 12: GHA Cache Eviction Under Pressure

**What goes wrong:** The workflow uses both registry cache and GitHub Actions cache (`type=gha`). GHA cache has a 10 GB per-repository limit. With 3 images x 3 platforms, that's 9 cache entries competing for 10 GB. Adding selective builds means cache entries for unchanged images age out faster because they're not refreshed on every build. When the cache is evicted, the next build of that image+platform combination does a full rebuild.

**Why it happens:** GHA cache uses LRU eviction. Infrequent rebuilds (the whole point of selective builds) mean cache entries for stable services get evicted by frequent builds of the fast-changing service.

**Prevention:**
- Rely primarily on registry cache (`type=registry`), which has no size limit. GHA cache should be secondary.
- The current workflow already does this correctly (registry cache is listed first in `cache-from`). Verify the registry cache is actually being used by checking build logs.
- Consider removing GHA cache entirely if registry cache proves sufficient, freeing the 10 GB limit for other workflows.

**Detection:** Build times spike for an image that hasn't changed in a while when it's forced to rebuild.

**Phase:** Build optimization.

**Confidence:** MEDIUM -- depends on actual cache sizes. [GitHub docs](https://docs.github.com/en/actions/using-workflows/caching-dependencies-to-speed-up-workflows#usage-limits-and-eviction-policy) specify the 10 GB limit.

---

### Pitfall 13: `imagetools create` Converts Manifest Type Unexpectedly

**What goes wrong:** When re-tagging a single source image using `docker buildx imagetools create`, the output manifest type may change from `application/vnd.docker.distribution.manifest.v2+json` to `application/vnd.docker.distribution.manifest.list.v2+json` even when only one platform is present. Some registries and older Docker clients may not handle this correctly.

**Why it happens:** `imagetools create` defaults to wrapping single-source images in a manifest list (index). This is usually fine but can confuse tooling that expects a specific manifest type.

**Prevention:**
- Use `--prefer-index=false` when re-tagging single-architecture images (like `ixora-db` which is ppc64le-only).
- For multi-arch re-tags, the default behavior is correct.

**Detection:** `docker buildx imagetools inspect` shows a manifest list wrapper around a single platform entry.

**Phase:** Selective CI builds / re-tagging implementation.

**Confidence:** HIGH -- documented in [docker/buildx#2481](https://github.com/docker/buildx/issues/2481).

---

## Phase-Specific Warnings

| Phase Topic | Likely Pitfall | Mitigation |
|-------------|---------------|------------|
| Selective CI builds | paths-filter fails on tag pushes (#1) | Use explicit base tag comparison, not paths-filter's default |
| Selective CI builds | Shared files missed by path filters (#3) | Map all files to images; `tools/` triggers both API and MCP server |
| Re-tagging unchanged images | Source tag doesn't exist (#2) | Verify source exists before re-tag; handle first-release edge case |
| Re-tagging unchanged images | Manifest type conversion (#13) | Use `--prefer-index=false` for single-arch re-tags |
| Manifest creation | Partial platform failure blocks release (#7) | Dynamic manifest based on available platforms; ppc64le optional |
| ppc64le builds | QEMU flakiness and timeouts (#6) | Wheel server health check; aggressive caching; optional platform |
| CLI upgrade | Partial pull leaves mixed versions (#4) | Verify images exist before updating .env; add rollback |
| CLI upgrade | Stale cached images (#5) | Always pull before up; verify running digests post-upgrade |
| CLI upgrade | Compose variable substitution (#9) | Validate IXORA_VERSION non-empty; use consistent interpolation |
| CLI auth | GHCR token expiry (#10) | `ixora auth check` command; clear error messages |
| Build optimization | `COPY . .` cache invalidation (#8) | Comprehensive `.dockerignore`; targeted COPY layers |
| Build optimization | GHA cache eviction (#12) | Prioritize registry cache; monitor cache hit rates |

## Sources

- [dorny/paths-filter issue #235: workflow_dispatch changes not detected](https://github.com/dorny/paths-filter/issues/235)
- [dorny/paths-filter issue #100: scheduled event handling](https://github.com/dorny/paths-filter/issues/100)
- [docker/buildx issue #2481: imagetools create manifest type conversion](https://github.com/docker/buildx/issues/2481)
- [docker/buildx issue #2229: imagetools create concurrent map writes panic](https://github.com/docker/buildx/issues/2229)
- [docker/buildx issue #1744: retagging multiarch manifests](https://github.com/docker/buildx/issues/1744)
- [docker/compose issue #8548: pull aborts everything on errors](https://github.com/docker/compose/issues/8548)
- [docker/compose issue #3574: up doesn't pull latest image](https://github.com/docker/compose/issues/3574)
- [docker/compose issue #5185: empty default value not supported](https://github.com/docker/compose/issues/5185)
- [pyca/cryptography issue #6086: ppc64le wheel request](https://github.com/pyca/cryptography/issues/6086)
- [pyca/cryptography issue #7723: buildx and ppc64le wheel](https://github.com/pyca/cryptography/issues/7723)
- [GitHub community discussion #177617: classic token sunset and GHCR](https://github.com/orgs/community/discussions/177617)
- [GitHub community discussion #36441: fine-grained PAT feedback](https://github.com/orgs/community/discussions/36441)
- [Docker docs: build cache invalidation](https://docs.docker.com/build/cache/invalidation/)
- [Docker docs: imagetools create](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/)
- [STN-DTS: Selective CI for monorepos](https://stn-dts.github.io/2025/10/21/monorepo-github-actions.html)
- [OneUpTime: Monorepo path filters in GitHub Actions](https://oneuptime.com/blog/post/2025-12-20-monorepo-path-filters-github-actions/view)
- [docker/build-push-action issue #846: matrix for multi-platform builds](https://github.com/docker/build-push-action/issues/846)
