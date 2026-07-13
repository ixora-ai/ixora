---
name: release-ixora-cli
description: Create a versioned release of the `@ibm/ixora` CLI (the ixora-cli repo at ibmi-agi/ixora-cli). Use when the user asks to release ixora-cli, cut an ixora cli release, bump ixora cli version, ship a new ixora cli, publish ixora cli to npm, or tag ixora cli. Bumps package.json (single source of truth — constants.ts reads it dynamically), runs the build/test/typecheck gates, commits, tags, pushes. The publish.yml workflow then auto-publishes to npm AND auto-cuts the GitHub release. Distinct from the `ixora-release` skill, which releases the Ixora platform (this repo).
---

# Release `@ibm/ixora` (ixora-cli)

## Prerequisites

- `gh` CLI authenticated (`gh auth status`)
- Local checkout of `ibmi-agi/ixora-cli`. Default path: `~/Documents/IBM/sandbox/ai/ibmi-agi/ixora-cli/`. If absent, ask the user where it lives and `cd` there.
- On `main` branch with clean working tree
- `main` up to date with `origin/main`

## Workflow

### 1. Switch to the ixora-cli repo

```bash
cd ~/Documents/IBM/sandbox/ai/ibmi-agi/ixora-cli
git checkout main
git pull origin main
git status      # must be clean
```

If `git status` is dirty, stop and ask the user to commit or stash.

### 2. Pick the target version

Parse the user's argument (e.g. `0.4.0`). If absent:

```bash
node -p "require('./package.json').version"   # current version
```

Then ask the user what the new version should be. Convention: `0.X.Y` — patch (`0.X.Y+1`) for fixes, minor (`0.X+1.0`) for features, major (reserved).

### 3. Bump the version

`package.json` is the single source of truth — `src/lib/constants.ts` reads it dynamically via `readCliVersion()`, and the tests (`tests/lib/constants.test.ts`, `tests/commands/version.test.ts`) assert against `pkg.version` from the file. No other source edits needed.

```bash
npm version <version> --no-git-tag-version
```

This updates `package.json` and `package-lock.json` atomically. Do NOT let `npm version` create the tag — step 5 tags explicitly so the tag points at the bump commit.

### 4. Verify gates

All three must exit 0:

```bash
npx tsc --noEmit
npm test
npm run build
```

If any fail, stop and surface the failure. Do not bypass with `--skip` / `--force` flags. If a test was asserting the old shape and needs updating, that's a separate change — pause the release.

### 5. Commit + tag + push

```bash
git add package.json package-lock.json
git commit -m "chore: bump version to <version>"
git tag v<version>
git push origin main
git push origin v<version>
```

### 6. Watch publish.yml

The tag push triggers `publish.yml`, which (a) publishes to npm and then (b) auto-cuts the GitHub release with `--generate-notes`. One run, two artifacts.

```bash
sleep 5
RUN_ID=$(gh run list --workflow=publish.yml --limit 1 --json databaseId -q '.[0].databaseId')
gh run watch "$RUN_ID"
```

If the workflow fails:

```bash
gh run view "$RUN_ID" --log-failed
```

A failed `npm publish` step skips the release-creation step — no orphan GitHub release for a non-published version.

### 7. Verify

```bash
# npm registry has the new version
npm view @ibm/ixora version

# GitHub release exists with auto-generated notes
gh release view v<version> --json url,tagName,name,body
```

### 8. Report

Print:
- Version number + tag (`v<version>`)
- Bump commit SHA
- npm registry version (confirm matches the bump)
- GitHub release URL
- One-line note: if the user wants richer release-note narrative, they can edit the GitHub release in the UI — the workflow seeds it with auto-generated notes from PRs since the previous tag.

## Notes

- **Don't edit `src/lib/constants.ts` or the version test files** — they read `pkg.version` dynamically at runtime/test time. Bumping `package.json` propagates everywhere automatically.
- **The publish workflow triggers only on tag push** (the `release: created` trigger was removed in commit `f992bf9` to fix a dual-trigger race). One run per release, no race.
- **`gh release create` is NOT a manual step** — the workflow's "Cut GitHub release" step runs `gh release create <tag> --target <sha> --title <tag> --generate-notes` after a successful `npm publish`.
- **Idempotency**: if a release already exists for the tag (e.g. the workflow ran twice or the user manually created one), the workflow's `gh release create` will exit non-zero and the run will fail — surfacing the conflict rather than silently double-creating.
- **Distinct from `ixora-release`**: this skill releases the npm package `@ibm/ixora` from `ibmi-agi/ixora-cli`. The `ixora-release` skill releases the platform from this (Ixora) repo, which uses a different workflow (`release.yml` + `docker-images.yml`).
- **npm auth** is the `NPM_TOKEN` repo secret; rotate it with `gh secret set NPM_TOKEN`.
- **CI lockfile workaround**: publish workflows use `rm -f package-lock.json && npm install --no-audit --no-fund` instead of `npm ci` (npm/cli#4828 — macOS lockfiles omit the Linux rollup binaries).
