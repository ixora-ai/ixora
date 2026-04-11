# Phase 2: Release Automation - Research

**Researched:** 2026-04-11
**Domain:** GitHub Actions release workflows, Claude Code skill design, version bumping automation, `gh` CLI release management
**Confidence:** HIGH

## Summary

Phase 2 transforms the release process from a 6-step manual procedure (currently encoded in the `/ixora-release` Claude Code skill) into a single-command flow that integrates with the selective build pipeline built in Phase 1. The existing skill bumps versions in two files, commits, tags, pushes, creates a GitHub release with handwritten notes, and waits for CI verification. The new pipeline needs to do most of this automatically while preserving the human-authored changelog quality that the current release notes demonstrate.

The core architectural question is **who creates the release**: the skill (locally via `gh`) or CI (in the `publish-manifest` job). Today both can create a release, which introduces a race condition. Phase 1's `publish-manifest` job already creates a release if one doesn't exist, uploads `versions.json` and `ixora.sh`, and generates a "Services Changed" body. The skill also calls `gh release create` with a human-written changelog. The resolution is clear: the skill should create the release first (with the human changelog), push the tag, and let CI append the machine-generated manifest data. This is already partially working -- the `publish-manifest` job checks `if ! gh release view "$TAG"` before creating.

The REL-02 requirement (automatic release structure on merge to main) needs a decision on trigger strategy. Based on the project's current cadence (11 releases in ~2 months, irregular timing), the recommended approach is a `workflow_dispatch` release workflow that accepts a version bump type (patch/minor/major) rather than automatic releases on every merge. This keeps the developer in control of timing and version increments while reducing the release to a single button click or CLI command.

**Primary recommendation:** Create a new `release.yml` workflow triggered by `workflow_dispatch` with a version bump type input. This workflow bumps version strings, commits, tags, and pushes -- triggering the existing `docker-images.yml` which handles everything from selective builds through manifest publishing. Update the `/ixora-release` skill to either invoke this workflow or mirror its steps locally. The result: `gh workflow run release.yml -f bump=patch` is a single command that produces a complete release.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REL-01 | Update `/ixora-release` skill to work with selective build pipeline (version manifest generation, selective build awareness, updated verification steps) | Skill must stop creating release notes body (CI handles that), must verify selective build outputs, must check versions.json asset attachment |
| REL-02 | Automatic release structure on merges to main -- CI builds and tags images on merge, reducing manual release steps (exact trigger strategy needs further discussion) | `workflow_dispatch` with version bump type input is recommended; provides single-command release without fully automatic merges. Alternative: label-based trigger on PR merge. |
| REL-03 | Release process is simple enough that cutting a new release is a single command or automatic on merge | Single command: `gh workflow run release.yml -f bump=patch` or updated skill invocation `/ixora-release` |
</phase_requirements>

## Project Constraints (from CLAUDE.md)

- **Use `gh` CLI** for all GitHub operations -- never MCP GitHub tools or raw API
- **Use `uv run`** for Python commands -- never bare `python`, `ruff`, `mypy`
- **After editing `tools/*.yaml`** -- run `uv run python parse_mcp_tools.py` to regenerate
- **Validate before done** -- run `uv run ruff check .` and `uv run mypy . --config-file pyproject.toml` after Python changes
- **Restart Docker after code changes** -- `docker compose restart agentos-api`

## Standard Stack

### Core

| Tool | Version | Purpose | Why Standard |
|------|---------|---------|--------------|
| `gh` CLI | 2.x (installed on runners) | Release creation, asset upload, workflow dispatch | Already used in `publish-manifest` job, required by CLAUDE.md. Pre-installed on GitHub-hosted runners. [VERIFIED: current workflow uses `gh` CLI] |
| `workflow_dispatch` trigger | GitHub Actions native | Manual/CLI-triggered release workflow | Built-in to GitHub Actions, supports typed inputs, callable via `gh workflow run` [VERIFIED: docker-images.yml already uses this trigger] |
| `jq` | Pre-installed on runners | JSON manipulation for versions.json validation | Used in existing workflow for manifest generation [VERIFIED: current workflow] |
| `git tag --sort=-v:refname` | Git built-in | Semver-aware tag sorting for version determination | Already used in detect-changes job for previous tag resolution [VERIFIED: current workflow] |

