---
title: "Fix MCP server version drift across Dockerfiles and compose"
labels: ["spring cleaning"]
---

## Problem

Three different places reference different MCP server base image versions:

| File | Version | Used by |
|------|---------|---------|
| `compose.yaml:45` | `v0.4.4` | Local dev |
| `Dockerfile.mcp:1` | `v0.4.5` | Railway deployments |
| `Dockerfile.mcp-tools:1` | `v0.4.4` | CI/GHCR builds (`docker-images.yml:68`) |

Dev and CI use v0.4.4, Railway uses v0.4.5. Behavior differences between environments become invisible bugs.

### Context on which Dockerfile is used where

- **`Dockerfile.mcp-tools`** -- CI/GHCR builds (`.github/workflows/docker-images.yml:68`), consumed by `deploy/docker-compose.yml` via `ghcr.io/ibmi-agi/ixora-mcp-server`
- **`Dockerfile.mcp`** -- Railway deployments (`scripts/railway_up.sh:96`), has RSA key entrypoint for env-var-based secrets
- **`compose.yaml:45`** -- local dev, uses upstream image directly (no custom Dockerfile)

## Task

1. Choose the latest stable version (v0.4.5 or check for newer)
2. Pin all three to the same version:
   - `compose.yaml:45` -- update image tag
   - `Dockerfile.mcp:1` -- update FROM tag
   - `Dockerfile.mcp-tools:1` -- update FROM tag
3. Add `ARG MCP_SERVER_VERSION=v0.4.5` to both Dockerfiles so CI can override
4. Add a comment in `compose.yaml` noting the version should match Dockerfiles

## Files to modify

- `compose.yaml:45` -- image tag
- `Dockerfile.mcp:1` -- FROM tag
- `Dockerfile.mcp-tools:1` -- FROM tag

## Acceptance criteria

- [ ] `grep -rn 'ibmi-mcp-server:v' .` shows same version on all lines
- [ ] `docker compose up ibmi-mcp-server` uses the pinned version
- [ ] Both Dockerfiles use matching base image
- [ ] CI can override version via build arg

## Verification

```bash
# Check all versions match
grep -rn "ibmi-mcp-server:v" . --include="*.yaml" --include="*.yml" --include="Dockerfile*"

# Verify compose config
docker compose config --quiet

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- version alignment, not upgrade. Test with `docker compose up ibmi-mcp-server`.
