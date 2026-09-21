---
name: ixora-railway
description: >
  Manage Ixora's Railway deployment: sync environment variables, redeploy
  services, check service health, and troubleshoot failures. Use when the
  user asks to deploy, redeploy, sync env vars, check Railway status, or
  troubleshoot the Ixora Railway deployment. This skill is Ixora-specific — for general
  Railway operations, use the use-railway skill instead.
---

# Ixora Railway

Ixora runs on Railway with 5 services. The `ixora` API auto-deploys on commits to main and reaches the IBM i directly over Mapepire (no MCP service). Other services are managed via scripts.

## Services

| Friendly | Railway Name | Dockerfile | Auto-deploy |
|----------|-------------|------------|-------------|
| `api` | `ixora` | `Dockerfile.railway` | Yes (git) |
| `system-ui` | `system-ui` | `Dockerfile.system-ui` | No |
| `opensearch` | `opensearch` | `Dockerfile.opensearch` | No |
| `rag` | `rag-api` | `Dockerfile.rag` | No |
| `pgvector` | `pgvector` | — (template) | — |

## Common operations

### Redeploy a service

```bash
./scripts/railway_redeploy.sh api              # Redeploy API
./scripts/railway_redeploy.sh api system-ui    # Redeploy multiple
./scripts/railway_redeploy.sh all              # Redeploy everything
./scripts/railway_redeploy.sh api --restart    # Restart without rebuild
```

### Sync environment variables

```bash
./scripts/railway_env.sh                       # Sync all services
./scripts/railway_env.sh api                   # Sync API vars only
./scripts/railway_env.sh api system-ui         # Sync multiple
```

Reads `# [service]` section markers in `.env.railway` to route vars to the correct service. Uses `--skip-deploys` — redeploy manually after syncing.

### Check service health

```bash
railway service status --all                   # All services
railway logs --service ixora --lines 100       # API logs
curl -s https://ixora.up.railway.app/healthz   # API health
```

### View/set variables

```bash
railway variable list --service ixora --kv
railway variable set KEY=value --service ixora
```

**Do NOT use `railway redeploy`** for Dockerfile or base-image changes — it reuses the cached digest. Always use `railway up` (which `railway_redeploy.sh` does).

## Environment file layout

| File | Purpose |
|------|---------|
| `.env` | Local dev (Docker Compose) |
| `.env.railway` | Railway production (synced via `railway_env.sh`) |
| `example.env` | Local dev template |
| `example.env.railway` | Railway production template |

`.env.railway` uses `# [service]` section markers:

```
# [api] — ixora
ANTHROPIC_API_KEY=...
DB2i_HOST=...

# [system-ui]
VITE_API_URL=...
```

## Routing

For detailed reference, load the file matching the intent:

| Intent | Reference |
|--------|-----------|
| First-time deployment | [first-deploy.md](references/first-deploy.md) |
| Redeploying services, build tips | [redeploy.md](references/redeploy.md) |
| Environment variable details | [env-reference.md](references/env-reference.md) |
| Auth setup (API keys, multi-user) | Read `docs/railway.md` Authentication section |
| Troubleshooting | Read `docs/railway.md` Troubleshooting section |

## Key gotchas

- `railway redeploy` reuses cached image digests — always use `railway up` (via `railway_redeploy.sh`) for Dockerfile changes
- Multi-user auth lives entirely on `ixora`: `MCP_AUTH_MODE=ibmi` + `AUTH_ENCRYPTION_KEY`; there is no second service to keep in sync
- `DB2i_HOST/USER/PASS`, `DB2_PORT`, and `DB2i_JDBC_OPTIONS` go on `ixora` (the API opens the IBM i jobs itself)
- `VITE_API_URL` is baked into the SPA at build time — changing it requires a full rebuild of system-ui
- Never sync `RAILWAY_*` vars, `DB_*` on ixora (pgvector references), or `RAG_API_URL` (service reference) — these are set once by `railway_up.sh`