### Supporting

| Tool | Version | Purpose | When to Use |
|------|---------|---------|-------------|
| `gh release create --generate-notes` | gh CLI 2.x | Auto-generate changelog from PR titles | Fallback when human-written notes aren't provided [VERIFIED: gh release create --help] |
| `npm version` | npm built-in | Version bumping in package.json | For carbon-ui/package.json version bumps [ASSUMED] |
| `sed` | POSIX | Version string replacement in shell scripts | For deploy/ixora.sh SCRIPT_VERSION updates [VERIFIED: examining ixora.sh] |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `workflow_dispatch` manual trigger | Automatic release on every merge to main | Loses control over version bump type and release timing; bad for fast iteration where multiple PRs merge between releases |
| `workflow_dispatch` manual trigger | PR label-based trigger (e.g., `release:patch`) | Adds ceremony to PR process; label must be applied before merge; error-prone when multiple PRs merge |
| New release.yml workflow | Extending docker-images.yml with version bump steps | Violates single-responsibility; docker-images.yml should only handle builds |
| `gh release create` | `softprops/action-gh-release@v2` | Phase 1 code review already replaced softprops with gh CLI to preserve release notes. Stay consistent. [VERIFIED: commit 41262fd] |

## Architecture Patterns

### Current Release Flow (6 manual steps via `/ixora-release` skill)

```
Developer (via Claude Code skill):
  1. Determine next version from git tags
  2. Bump version in carbon-ui/package.json + deploy/ixora.sh
  3. Commit + push to main
  4. Create + push git tag (vX.X.X)
  5. Create GitHub release via gh CLI (with human-written changelog + ixora.sh asset)
  6. Verify docker-images.yml workflow succeeds

CI (docker-images.yml, triggered by tag push):
  - detect-changes -> build/retag -> manifest -> publish-manifest
  - publish-manifest: creates release if missing, uploads versions.json + ixora.sh, generates "Services Changed" body
```

**Problems with current flow:**
1. Race condition: Skill creates release with changelog, then CI tries to create or update it
2. Release body may be overwritten by CI's machine-generated "Services Changed" section
3. Skill doesn't know about selective builds -- verification step just checks `completed + success`
4. No integration with versions.json -- skill doesn't validate manifest content
5. Release notes don't include which services changed vs. re-tagged

### Target Release Flow (1 command)

**Option A: `workflow_dispatch` release workflow (RECOMMENDED)**

```
Developer runs: gh workflow run release.yml -f bump=patch
                  OR: /ixora-release (invokes the workflow)

  release.yml (new workflow):
    1. Determine next version (semver bump from latest tag)
    2. Bump version strings (package.json, ixora.sh)
    3. Commit to main
    4. Create + push git tag
    5. Create GitHub Release with generated notes + custom service info
    6. Wait for docker-images.yml to complete (or just kick it off)

  docker-images.yml (existing, triggered by tag push):
    - detect-changes -> build/retag -> manifest -> publish-manifest
    - publish-manifest: uploads versions.json + ixora.sh, appends manifest info to release body
```

**Option B: Keep skill-only flow (simpler but less automatable)**

```
Developer runs: /ixora-release

  Skill (locally):
    1-5: Same as current but updated for selective builds
    6. Wait for CI, then verify versions.json content

  docker-images.yml: Same as current
```

**Recommendation:** Option A. It enables both CLI-triggered (`gh workflow run`) and skill-triggered releases, and the workflow is testable independently of Claude Code.

### Proposed release.yml Workflow Structure

