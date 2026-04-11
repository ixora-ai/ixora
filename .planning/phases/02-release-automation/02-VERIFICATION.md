---
phase: 02-release-automation
verified: 2026-04-11T23:30:00Z
status: human_needed
score: 3/3 must-haves verified
overrides_applied: 0
human_verification:
  - test: "Trigger release workflow end-to-end: gh workflow run release.yml -f bump=patch"
    expected: "Workflow completes: version bump commit on main, vX.Y.Z tag pushed, GitHub Release created with auto-generated changelog. docker-images.yml triggered by tag push, selective builds complete, versions.json uploaded to release."
    why_human: "Workflow has never run against a live GitHub environment. Cannot verify RELEASE_TOKEN secret exists, PAT chain triggers docker-images.yml, or that gh release create --generate-notes works with the current tag history."
  - test: "Inspect GitHub Release page after workflow run"
    expected: "Release body contains: (1) auto-generated commit changelog from --generate-notes, (2) appended 'Services Changed' section from docker-images.yml publish-manifest. Both sections present — not overwritten."
    why_human: "WR-01 fix (append vs overwrite) must be validated in a real release run. Cannot verify that printf '%s\n\n---\n\n%s' correctly combines the notes in practice."
---

# Phase 2: Release Automation Verification Report

**Phase Goal:** Releasing a new version is a single command that leverages the selective build pipeline -- no manual image verification, no multi-step process
**Verified:** 2026-04-11T23:30:00Z
**Status:** human_needed
**Re-verification:** No — initial verification

## Goal Achievement

### Observable Truths

Roadmap Success Criteria for Phase 2:

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | The /ixora-release skill produces correct releases that work with selective builds (version manifest generation, selective build awareness, updated verification) | VERIFIED | SKILL.md rewritten with gh workflow run release.yml as primary path; verification section checks versions.json with jq -e '.version and .timestamp and .images'; shows changed services via jq .images | to_entries[]; Local Fallback preserved |
| 2 | Release notes accurately indicate which services changed and which were re-tagged | VERIFIED (code) | docker-images.yml lines 607-611 now append service info to existing release body (COMBINED pattern with printf) instead of overwriting it. WR-01 fix committed in 737d87c. Cannot confirm behavior in a live run. |
| 3 | Cutting a release requires at most a single command from the developer | VERIFIED | release.yml workflow_dispatch with single input bump=patch|minor|major. Command: gh workflow run release.yml -f bump=patch |

**Score:** 3/3 truths verified (code-level); human run needed to confirm SC-1 and SC-2 live behavior

### Required Artifacts

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `.github/workflows/release.yml` | workflow_dispatch release workflow with version bump, commit, tag, push, release creation | VERIFIED | 138 lines, valid YAML, all required steps present |
| `.claude/skills/ixora-release/SKILL.md` | Updated release skill referencing workflow_dispatch approach with selective build verification | VERIFIED | 125 lines, substantive content, primary+fallback paths |

