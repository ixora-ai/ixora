---
name: ixora-railway
description: >
  Manage Ixora's Railway deployment: sync environment variables, redeploy
  services, upgrade the MCP server, check service health, and troubleshoot
  failures. Use when the user asks to deploy, redeploy, sync env vars,
  check Railway status, update the MCP server version, or troubleshoot
  the Ixora Railway deployment. This skill is Ixora-specific — for general
  Railway operations, use the use-railway skill instead.
---

# Ixora Railway

Ixora runs on Railway with 6 services. The `ixora` API auto-deploys on commits to main. Other services are managed via scripts.

## Services

| Friendly | Railway Name | Dockerfile | Auto-deploy |
|----------|-------------|------------|-------------|
| `api` | `ixora` | `Dockerfile.railway` | Yes (git) |
| `mcp` | `ibmi-mcp-server` | `Dockerfile.mcp` | No |
| `system-ui` | `system-ui` | `Dockerfile.system-ui` | No |
| `opensearch` | `opensearch` | `Dockerfile.opensearch` | No |
| `rag` | `rag-api` | `Dockerfile.rag` | No |
| `pgvector` | `pgvector` | — (template) | — |

## Common operations

### Redeploy a service

```bash
./scripts/railway_redeploy.sh mcp              # Redeploy MCP server
./scripts/railway_redeploy.sh mcp api          # Redeploy multiple
./scripts/railway_redeploy.sh all              # Redeploy everything
./scripts/railway_redeploy.sh api --restart    # Restart without rebuild
```

### Sync environment variables

```bash
./scripts/railway_env.sh                       # Sync all services
./scripts/railway_env.sh api                   # Sync API vars only
./scripts/railway_env.sh mcp                   # Sync MCP vars only
./scripts/railway_env.sh mcp api               # Sync multiple
```

Reads `# [service]` section markers in `.env.railway` to route vars to the correct service. Uses `--skip-deploys` — redeploy manually after syncing.

### Check service health

```bash
railway service status --all                   # All services
railway logs --service ixora --lines 100       # API logs
railway logs --service ibmi-mcp-server --lines 100  # MCP logs
curl -s https://ixora.up.railway.app/healthz   # API health
```

### View/set variables

```bash
railway variable list --service ixora --kv
railway variable list --service ibmi-mcp-server --kv
railway variable set KEY=value --service ixora
```

## Upgrade MCP server

1. Update the `FROM` tag in `Dockerfile.mcp`
2. Update the `image:` line in `compose.yaml` (for local dev)
3. Redeploy: `./scripts/railway_redeploy.sh mcp`
4. Verify: `railway logs --service ibmi-mcp-server --lines 5` — look for `applicationVersion`

**Do NOT use `railway redeploy`** for image version changes — it reuses the cached digest. Always use `railway up` (which `railway_redeploy.sh` does).

## Environment file layout

| File | Purpose |
|------|---------|
| `.env` | Local dev (Docker Compose) |
| `.env.railway` | Railway production (synced via `railway_env.sh`) |
| `example.env` | Local dev template |
| `example.env.railway` | Railway production template |

`.env.railway` uses `# [service]` section markers:

```
# [mcp] — ibmi-mcp-server
DB2i_HOST=...

# [api] — ixora
ANTHROPIC_API_KEY=...

# [system-ui]
VITE_API_URL=...
```

## Routing

For detailed reference, load the file matching the intent:

| Intent | Reference |
|--------|-----------|
| First-time deployment | [first-deploy.md](references/first-deploy.md) |
| Redeploying services, MCP upgrade, build tips | [redeploy.md](references/redeploy.md) |
| Environment variable details | [env-reference.md](references/env-reference.md) |
| Auth setup (API keys, multi-user) | Read `docs/railway.md` Authentication section |
| Troubleshooting | Read `docs/railway.md` Troubleshooting section |

## Key gotchas

- `railway redeploy` reuses cached image digests — always use `railway up` (via `railway_redeploy.sh`) for Dockerfile changes
- `IBMI_AUTH_KEY_ID` must match on both `ixora` and `ibmi-mcp-server` services
- `MCP_AUTH_MODE` must be set on both services for multi-user auth
- `VITE_API_URL` is baked into the SPA at build time — changing it requires a full rebuild of system-ui
- `LOG_LEVEL` differs per service: `error` (lowercase) on MCP, `ERROR` (uppercase) on API
- Never sync `RAILWAY_*` vars, `DB_*` on ixora (pgvector references), or `MCP_URL`/`MCP_UPSTREAM_URL` (service references) — these are set once by `railway_up.sh`