```yaml
name: Release
on:
  workflow_dispatch:
    inputs:
      bump:
        description: 'Version bump type'
        required: true
        type: choice
        options:
          - patch
          - minor
          - major
        default: patch

jobs:
  release:
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0
          token: ${{ secrets.GITHUB_TOKEN }}  # Needed to push commits

      - name: Configure git
        run: |
          git config user.name "github-actions[bot]"
          git config user.email "github-actions[bot]@users.noreply.github.com"

      - name: Determine next version
        id: version
        run: |
          CURRENT=$(git tag --sort=-v:refname | head -1 | sed 's/^v//')
          # Parse major.minor.patch
          IFS='.' read -r MAJOR MINOR PATCH <<< "$CURRENT"
          case "${{ inputs.bump }}" in
            major) MAJOR=$((MAJOR + 1)); MINOR=0; PATCH=0 ;;
            minor) MINOR=$((MINOR + 1)); PATCH=0 ;;
            patch) PATCH=$((PATCH + 1)) ;;
          esac
          NEW_VERSION="${MAJOR}.${MINOR}.${PATCH}"
          echo "version=${NEW_VERSION}" >> $GITHUB_OUTPUT
          echo "tag=v${NEW_VERSION}" >> $GITHUB_OUTPUT

      - name: Bump version strings
        run: |
          VERSION="${{ steps.version.outputs.version }}"
          # carbon-ui/package.json
          jq --arg v "$VERSION" '.version = $v' carbon-ui/package.json > tmp.json
          mv tmp.json carbon-ui/package.json
          # deploy/ixora.sh
          sed -i "s/^SCRIPT_VERSION=.*/SCRIPT_VERSION=\"${VERSION}\"/" deploy/ixora.sh

      - name: Commit and tag
        run: |
          VERSION="${{ steps.version.outputs.version }}"
          TAG="${{ steps.version.outputs.tag }}"
          git add carbon-ui/package.json deploy/ixora.sh
          git commit -m "chore: bump version to ${VERSION}"
          git push origin main
          git tag "$TAG"
          git push origin "$TAG"

      - name: Create GitHub release
        run: |
          TAG="${{ steps.version.outputs.tag }}"
          PREV_TAG=$(git tag --sort=-v:refname | grep -v "^${TAG}$" | head -1)
          gh release create "$TAG" \
            --title "$TAG" \
            --generate-notes \
            --notes-start-tag "$PREV_TAG"
        env:
          GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

**Key design decisions in this pattern:**

1. **`--generate-notes` with `--notes-start-tag`**: Auto-generates a changelog from PR titles/commits between the previous tag and the new one. This replaces the manual bullet-point writing in the current skill.

2. **Release created BEFORE tag push triggers docker-images.yml**: The `gh release create` call creates the release immediately. When `docker-images.yml` fires from the tag push, `publish-manifest` will find the existing release, skip creation, and only upload `versions.json` + `ixora.sh` and append the "Services Changed" section.

3. **`GITHUB_TOKEN` for pushing commits**: The default `GITHUB_TOKEN` can push commits to main. However, the tag push from CI may not trigger `docker-images.yml` when using `GITHUB_TOKEN` -- see Pitfall 2 below.

### Interaction Between release.yml and docker-images.yml

```
release.yml                           docker-images.yml
    |                                       |
    +-- Bump versions, commit, push         |
    |                                       |
    +-- Create + push tag  ─────────────>  triggers on: push tags v*
    |                                       |
    +-- Create release (with changelog)     +-- detect-changes
    |                                       +-- build / retag
    |                                       +-- manifest
    |                                       +-- publish-manifest
    |                                       |     +-- finds existing release
    |                                       |     +-- uploads versions.json
    |                                       |     +-- uploads ixora.sh
    |                                       |     +-- appends "Services Changed"
    DONE                                    DONE
