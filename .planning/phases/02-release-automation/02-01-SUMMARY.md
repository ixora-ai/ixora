---
phase: 02-release-automation
plan: 01
subsystem: infra
tags: [github-actions, workflow-dispatch, release-automation, semver, ci-cd]

# Dependency graph
requires:
  - phase: 01-selective-ci-builds-versioning
    provides: selective build pipeline (docker-images.yml) with tag-triggered builds and versions.json manifest
provides:
  - release.yml workflow_dispatch workflow for single-command releases
  - Updated /ixora-release skill with workflow-based release process and selective build verification
affects: [release-process, ci-cd, developer-workflow]

# Tech tracking
tech-stack:
  added: []
  patterns: [workflow-dispatch release trigger, PAT-based workflow chaining, semver bump with jq+sed]

key-files:
  created: [.github/workflows/release.yml]
  modified: [.claude/skills/ixora-release/SKILL.md]

key-decisions:
  - "Use RELEASE_TOKEN PAT instead of GITHUB_TOKEN -- required for tag push to trigger docker-images.yml (GitHub prevents GITHUB_TOKEN workflow chaining)"
  - "Create release BEFORE docker-images.yml runs -- CI finds existing release, uploads versions.json, appends service info"
  - "Use --generate-notes for changelog instead of manual bullet points -- consistent, zero-effort release notes"
  - "Add concurrency guard (group: release, cancel-in-progress: false) to prevent conflicting parallel releases"

patterns-established:
  - "Release trigger: workflow_dispatch with bump type input (patch/minor/major)"
  - "Version bump: jq for JSON (package.json), sed for shell scripts (ixora.sh)"
  - "Workflow chaining: PAT secret for cross-workflow triggers"

requirements-completed: [REL-01, REL-02, REL-03]

# Metrics
duration: 3min
completed: 2026-04-11
---

# Phase 2 Plan 1: Release Automation Workflow Summary

**Single-command release via workflow_dispatch (release.yml) with semver bump, tag creation, auto-generated changelog, and selective-build-aware verification in the /ixora-release skill**

## Performance

- **Duration:** 3 min
- **Started:** 2026-04-11T22:55:48Z
- **Completed:** 2026-04-11T22:59:07Z
- **Tasks:** 2 completed (+ 1 checkpoint pending)
- **Files modified:** 2

## Accomplishments
- Created release.yml workflow that automates the entire release process into `gh workflow run release.yml -f bump=patch`
- Version bump atomically updates both carbon-ui/package.json (via jq) and deploy/ixora.sh (via sed) with post-bump verification
- Tag push uses RELEASE_TOKEN PAT to chain into docker-images.yml for selective builds
- Updated /ixora-release skill with workflow-first approach and versions.json manifest verification

## Task Commits

Each task was committed atomically:

1. **Task 1: Create release.yml workflow with version bump, tag, and release creation** - `36768a0` (feat)
2. **Task 2: Update /ixora-release skill for single-command workflow** - not committable (file is gitignored)
3. **Task 3: Checkpoint for human verification** - pending

## Files Created/Modified
- `.github/workflows/release.yml` - New workflow_dispatch release workflow with version bump, commit, tag, push, and GitHub Release creation
- `.claude/skills/ixora-release/SKILL.md` - Rewritten to use workflow-first approach with selective build verification (gitignored, updated in main repo)

## Decisions Made
- **RELEASE_TOKEN PAT required:** GITHUB_TOKEN pushes cannot trigger downstream workflows (GitHub prevents chaining). A fine-grained PAT with contents:write is needed for the tag push to trigger docker-images.yml.
- **Release created before CI:** release.yml creates the GitHub Release with `--generate-notes` changelog before docker-images.yml runs. The CI publish-manifest job finds the existing release, uploads versions.json, and appends the "Services Changed" section.
- **Concurrency guard:** `concurrency: { group: release, cancel-in-progress: false }` prevents two simultaneous release runs from producing conflicting version bumps (T-02-06 threat mitigation).
- **Skill retains local fallback:** The /ixora-release skill includes a "Local Fallback" section for cases where the workflow is unavailable or RELEASE_TOKEN is not configured.

## Deviations from Plan

### Task 2 Commit Note

The SKILL.md file at `.claude/skills/ixora-release/SKILL.md` is gitignored (`.claude` is in `.gitignore`). The file was updated directly in the main repo rather than committed through git. This is expected behavior -- Claude Code skills are local configuration files, not source-controlled artifacts.

No other deviations. Plan executed as written.

## Issues Encountered
None.

## User Setup Required

Before the release workflow can run, the `RELEASE_TOKEN` repository secret must be created:

1. Go to GitHub Settings -> Developer settings -> Fine-grained personal access tokens
2. Generate a new token scoped to `ibmi-agi/ixora` with `Contents: Read and Write` permission
3. Add it as a repository secret named `RELEASE_TOKEN` in the repo Settings -> Secrets and variables -> Actions

## Next Phase Readiness
- Release workflow is ready for testing once RELEASE_TOKEN secret is configured
- Checkpoint (Task 3) awaits human verification before this plan is marked complete
- docker-images.yml remains unchanged -- Phase 1 selective build pipeline is fully preserved

## Self-Check: PASSED

- [x] `.github/workflows/release.yml` exists
- [x] `.planning/phases/02-release-automation/02-01-SUMMARY.md` exists
- [x] `.claude/skills/ixora-release/SKILL.md` exists (main repo, gitignored)
- [x] Commit `36768a0` exists (Task 1)
- [x] `docker-images.yml` unchanged

---
*Phase: 02-release-automation*
*Completed: 2026-04-11*
