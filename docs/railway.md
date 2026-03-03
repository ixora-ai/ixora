# Railway Deployment

Deploy Ixora as two independent Railway services: an IBM i MCP server (Node.js) and the AgentOS API (Python/FastAPI).

## Architecture

Railway runs two separate services with independent lifecycles, restart policies, and logs:

| Service | Port | Purpose |
|---------|------|---------|
| `ibmi-mcp-server` | 3010 (internal) | IBM i MCP tool server (Node.js) |
| `ixora` | 8000 (exposed) | AgentOS API (Python/FastAPI) |

The API connects to the MCP server via Railway internal DNS (`http://ibmi-mcp-server.railway.internal:3010/mcp`). If the MCP server crashes, it restarts independently without affecting the API.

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
# First-time deploy (creates project, database, MCP server, API, domain)
./scripts/railway_up.sh

# Subsequent deploys
railway up --service ixora -d              # API only
railway up --service ibmi-mcp-server -d    # MCP server only
```

The `railway_up.sh` script:
1. Initializes a Railway project named `ixora`
2. Deploys a PgVector database
3. Creates and deploys the MCP server service with IBM i credentials and rate limiting
4. Creates and deploys the API service with database and MCP connection variables
5. Creates a public domain for the API

## Files

| File | Purpose |
|------|---------|
| `Dockerfile.mcp` | MCP server image (extends `ghcr.io/ibm/ibmi-mcp-server`) |
| `Dockerfile.railway` | API image (Python 3.12) |
| `scripts/entrypoint.railway.sh` | Waits for DB, then starts uvicorn |
| `railway.json` | Railway build/deploy config (shared, Dockerfile selected per service via `RAILWAY_DOCKERFILE_PATH`) |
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

### MCP Server (`ibmi-mcp-server`)

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.mcp`) | Selects MCP Dockerfile |
| `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`, `DB2_PORT` | `.env` | IBM i connection |
| `MCP_TRANSPORT_TYPE` | Static (`http`) | HTTP transport mode |
| `TOOLS_YAML_PATH` | Static (`/usr/src/app/tools`) | Tool definitions directory |
| `MCP_RATE_LIMIT_ENABLED` | Static (`true`) | Rate limiting on |
| `MCP_RATE_LIMIT_MAX_REQUESTS` | Static (`5000`) | Max requests per window |
| `MCP_RATE_LIMIT_WINDOW_MS` | Static (`60000`) | Rate limit window (ms) |
| `LOG_LEVEL` | Static (`error`) | MCP server log level |

### API (`ixora`)

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.railway`) | Selects API Dockerfile |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | Railway pgvector | PostgreSQL connection |
| `DB_DRIVER` | Static | `postgresql+psycopg` |
| `MCP_URL` | Railway reference | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010/mcp` |
| `ANTHROPIC_API_KEY` | `.env` | Claude API access |
| `OS_SECURITY_KEY` | `.env` (optional) | API Bearer token auth |
| `EXA_API_KEY` | `.env` (optional) | Exa web research |
| `LOG_LEVEL` | Static (`ERROR`) | Agno + uvicorn log level |
| `WAIT_FOR_DB` | Static (`True`) | Wait for PostgreSQL before starting |
| `RUNTIME_ENV` | Static (`prd`) | Production mode |

## Logging

Railway has a 500 logs/sec rate limit. Both services are configured to minimize log output:

- API: `LOG_LEVEL=ERROR` + `--log-level error` for uvicorn
- MCP server: `LOG_LEVEL=error`

To change the log level:

```bash
railway variables --set "LOG_LEVEL=INFO" --service ixora
railway variables --set "LOG_LEVEL=info" --service ibmi-mcp-server
```

## Deployment Config

By default, Railway uses `app/config/deployments/full.yaml` (full deployment with all agents/teams/workflows). To use a lighter config:

```bash
railway variables --set "IAASSIST_DEPLOYMENT_CONFIG=app/config/deployments/triage.yaml" --service ixora
```

See [deployment.md](deployment.md) for available deployment configs and the component registry.

## Updating

```bash
# Push latest code (both services)
railway up --service ibmi-mcp-server -d
railway up --service ixora -d

# View logs
railway logs --service ibmi-mcp-server
railway logs --service ixora

# Check domain
railway domain --service ixora
```

## Troubleshooting

**502 Bad Gateway** — API still starting. Wait ~30s for database connection and agent initialization.

**MCP toolkit initialization errors** — Some tools in `tools/*.yaml` may not exist in the current `@ibm/ibmi-mcp-server` npm release. These are non-blocking; affected agents just won't have those specific tools.

**Rate limit warnings** — If you see `Railway rate limit of 500 logs/sec reached`, lower the log level:
```bash
railway variables --set "LOG_LEVEL=ERROR" --service ixora
railway variables --set "LOG_LEVEL=error" --service ibmi-mcp-server
```

**MCP server not connecting to IBM i** — Verify `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` are correct and that Mapepire is running on port 8076 on the target system.

**MCP server crashing** — Check MCP server logs independently: `railway logs --service ibmi-mcp-server`. The API continues to run; MCP restarts automatically (up to 10 retries).