```

### Version Bump Locations

Two files contain version strings that must be bumped in lockstep:

| File | Field | Current Value | Format |
|------|-------|---------------|--------|
| `carbon-ui/package.json` | `"version"` | `"0.0.11"` | No `v` prefix |
| `deploy/ixora.sh` | `SCRIPT_VERSION` | `"0.0.11"` | No `v` prefix, quoted |

[VERIFIED: both files checked, current values match]

### Updated `/ixora-release` Skill

The skill should be updated to do one of two things:

**Option A (preferred): Invoke the workflow**
```bash
gh workflow run release.yml -f bump=patch
# Then poll for completion
gh run list --workflow=release.yml --limit 1 --json status,conclusion
```

**Option B: Mirror the workflow locally**
Same steps as the workflow but run from the developer's machine. This is the current pattern, just updated for selective builds.

Either way, the skill's verification step must be updated:
```bash
# Old verification (just check CI status):
gh run list --workflow=docker-images.yml --limit 1

# New verification (check versions.json asset exists):
gh release view vX.X.X --json assets -q '.assets[].name'
# Expect: versions.json, ixora.sh

# Optionally download and validate versions.json:
gh release download vX.X.X --pattern versions.json --dir /tmp
jq '.images | to_entries[] | "\(.key): changed=\(.value.changed)"' /tmp/versions.json
```

### Anti-Patterns to Avoid

- **Two release creation paths**: Don't have both the skill AND CI create releases independently. One creates, the other appends. The skill (or release.yml) creates first with the changelog; CI appends manifest data.
- **Overwriting release notes**: `publish-manifest` should never overwrite existing release body. It should only append or skip. The current implementation already checks `if ! echo "$EXISTING" | grep -q "versions.json"`.
- **Version bump without commit**: Never push a tag without first committing the version bump. The tag must point to a commit that has the correct version strings.
- **Using `npm version` on the runner**: `npm version` modifies package.json AND creates a git tag. This conflicts with our explicit tag creation. Use `jq` to modify the version field directly.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Semver parsing/bumping | Custom regex parsing of vX.Y.Z strings | Simple arithmetic on split components (`IFS='.' read -r`) | Standard shell pattern, handles edge cases |
| Changelog generation | Manual bullet-point writing | `gh release create --generate-notes --notes-start-tag` | Uses GitHub's API to generate notes from PRs/commits between tags |
| Version string replacement in JSON | Manual `sed` on package.json | `jq --arg v "$VERSION" '.version = $v'` | JSON-aware, won't break formatting |
| Release asset upload | Custom API calls | `gh release upload --clobber` | Handles auth, errors, idempotent with --clobber |
| Waiting for CI completion | Custom polling loop | `gh run watch` or `gh run list --json status` | Built into gh CLI |

## Common Pitfalls

### Pitfall 1: GITHUB_TOKEN Tag Push Won't Trigger Workflows
**What goes wrong:** The `release.yml` workflow pushes a tag using `GITHUB_TOKEN`, but `docker-images.yml` (triggered by `push: tags: v*`) never fires.
**Why it happens:** GitHub deliberately prevents workflows triggered by `GITHUB_TOKEN` from triggering other workflows to avoid infinite loops. [CITED: https://docs.github.com/en/actions/security-for-github-actions/security-guides/automatic-token-authentication#using-the-github_token-in-a-workflow]
**How to avoid:** Two options: (a) Use a Personal Access Token (PAT) or GitHub App installation token instead of `GITHUB_TOKEN` for the git push step. (b) Don't chain workflows -- have `release.yml` do the tag push, and the developer manually triggers `docker-images.yml` via `workflow_dispatch` (defeats the purpose). (c) Merge version bump + build into a single workflow.
**Recommended solution:** Use a fine-grained PAT with `contents: write` scope stored as a repository secret (e.g., `RELEASE_TOKEN`). This is the standard pattern for release automation.
**Warning signs:** `docker-images.yml` shows no runs after `release.yml` completes.

### Pitfall 2: Race Between Release Creation and CI
**What goes wrong:** The skill creates a release with a changelog body, then CI's `publish-manifest` overwrites the body with its machine-generated "Services Changed" text.
**Why it happens:** `gh release edit --notes-file` replaces the entire body.
**How to avoid:** The current `publish-manifest` implementation already checks: `if ! echo "$EXISTING" | grep -q "versions.json"`. This prevents overwriting when changelog already includes versions.json mention. For the new flow, the release body should be constructed as: human changelog (from `--generate-notes`) on top, then CI appends the "Services Changed" section below. CI should use `gh release edit` with a body that INCLUDES the existing body plus the new section.
**Warning signs:** Release notes show only "Services Changed" without the actual changelog.

### Pitfall 3: Version String Mismatch
**What goes wrong:** `carbon-ui/package.json` version doesn't match `deploy/ixora.sh` SCRIPT_VERSION or the git tag.
**Why it happens:** Manual version bumping in two files is error-prone. One file gets updated, the other doesn't.
**How to avoid:** Automate both bumps in the same step. Verify consistency before committing: read both values, compare, fail if mismatch.
**Warning signs:** `ixora status` reports different version than the release tag.

### Pitfall 4: Git Push to Protected Branch
**What goes wrong:** `release.yml` tries to push the version bump commit to `main` but branch protection rules block it.
**Why it happens:** Branch protection requires PR reviews, status checks, or other gates that direct pushes bypass.
**How to avoid:** Check if `main` has branch protection. If yes, the release workflow needs to use a token that bypasses branch protection (admin PAT) or the version bump must go through a PR. For this project, main appears to not have strict branch protection (direct pushes like `chore: bump version to 0.0.11` are visible in history). [VERIFIED: git log shows direct pushes to main]
**Warning signs:** Workflow fails with `remote: error: GH006: Protected branch update failed`.

### Pitfall 5: Skill Creates Release Before CI Has Images
**What goes wrong:** The skill creates the release immediately after pushing the tag. Users see the release and try to upgrade before images are built.
**Why it happens:** CI takes 5-75 minutes depending on what needs building. The release exists but images aren't ready.
**How to avoid:** Either (a) create the release as a draft, then publish after CI completes, or (b) include a note in the release that images are building. For the `workflow_dispatch` approach, the release can be created as draft, then CI's `publish-manifest` can publish it after uploading assets.
**Warning signs:** Users run `ixora upgrade --version vX.X.X` and get `manifest unknown` errors.

## Code Examples

### Semver Bump in Shell

```bash
# Source: standard shell pattern [ASSUMED]
CURRENT=$(git tag --sort=-v:refname | head -1 | sed 's/^v//')
IFS='.' read -r MAJOR MINOR PATCH <<< "$CURRENT"
case "$BUMP_TYPE" in
  major) MAJOR=$((MAJOR + 1)); MINOR=0; PATCH=0 ;;
  minor) MINOR=$((MINOR + 1)); PATCH=0 ;;
  patch) PATCH=$((PATCH + 1)) ;;