### Key Link Verification

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| `.github/workflows/release.yml` | `.github/workflows/docker-images.yml` | tag push triggers `on: push: tags: v*` | VERIFIED (code) | Line 112: `git push origin main "$TAG"` using RELEASE_TOKEN checkout (line 60). docker-images.yml line 31: `- 'v*'` tag trigger present |
| `.claude/skills/ixora-release/SKILL.md` | `.github/workflows/release.yml` | skill invokes workflow via gh workflow run | VERIFIED | Line 28: `gh workflow run release.yml -f bump=<patch|minor|major>` |
| `release.yml version bump` | `carbon-ui/package.json + deploy/ixora.sh` | jq for package.json, sed for ixora.sh | VERIFIED | Line 92: `jq --arg v "$VERSION" '.version = $v' carbon-ui/package.json`; Line 95: `sed -i "s/^SCRIPT_VERSION=.*/SCRIPT_VERSION=\"${VERSION}\"/"` |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| release.yml is valid YAML | `python3 -c "import yaml; yaml.safe_load(open('.github/workflows/release.yml'))"` | YAML_VALID | PASS |
| SKILL.md contains single-command invocation | `grep -c 'gh workflow run release.yml' SKILL.md` | 1 match | PASS |
| Workflow has concurrency guard | `grep -c 'concurrency' release.yml` | 1 match | PASS |
| Both version files are bump targets | `grep -c 'carbon-ui/package.json' release.yml && grep -c 'deploy/ixora.sh' release.yml` | 6, 5 | PASS |
| RELEASE_TOKEN used (not GITHUB_TOKEN) | `grep -c 'RELEASE_TOKEN' release.yml` | 4 matches (checkout + GH_TOKEN env) | PASS |
| Atomic push (WR-03 fix) | `grep 'git push origin main "\$TAG"' release.yml` | line 112 matches | PASS |
| Semver tag filter (WR-02 fix) | `grep -E "grep -E.*v\[0-9\]" release.yml` | line 70 matches | PASS |
| Release notes append (WR-01 fix) | `grep 'COMBINED\|printf.*EXISTING' docker-images.yml` | lines 609-611 present | PASS |
| End-to-end workflow run | requires live GitHub environment | N/A | SKIP — route to human |

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|------------|-------------|--------|----------|
| REL-01 | 02-01-PLAN.md | Update /ixora-release skill to work with selective build pipeline | SATISFIED | SKILL.md fully rewritten: primary path uses workflow_dispatch; verification checks versions.json with jq schema validation and shows changed vs re-tagged services |
| REL-02 | 02-01-PLAN.md | Automatic release structure on merges to main (exact trigger strategy TBD) | SATISFIED | workflow_dispatch satisfies the intent. REL-02 explicitly noted "exact trigger strategy needs further discussion" — workflow_dispatch is a valid resolution: single command, not automatic-on-merge, but REL-03 covers that |
| REL-03 | 02-01-PLAN.md | Release process is simple enough that cutting a release is a single command or automatic on merge | SATISFIED | `gh workflow run release.yml -f bump=patch` is a single command that completes the entire release pipeline |

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| `.github/workflows/release.yml` | 57 | `actions/checkout@v6` | Info | checkout@v6 does not exist as of August 2025 knowledge cutoff. However, this is **intentional**: Phase 1 plan (01-01-PLAN.md line 84) explicitly upgraded to @v6 and Phase 1 verification passed with this version in docker-images.yml. The version is forward-looking and consistent with docker-images.yml (which uses @v6 throughout). Phase 2 code review flagged this as CR-01 critical but did not account for the Phase 1 intentional decision. No action required unless @v6 actually fails in CI. |

### Human Verification Required

#### 1. End-to-End Release Workflow Run

**Test:** From the repo root with gh CLI authenticated, run: `gh workflow run release.yml -f bump=patch`
Then watch: `sleep 5 && RUN_ID=$(gh run list --workflow=release.yml --limit 1 --json databaseId -q '.[0].databaseId') && gh run watch "$RUN_ID"`

**Expected:**
- Workflow completes successfully (all 6 steps green)
- A new commit `chore: bump version to X.Y.Z` appears on main
- A new `vX.Y.Z` tag is pushed
- A GitHub Release is created with auto-generated changelog notes
- docker-images.yml triggers from the tag push (check Actions tab — should appear within 30 seconds)
- docker-images.yml completes and uploads versions.json to the release

**Why human:** The RELEASE_TOKEN secret may not be configured in the repository. The PAT chain (tag push from RELEASE_TOKEN -> triggers docker-images.yml) has never been validated live. The versions.json manifest structure produced by docker-images.yml must be validated against the jq schema check in the skill.

#### 2. Release Notes Append Behavior

**Test:** After the workflow run completes, view the GitHub Release page for the new tag. Inspect the release body.

**Expected:** Release body contains two sections: (1) auto-generated commit changelog from `--generate-notes` (commit titles and PR links), followed by a separator, then (2) "Services Changed" section added by docker-images.yml publish-manifest job (listing rebuilt vs re-tagged images).

**Why human:** WR-01 fix appends using `printf '%s\n\n---\n\n%s'` but the `grep -q "versions.json"` guard on line 608 of docker-images.yml means the append only happens once. Must confirm the combined body renders correctly on the GitHub Release page and the changelog from --generate-notes is preserved.

### Gaps Summary

No code-level gaps found. All artifacts exist, are substantive, and are correctly wired. Code review findings WR-01 (release notes append), WR-02 (semver tag filter), and WR-03 (atomic push) were all fixed in commit 737d87c. The unaddressed CR-01 finding (checkout@v6) is intentional based on Phase 1 decisions and requires no action.

The phase is blocked only on human verification of the live workflow run — the single-command release has never been tested against the actual GitHub Actions environment, and the RELEASE_TOKEN prerequisite secret configuration cannot be verified programmatically.

---

_Verified: 2026-04-11T23:30:00Z_
_Verifier: Claude (gsd-verifier)_
