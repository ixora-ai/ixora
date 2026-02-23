# Railway Deployment

Deploy Ixora (AgentOS API + IBM i MCP server) as a single Railway service.

## Architecture

Railway runs one container with two processes:

| Process | Port | Purpose |
|---------|------|---------|
| `@ibm/ibmi-mcp-server` | 3010 (internal) | IBM i MCP tool server (Node.js) |
| `uvicorn app.main:app` | 8000 (exposed) | AgentOS API (Python/FastAPI) |

The MCP server starts first, the API starts after it's healthy. Both share the same environment variables. `MCP_URL` is set to `http://localhost:3010/mcp` inside the container.

## Prerequisites

- [Railway CLI](https://docs.railway.app/guides/cli) installed and logged in
- IBM i system with [Mapepire](https://mapepire.github.io) running on port 8076
- Environment variables set in `.env`:

```bash
# Required
ANTHROPIC_API_KEY=sk-ant-***
DB2i_HOST=your-ibmi-hostname
DB2i_USER=your-ibmi-user
DB2i_PASS=your-ibmi-password

# Optional
OS_SECURITY_KEY=your-secret-token   # Secures API with Bearer auth
EXA_API_KEY=***                     # Exa web research
```

## Quick Start

```bash
# First-time deploy (creates project, database, service, domain)
./scripts/railway_up.sh

# Subsequent deploys (rebuilds and pushes)
railway up --service ixora -d
```

The `railway_up.sh` script:
1. Initializes a Railway project named `ixora`
2. Deploys a PgVector database
3. Creates the application service with all environment variables
4. Deploys the container and creates a public domain

## Files

| File | Purpose |
|------|---------|
| `Dockerfile.railway` | Multi-runtime image (Python 3.12 + Node.js 20) |
| `scripts/entrypoint.railway.sh` | Starts MCP server, waits for health, then starts API |
| `railway.json` | Railway build/deploy config (points to `Dockerfile.railway`) |
| `scripts/railway_up.sh` | One-shot deploy script with all env var wiring |

## API Authentication

When `OS_SECURITY_KEY` is set, all API endpoints require a Bearer token:

```bash
# Health check
curl -s -H "Authorization: Bearer <OS_SECURITY_KEY>" \
  https://<your-domain>.up.railway.app/health

# List teams
curl -s -H "Authorization: Bearer <OS_SECURITY_KEY>" \
  https://<your-domain>.up.railway.app/teams \
  | python3 -c "import sys,json; [print(t['id'], '-', t['name']) for t in json.load(sys.stdin)]"
```

Without the token, the API returns `401 Authorization header required`.

## Environment Variables

The Railway service receives these variables (set by `railway_up.sh`):

| Variable | Source | Purpose |
|----------|--------|---------|
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | Railway pgvector | PostgreSQL connection |
| `DB_DRIVER` | Static | `postgresql+psycopg` |
| `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`, `DB2_PORT` | `.env` | IBM i MCP server connection |
| `ANTHROPIC_API_KEY` | `.env` | Claude API access |
| `OS_SECURITY_KEY` | `.env` (optional) | API Bearer token auth |
| `EXA_API_KEY` | `.env` (optional) | Exa web research |
| `LOG_LEVEL` | Static (`ERROR`) | Agno + uvicorn log level |
| `WAIT_FOR_DB` | Static (`True`) | Wait for PostgreSQL before starting |
| `RUNTIME_ENV` | Static (`prd`) | Production mode |

## Logging

Railway has a 500 logs/sec rate limit. The deployment is configured to minimize log output:

- `LOG_LEVEL=ERROR` — Agno agent/team/workflow loggers + uvicorn/httpx only emit errors
- `--log-level error` — uvicorn access logs suppressed
- MCP server stdout/stderr redirected to `/dev/null` (it writes info-level to stderr)

To change the log level, update the Railway service variable:

```bash
railway variables --set "LOG_LEVEL=INFO" --service ixora
```

## Deployment Config

By default, Railway uses `app/deployment.yaml` (full deployment with all agents/teams/workflows). To use a lighter config:

```bash
railway variables --set "IAASSIST_DEPLOYMENT_CONFIG=app/deployments/triage.yaml" --service ixora
```

See [deployment.md](deployment.md) for available deployment configs and the component registry.

## Updating

```bash
# Push latest code
railway up --service ixora -d

# View build logs
railway logs --service ixora

# Check domain
railway domain --service ixora
```

## Troubleshooting

**502 Bad Gateway** — App still starting. The MCP server needs ~15s to initialize, then each agent connects to it. Full startup takes ~60s.

**MCP toolkit initialization errors** — Some tools in `tools/*.yaml` may not exist in the current `@ibm/ibmi-mcp-server` npm release. These are non-blocking; affected agents just won't have those specific tools.

**Rate limit warnings** — If you see `Railway rate limit of 500 logs/sec reached`, lower the log level:
```bash
railway variables --set "LOG_LEVEL=ERROR" --service ixora
```

**MCP server not connecting to IBM i** — Verify `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` are correct and that Mapepire is running on port 8076 on the target system.
