---
title: Agent Delivery Strategy Decisions
date: 2026-04-11
context: Exploration of how to decouple agent code delivery from full container rebuilds
---

# Agent Delivery Strategy

## Problem

Every change to agent code (`agents/`, `teams/`, `workflows/`) requires rebuilding and releasing the entire container stack. Internal testers and clients must pull full images even for a one-line agent fix. The infra layer (auth, UI, MCP server, AgentOS API framework) changes infrequently — the agent layer is the fast-moving part.

## Three Deployment Channels

1. **Internal developers** — Docker Compose locally
2. **Internal testers** — Railway deployments
3. **Clients** — via `ixora` CLI (ixora-cli repo)

## Options Evaluated

### Python Package (`ixora-agents`)
- **Pros:** Automatic dependency resolution, built-in versioning/rollback, air-gapped support via `.whl` files, clean `pip install --upgrade` UX
- **Cons:** Requires package registry (GHCR PyPI or private server), new infrastructure to maintain, private distribution adds auth complexity (`pip.conf`, `--extra-index-url`)
- **Hybrid variant:** Publish to registry + attach `.whl` to GitHub Releases — best of both but more moving parts

### GitHub Release Tarball
- **Pros:** Dead simple — `tar czf` + `gh release create`. Simple auth via existing GitHub tokens
- **Cons:** No dependency resolution (need separate `requirements.txt`), stale file cleanup on update, manual version tracking, no rollback mechanism

### Container Rebuild with Selective Builds (CHOSEN)
- **Pros:** Pipeline already exists, zero new infrastructure, simple mental model, clients already understand containers, `ixora upgrade` already works
- **Cons:** Image pull on every release (mitigated by Docker layer caching — agent-only changes touch small top layers)

## Decision: Container Rebuild + Umbrella Versioning (Strategy 2)

**Rationale:** The overhead of rebuilding containers is low when CI only builds what changed. No new delivery infrastructure needed. The existing pipeline and CLI work as-is.

### How It Works

- One project version (e.g., `v0.6.0`) for all images
- CI uses `dorny/paths-filter` to detect which services changed:
  - `app/`, `agents/`, `teams/`, `workflows/`, `Dockerfile` → rebuild `agentos-api`
  - `carbon-ui/` → rebuild `carbon-ui`
  - `Dockerfile.mcp-tools`, `tools/` → rebuild `ibmi-mcp-server`
- Unchanged images get re-tagged: `docker buildx imagetools create --tag image:v0.6.0 image:v0.5.0` (seconds, zero compute)
- ~70% CI time savings on typical agent-only releases

### Why Not Independent Semver (Strategy 1)

- Overkill for 3 images with a small team
- Three version numbers, three release processes, compatibility matrix
- Supabase does this with 13 services — we don't need it yet

### Why Not Per-Service Git Tags (Strategy 3)

- Breaks existing CLI (`fetchImageTags` filters for `^v\d+\.\d+\.\d+$`)
- Adds friction without meaningful benefit at this scale

### Iteration Loop

```
tester reports bug → fix agent → push → CI builds only agentos-api (~2-3 min)
    → tag release → ixora upgrade → pulls only changed layers → done
```

## Evolution Path

If container rebuilds become a bottleneck (3+ agent releases/week, client complaints about pull size), revisit the Python package approach. The research is captured in the seed: `python-package-agent-delivery.md`.
