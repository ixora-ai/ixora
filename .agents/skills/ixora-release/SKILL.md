---
name: ixora-release
description: Cut a versioned release of the Ixora platform (the ixora-ai/ixora repo) by dispatching its release.yml workflow, then follow the image build and check the versions.json manifest. Use when the user asks to cut, tag, publish or ship an Ixora release, bump the platform version, or find out why a release has no images or no versions.json. For the ixora CLI (@ibm/ixora on npm), use release-ixora-cli.
metadata:
  internal: true
---

# Ixora release

A release is two workflows. Read `.github/workflows/release.yml` and `docker-images.yml` when a detail matters; both are short.

1. `release.yml` (manual dispatch) takes the latest `vX.Y.Z` tag, bumps it, pushes the new tag from `main`, creates the GitHub release with generated notes, and dispatches `docker-images.yml` on the tag.
2. `docker-images.yml` rebuilds only the images whose paths changed since the previous tag (`ixora-api`, `ixora-ui`, `ixora-db`), re-tags the unchanged ones, and uploads `versions.json` to the release. It also uploads the release assets `compose.yaml` (with the new tag filled in), `install.sh`, `install.ps1`, `setup.md`, `example.env`, and `SHA256SUMS`, which the install scripts check their downloads against. It never moves the `latest` image tag: `latest` stays at the last preview release, `v0.0.42`, and each release's `compose.yaml` pins its own tag.

## Before dispatching

A finished release reaches users: the install and upgrade docs download its `compose.yaml` and `example.env` (`gh release download <tag> -p compose.yaml -p example.env`), which name the new image tag. Get the user's go-ahead before dispatching, and give them what they need to decide:

- The commits on `main` since the last release.
- The latest `tests.yml` result on `main`.
- The bump. Take it from the user; if they did not give one, propose one. Preview releases were patches (`v0.0.1` to `v0.0.42`); `v1.0.0` is `bump=major` from `v0.0.42`. Within a major, use `patch` for fixes and `minor` for features. A new major is only for a break in the AgentOS API that the CLI calls, because each CLI major is built for servers of its own major and warns on any other.
- Whether `main` changes the AgentOS API that the released CLI calls. If it does, the CLI has to be released in step (release-ixora-cli); tell the user.

```bash
LAST=$(gh release view --json tagName -q .tagName)
gh api "repos/ixora-ai/ixora/compare/$LAST...main" -q '.commits[].commit.message | split("\n")[0]'
gh run list --workflow=tests.yml --branch main --limit 1
```

For a major release, the images go first and the CLI second. The CLI's version gate warns on a server of another major and refuses sign-in to a pre-v1 one, so publish the images and release assets first, then the CLI. Publish the CLI on the npm `next` dist-tag, rehearse an install against the new images, and move npm `latest` only when the user says the release is live.

## Release

```bash
gh workflow run release.yml -f bump=patch        # or minor, major
gh run list --workflow=release.yml --limit 1 --json databaseId,status,createdAt
gh run watch <release-run-id> --exit-status

TAG=$(gh release view --json tagName -q .tagName)
gh run list --workflow=docker-images.yml --branch "$TAG" --limit 1 --json databaseId,status
gh run watch <build-run-id> --exit-status
```

`gh workflow run` prints no run ID. Check that the run you watch was created after the dispatch.

## Verify and report

```bash
gh release download "$TAG" -p versions.json -O - \
  | jq -r '.images | to_entries[] | "\(.key): \(if .value.changed then "rebuilt" else "re-tagged" end)"'
```

Check the release assets. The first command must list `compose.yaml`, `example.env`, `install.sh`, `install.ps1`, `setup.md`, `SHA256SUMS` and `versions.json`. The second must show the `api` and `ui` images as `${IXORA_VERSION:-<the tag>}`, with no `__IXORA_VERSION__` left:

```bash
gh release view "$TAG" --json assets -q '.assets[].name'
gh release download "$TAG" -p compose.yaml -O - | grep 'image: ghcr.io'
```

Check that each image exists under the tag. Each line must print `ok`:

```bash
for img in ixora-api ixora-ui ixora-db; do
  docker manifest inspect "ghcr.io/ixora-ai/$img:$TAG" > /dev/null && echo "$img ok"
done
```

Report the release URL (`gh release view "$TAG" --json url -q .url`), which images were rebuilt and which were re-tagged, and that `versions.json`, `compose.yaml`, `example.env`, `install.sh`, `install.ps1`, `setup.md` and `SHA256SUMS` are attached.

## Recovering a failed run

| Failure | Recovery |
|---|---|
| `release.yml` failed before `Tag release` | Nothing was published. Fix the cause and dispatch again. |
| `release.yml` failed after the tag was pushed | Do not re-run or re-dispatch it: it would compute and push the next version. `gh release view` still shows the previous release, so take the new tag from `git fetch --tags && git tag --sort=-v:refname \| head -1`. With the user's go-ahead, finish the remaining steps by hand: `gh release create "$TAG" --title "$TAG" --generate-notes --notes-start-tag "$LAST"`, then `gh workflow run docker-images.yml --ref "$TAG"`. |
| `docker-images.yml` failed | `gh run rerun <build-run-id> --failed`. It reruns on the same tag. |

Never delete or move a published tag. Releases go through `release.yml`; if it cannot run at all, stop and tell the user.

## Gotchas

- No file carries the version. The git tag is the only version source; nothing in the repo is bumped or committed.
- `docker-images.yml` runs as a `workflow_dispatch` event on the tag, not as a tag push (a tag pushed with `GITHUB_TOKEN` triggers no workflows). Filter runs with `--branch "$TAG"`; `--event push` finds nothing.
- Local tags go stale. `git tag` without a fetch shows the previous release; read the tag from `gh release view`.
- A change under `.github/workflows/`, any `Dockerfile*`, or `compose.yaml` since the previous tag rebuilds all three images.
- One failed platform build (amd64, arm64 or ppc64le) skips the manifest, re-tag and `versions.json` jobs. The release then exists without a full set of `:<tag>` images until the failed jobs are re-run.
- `gh workflow run release.yml --ref <branch>` would tag that branch. Dispatch without `--ref` so the tag lands on `main`.
