---
title: "Promote auth overlay to a compose profile"
labels: ["spring cleaning"]
---

## Problem

Auth enablement uses a separate overlay file (`compose.auth.yaml`, 20 lines) requiring `-f compose.yaml -f compose.auth.yaml`. Every other optional feature (rag, multi, gateway) uses the simpler `--profile` pattern. Auth is the inconsistent outlier.

Current `compose.auth.yaml` just sets env vars:
```yaml
services:
  agentos-api:
    environment:
      AUTH_ENABLED: "true"
      AUTH_MASTER_KEY: ${AUTH_MASTER_KEY:-}
      AUTH_ENCRYPTION_KEY: ${AUTH_ENCRYPTION_KEY:-}
      MCP_AUTH_MODE: "ibmi"
      IBMI_HTTP_AUTH_ENABLED: "true"
      CORS_ORIGINS: "${CORS_ORIGINS:-http://localhost:3001}"
  ibmi-mcp-server:
    environment:
      - MCP_AUTH_MODE=ibmi
      - IBMI_HTTP_AUTH_ENABLED=true
```

## Task

1. Add auth-related env vars directly to `agentos-api` in `compose.yaml` with safe defaults reading from `.env`:
   - `AUTH_ENABLED: "${AUTH_ENABLED:-false}"`
   - `AUTH_MASTER_KEY: "${AUTH_MASTER_KEY:-}"`
   - `AUTH_ENCRYPTION_KEY: "${AUTH_ENCRYPTION_KEY:-}"`
   - `MCP_AUTH_MODE: "${MCP_AUTH_MODE:-none}"`
   - `IBMI_HTTP_AUTH_ENABLED: "${IBMI_HTTP_AUTH_ENABLED:-false}"`
2. Do the same for `ibmi-mcp-server`:
   - `MCP_AUTH_MODE: "${MCP_AUTH_MODE:-none}"`  (already there, just ensure it reads from .env)
   - `IBMI_HTTP_AUTH_ENABLED: "${IBMI_HTTP_AUTH_ENABLED:-false}"` (already there, same)
3. `system-ui` already has `profiles: ["auth"]` -- no change needed
4. **Delete** `compose.auth.yaml`
5. Update `compose.yaml` header comments: remove overlay instructions, document auth via `.env`
6. Update docs: `docs/docker-guide.md`, `CLAUDE.md`, `README.md`, `CONTRIBUTING.md`

## Files to modify

- `compose.yaml` -- add auth env vars with defaults to agentos-api and ibmi-mcp-server
- `compose.auth.yaml` -- **delete**
- `docs/docker-guide.md`, `CLAUDE.md`, `README.md`, `CONTRIBUTING.md` -- update usage instructions

## Acceptance criteria

- [ ] `docker compose up -d` works without auth (AUTH_ENABLED defaults to false)
- [ ] Setting `AUTH_ENABLED=true` + `MCP_AUTH_MODE=ibmi` in `.env` enables full auth
- [ ] `docker compose --profile auth up -d` additionally starts `system-ui`
- [ ] `compose.auth.yaml` is deleted
- [ ] No `-f compose.auth.yaml` references remain in codebase
- [ ] Docs updated to show new auth workflow

## Verification

```bash
# Check no overlay references remain
grep -r "compose.auth.yaml" .

# Verify compose config is valid
docker compose config --quiet

# Lint
uv run ruff check .
uv run mypy . --config-file pyproject.toml
```

## Risk

**Low** -- auth env vars already default to false/none. Behavior changes only when user explicitly sets them in `.env`.
