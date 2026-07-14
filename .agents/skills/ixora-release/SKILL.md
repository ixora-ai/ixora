---
name: ixora-release
description: Create a versioned release of the Ixora project. Use when the user asks to cut a release, tag a version, publish a release, bump the version, or ship a new version of Ixora. Triggers the release.yml workflow which handles version bumping, tagging, and release creation automatically. Verifies selective build completion and versions.json manifest.
---

# Ixora Release

## Prerequisites

- `gh` CLI authenticated (`gh auth status`)
- On `main` branch with clean working tree (for local fallback only)
- On a repo with `release.yml` and `docker-images.yml` workflows

## Workflow

### 1. Determine bump type

Ask the user what kind of release:
- `patch` (default): Bug fixes, minor changes (v0.0.X)
- `minor`: New features (v0.X.0)
- `major`: Breaking changes (vX.0.0)

If not specified, default to `patch`.

### 2. Trigger release workflow

```bash
gh workflow run release.yml -f bump=<patch|minor|major>
```

### 3. Wait for release workflow

```bash
# Wait a few seconds for GitHub to queue the run
sleep 5
RUN_ID=$(gh run list --workflow=release.yml --limit 1 --json databaseId -q '.[0].databaseId')
gh run watch "$RUN_ID"
```

If the release workflow fails, check the logs:
```bash
gh run view "$RUN_ID" --log-failed
```

### 4. Wait for docker-images.yml

The tag push from release.yml triggers docker-images.yml. Wait for it:

```bash
# Get the tag that was just created
TAG=$(git tag --sort=-v:refname | head -1)
# Find the docker-images.yml run triggered by this tag
sleep 10
BUILD_RUN_ID=$(gh run list --workflow=docker-images.yml --limit 1 --json databaseId -q '.[0].databaseId')
gh run watch "$BUILD_RUN_ID"
```

### 5. Verify release

```bash
TAG=$(git tag --sort=-v:refname | head -1)

# Check release exists with assets
gh release view "$TAG" --json assets -q '.assets[].name'
# Expected: versions.json

# Validate versions.json content
gh release download "$TAG" --pattern versions.json --dir /tmp --clobber
jq -e '.version and .timestamp and .images' /tmp/versions.json > /dev/null && echo "versions.json schema: VALID"

# Show which services changed
jq -r '.images | to_entries[] | "\(.key): changed=\(.value.changed)"' /tmp/versions.json
```

### 6. Report

Print:
- Release URL: `https://github.com/ibmi-agi/ixora/releases/tag/<TAG>`
- Which services were rebuilt vs re-tagged (from versions.json)
- Confirm versions.json release asset is present

## Local Fallback

Use only if release.yml workflow is unavailable or RELEASE_TOKEN is not configured.

### 1. Determine version

```bash
PREV_TAG=$(git tag --sort=-v:refname | head -1)
git log ${PREV_TAG}..HEAD --oneline
```

Versioning: `v0.0.X` (patch) for most releases. Bump minor (`v0.X.0`) for feature milestones.

### 2. Bump version strings

Update version (without `v` prefix) in:
- `carbon-ui/package.json` -- `"version"` field (use `jq`)
- `deploy/ixora.sh` -- `SCRIPT_VERSION` variable (use `sed`)

```bash
VERSION="X.X.X"  # No v prefix
jq --arg v "$VERSION" '.version = $v' carbon-ui/package.json > carbon-ui/package.json.tmp && mv carbon-ui/package.json.tmp carbon-ui/package.json
sed -i '' "s/^SCRIPT_VERSION=.*/SCRIPT_VERSION=\"${VERSION}\"/" deploy/ixora.sh
git add carbon-ui/package.json deploy/ixora.sh
git commit -m "chore: bump version to ${VERSION}"
git push origin main
```

### 3. Tag and push

```bash
git tag v${VERSION}
git push origin v${VERSION}
```

### 4. Create GitHub release

```bash
gh release create v${VERSION} --title "v${VERSION}" --generate-notes --notes-start-tag ${PREV_TAG}
```

### 5. Verify

Same as primary workflow step 5.