esac
NEW_VERSION="${MAJOR}.${MINOR}.${PATCH}"
```

### Version Bump in Both Files

```bash
# Source: derived from current ixora-release skill pattern [VERIFIED: SKILL.md]
VERSION="0.0.12"  # No v prefix

# carbon-ui/package.json -- use jq for JSON safety
jq --arg v "$VERSION" '.version = $v' carbon-ui/package.json > carbon-ui/package.json.tmp
mv carbon-ui/package.json.tmp carbon-ui/package.json

# deploy/ixora.sh -- sed for shell variable
sed -i '' "s/^SCRIPT_VERSION=.*/SCRIPT_VERSION=\"${VERSION}\"/" deploy/ixora.sh
# Note: macOS sed needs -i '' (empty backup extension). On Linux (CI): sed -i
```

### Verify Release Assets After CI

```bash
# Source: gh CLI docs [VERIFIED: gh release view --help]
TAG="v0.0.12"

# Check all expected assets are present
ASSETS=$(gh release view "$TAG" --json assets -q '.assets[].name' | sort)
EXPECTED=$(printf "ixora.sh\nversions.json")

if [ "$ASSETS" = "$EXPECTED" ]; then
  echo "All release assets present"
else
  echo "Missing assets. Found: $ASSETS"
  exit 1
fi

# Validate versions.json content
gh release download "$TAG" --pattern versions.json --dir /tmp --clobber
jq -e '.version and .timestamp and .images' /tmp/versions.json > /dev/null
echo "versions.json is valid"

# Show change summary
jq -r '.images | to_entries[] | "\(.key): changed=\(.value.changed)"' /tmp/versions.json
```

### Workflow Dispatch from CLI

```bash
# Source: gh CLI docs [VERIFIED: gh workflow run --help]
# Trigger release from CLI
gh workflow run release.yml -f bump=patch

# Wait for completion
sleep 5  # Give GitHub time to queue
RUN_ID=$(gh run list --workflow=release.yml --limit 1 --json databaseId -q '.[0].databaseId')
gh run watch "$RUN_ID"
```

## State of the Art

| Old Approach (Current) | New Approach (Phase 2) | Impact |
|-------------------------|------------------------|--------|
| 6-step manual skill (`/ixora-release`) | Single command (`gh workflow run release.yml -f bump=patch`) | Developer time: ~5 min manual -> ~10 sec command |
| Hand-written release notes in skill | `--generate-notes` from GitHub API + CI "Services Changed" | Consistent, accurate changelogs without manual effort |
| Skill doesn't know about selective builds | Verification checks versions.json, confirms changed/re-tagged services | Full visibility into what CI actually did |
| Race condition between skill and CI for release creation | Deterministic: workflow creates release, CI appends manifest | No more conflicting release bodies |
| No version bump automation | `release.yml` handles version bump, commit, tag, push | Eliminates version string mismatch bugs |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `main` branch does not have strict branch protection requiring PR reviews | Pitfall 4 | If protected, release.yml cannot push version bump commits directly; would need PAT with bypass or PR-based flow |
| A2 | A fine-grained PAT or GitHub App token can be created for the release workflow to enable tag-push-triggered builds | Pitfall 1 | If no PAT is available, must use alternative chaining approach (single combined workflow) |
| A3 | `--generate-notes` produces adequate release notes quality for this project | Architecture Patterns | If notes quality is insufficient, may need to keep manual changelog writing in the skill |
| A4 | `npm version` is available on `ubuntu-latest` runners | Standard Stack | If not available, `jq` approach is the fallback (already recommended) |
| A5 | `sed -i` on Linux runners doesn't need the `''` backup extension that macOS requires | Code Examples | Minor -- if wrong, just remove the empty string arg |

## Open Questions

1. **PAT or GitHub App for workflow chaining?**
   - What we know: `GITHUB_TOKEN` pushes won't trigger downstream workflows. A PAT or GitHub App installation token is needed.
   - What's unclear: Does the project have a PAT available? Is a GitHub App set up?
   - Recommendation: Create a fine-grained PAT with `contents: write` scope, stored as `RELEASE_TOKEN` repository secret. This is simpler than setting up a GitHub App and sufficient for the use case. **Alternative: combine release + build into a single workflow to avoid the chaining problem entirely.**

2. **Release notes quality with `--generate-notes`**
   - What we know: Current releases have high-quality, hand-written changelogs (e.g., v0.0.11's detailed feature descriptions). `--generate-notes` produces PR-title-based lists.
   - What's unclear: Is PR-title-based changelog acceptable, or does the team want to keep hand-written notes?
   - Recommendation: Start with `--generate-notes` for convenience. If quality is insufficient, the skill can accept a `--notes` input that gets prepended to generated notes.

3. **Should release.yml also wait for docker-images.yml to complete?**
   - What we know: Currently the skill tells the developer to verify CI. Automated release doesn't have a human to check.
   - What's unclear: Should `release.yml` poll for `docker-images.yml` completion? This could take 5-75 minutes.
   - Recommendation: Don't wait. The release is created as "latest" immediately. `docker-images.yml` runs independently and uploads assets when done. Users who upgrade immediately will pull images that are still building -- but this is the current behavior too.

4. **Trigger strategy for REL-02: which approach?**
   - What we know: ROADMAP.md lists three options: (a) every merge, (b) label-based, (c) manual workflow_dispatch.
   - What's unclear: User preference hasn't been confirmed.
   - Recommendation: `workflow_dispatch` with version bump input. It satisfies REL-03 (single command) without the risks of fully automatic releases. The skill wraps this for even simpler invocation.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| `gh` CLI | Release creation, asset upload | Yes (runners + local) | 2.x | -- |
| `git` | Tag management, version bump commits | Yes (runners + local) | 2.x | -- |
| `jq` | JSON manipulation for package.json, versions.json | Yes (runners) | 1.6+ | -- |
| `sed` | ixora.sh version replacement | Yes (runners + local) | POSIX | -- |
| Fine-grained PAT or GitHub App token | Workflow chaining (tag push triggers docker-images.yml) | Unknown | -- | Combine into single workflow |

**Missing dependencies with no fallback:**
- None that block execution. All tools are pre-installed on GitHub-hosted runners and available locally.

**Missing dependencies with fallback:**
- PAT/GitHub App token: If unavailable, the version bump + tag push can be done in a combined workflow with docker-images.yml, or the skill can do the tag push locally (current behavior).

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | N/A |
| V3 Session Management | no | N/A |
| V4 Access Control | yes | GITHUB_TOKEN scoped permissions per job; PAT restricted to contents:write |
| V5 Input Validation | yes | Validate `bump` input is one of patch/minor/major |
| V6 Cryptography | no | N/A |

### Known Threat Patterns for Release Automation

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| PAT leaked in workflow logs | Information Disclosure | Use `${{ secrets.RELEASE_TOKEN }}`, never echo tokens, GitHub auto-masks known secrets |
| Unauthorized release creation | Elevation of Privilege | `workflow_dispatch` requires write access to the repository; GitHub enforces this |
| Version tag hijacking | Tampering | `--verify-tag` on release creation; signed tags if available |
| Malicious version bump in PR | Tampering | Branch protection on main; CI validation before merge |

## Sources

### Primary (HIGH confidence)
- [Current docker-images.yml workflow](/.github/workflows/docker-images.yml) -- examined in full, Phase 1 build pipeline
- [Current /ixora-release SKILL.md](/.claude/skills/ixora-release/SKILL.md) -- existing release procedure
- [gh release create --help](https://cli.github.com/manual/gh_release_create) -- verified flags: `--generate-notes`, `--notes-start-tag`, `--verify-tag`, `--draft`
- [GitHub Docs: Automatic token authentication](https://docs.github.com/en/actions/security-for-github-actions/security-guides/automatic-token-authentication#using-the-github_token-in-a-workflow) -- GITHUB_TOKEN limitations for triggering workflows
- [Phase 1 research and summaries](/.planning/phases/01-selective-ci-builds-versioning/) -- selective build pipeline architecture
- Git tag history and release history -- verified version patterns (`v0.0.1` through `v0.0.11`)

### Secondary (MEDIUM confidence)
- [GitHub Docs: Automatically generated release notes](https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes) -- `--generate-notes` behavior
- [GitHub Actions: workflow_dispatch event](https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows#workflow_dispatch) -- input types, triggering from CLI

### Tertiary (LOW confidence)
- [Web search results on release automation patterns](https://www.thisdot.co/blog/tag-and-release-your-project-with-github-actions-workflows) -- general patterns, verified against official docs

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH -- all tools already in use in this project; versions verified against current workflow and gh CLI help
- Architecture: HIGH -- based on deep analysis of existing workflow, skill, release history, and Git history
- Pitfalls: HIGH -- Pitfall 1 (GITHUB_TOKEN limitation) is well-documented by GitHub; others derived from existing code analysis
- Open questions: MEDIUM -- REL-02 trigger strategy and PAT availability need user confirmation

**Research date:** 2026-04-11
**Valid until:** 2026-05-11 (stable domain; gh CLI and GitHub Actions patterns change infrequently)
