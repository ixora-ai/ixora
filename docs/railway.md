# Railway Deployment

Deploy Ixora as two independent Railway services: an IBM i MCP server (Node.js) and the AgentOS API (Python/FastAPI). Supports both single-instance and multi-instance deployment modes.

## Architecture

Railway runs two separate services with independent lifecycles, restart policies, and logs:

| Service | Port | Purpose |
|---------|------|---------|
| `ibmi-mcp-server` | 3010 (internal) | IBM i MCP tool server (Node.js) |
| `ixora` | 8000 (exposed) | AgentOS API (Python/FastAPI) |
| `opensearch` | 9200 (internal) | OpenSearch with IBM i knowledge base (optional, `DEPLOY_RAG=true`) |
| `rag-api` | 8000 (internal) | RAG retrieval API with embedding generation (optional, `DEPLOY_RAG=true`) |

The API connects to the MCP server via Railway internal DNS (`http://ibmi-mcp-server.railway.internal:3010/mcp`). When RAG is deployed, the API also connects to the RAG API (`http://rag-api.railway.internal:8000`). Services restart independently without affecting each other.

### Deployment Modes

The `ixora` service supports two modes controlled by the `AGENTOS_APP` env var:

| Mode | `AGENTOS_APP` | Entry Point | Description |
|------|---------------|-------------|-------------|
| Single-instance (default) | `app.main:app` | `app/main.py` | One deployment profile (e.g., `full.yaml`) |
| Multi-instance | `app.multi_main:app` | `app/multi_main.py` | Path-based routing for multiple deployment profiles |

**Multi-instance** mounts deployment profiles under one process. Currently configured with a single full instance. See [Deployment Config > Future: Multiple Deployment Profiles](#future-multiple-deployment-profiles) for how to add more as the agent collection grows.

```
https://<domain>.up.railway.app
└── /full           → full.yaml (all agents, teams, workflows)
```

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
DEPLOY_RAG=true                     # Deploy OpenSearch + RAG API for Knowledge Agent
```

## Quick Start

### Enabling RAG (Knowledge Agent)

To deploy the OpenSearch + RAG API stack alongside the core services, set `DEPLOY_RAG=true` before running either deploy script:

```bash
export DEPLOY_RAG=true
```

This adds two services: `opensearch` (with the IBM i knowledge base baked into the image) and `rag-api` (with the embedding model baked in). The ixora API is automatically configured with `RAG_API_URL` to connect to the RAG API.

**Note:** The OpenSearch Docker image build downloads ~917 MB of snapshot data and the RAG API image downloads ~90 MB of model weights. First builds will take longer.

### Single-Instance (default)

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

### Multi-Instance

```bash
# Fresh deploy (creates project with multi-instance mode from scratch)
./scripts/railway_multi_up.sh

# Subsequent deploys
railway up --service ixora -d
```

The `railway_multi_up.sh` script does the same as `railway_up.sh` but sets `AGENTOS_APP=app.multi_main:app` for path-based routing.

### Switching an Existing Deployment to Multi-Instance

If you already have a single-instance Railway deployment, switch to multi-instance in place:

```bash
# 1. Set the entrypoint to multi_main
railway variables --set "AGENTOS_APP=app.multi_main:app" --service ixora

# 2. Redeploy
railway up --service ixora -d

# 3. Verify instances loaded
curl -s https://<domain>.up.railway.app/healthz
# {"status": "ok", "instances_count": 1}

curl -s -H "Authorization: Bearer <AUTH_MASTER_KEY>" \
  https://<domain>.up.railway.app/full/agents
# Returns all deployed agents
```

### Rollback to Single-Instance

```bash
railway variables --set "AGENTOS_APP=app.main:app" --service ixora
railway up --service ixora -d
```

## Files

| File | Purpose |
|------|---------|
| `Dockerfile.mcp` | MCP server image (extends `ghcr.io/ibm/ibmi-mcp-server`) |
| `Dockerfile.railway` | API image (Python 3.12) |
| `Dockerfile.opensearch` | OpenSearch with baked-in knowledge base snapshot |
| `Dockerfile.rag` | RAG API with baked-in embedding model |
| `scripts/entrypoint.railway.sh` | Waits for DB, then starts uvicorn |
| `scripts/entrypoint.opensearch.sh` | Starts OpenSearch, restores snapshot on first boot |
| `railway.json` | Railway build/deploy config (shared, Dockerfile selected per service via `RAILWAY_DOCKERFILE_PATH`) |
| `scripts/railway_up.sh` | One-shot deploy script (single-instance) |
| `scripts/railway_multi_up.sh` | One-shot deploy script (multi-instance) |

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
| `AGENTOS_APP` | Static (optional) | Uvicorn app target. Default: `app.main:app`. Set to `app.multi_main:app` for multi-instance mode |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | Railway pgvector | PostgreSQL connection |
| `DB_DRIVER` | Static | `postgresql+psycopg` |
| `MCP_URL` | Railway reference | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010/mcp` |
| `ANTHROPIC_API_KEY` | `.env` | Claude API access |
| `OS_SECURITY_KEY` | `.env` (optional) | API Bearer token auth |
| `EXA_API_KEY` | `.env` (optional) | Exa web research |
| `RAG_API_URL` | Railway reference (optional) | `http://${{rag-api.RAILWAY_PRIVATE_DOMAIN}}:8000` (only when `DEPLOY_RAG=true`) |
| `LOG_LEVEL` | Static (`ERROR`) | Agno + uvicorn log level |
| `WAIT_FOR_DB` | Static (`True`) | Wait for PostgreSQL before starting |
| `RUNTIME_ENV` | Static (`prd`) | Production mode |

### OpenSearch (`opensearch`) — optional, `DEPLOY_RAG=true`

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.opensearch`) | Selects OpenSearch Dockerfile |

All OpenSearch configuration is baked into the Docker image via `opensearch.yml`. The knowledge base snapshot is downloaded and embedded during the Docker build. On first boot, the entrypoint script starts OpenSearch and restores the snapshot.

### RAG API (`rag-api`) — optional, `DEPLOY_RAG=true`

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.rag`) | Selects RAG API Dockerfile |
| `OPENSEARCH_HOST` | Railway reference | `${{opensearch.RAILWAY_PRIVATE_DOMAIN}}` |
| `OPENSEARCH_PORT` | Static (`9200`) | OpenSearch HTTP port |
| `OPENSEARCH_INDEX` | Static (`ibmi-docs`) | Index name for document retrieval |
| `MODEL_PATH` | Static (`/models/all-MiniLM-L6-v2`) | Baked-in embedding model path |
| `LOG_LEVEL` | Static (`INFO`) | RAG API log level |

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

### Current Setup

The deployment uses a single `app/config/deployments/full.yaml` that loads all registered agents, teams, workflows, and knowledge. This is the only config needed while the agent collection is small.

### Multi-Instance Endpoints

| Endpoint | Auth | Description |
|----------|------|-------------|
| `GET /healthz` | No | Health check, returns `instances_count` |
| `GET /instances` | Yes | List all mounted instances with their configs |
| `GET /<instance>/agents` | Yes | List agents for a specific instance |
| `GET /<instance>/teams` | Yes | List teams for a specific instance |

### Future: Multiple Deployment Profiles

As the agent roster grows, you can create focused deployment configs and mount them as separate instances. The multi-instance framework already supports this — just add entries to `app/config/instances.yaml`:

```yaml
# Example: splitting into domain-specific instances
instances:
  - id: full
    name: Ixora Full
    mount_path: /full
    deployment_config: app/config/deployments/full.yaml

  - id: security
    name: Ixora Security
    mount_path: /security
    deployment_config: app/config/deployments/security.yaml

  - id: operations
    name: Ixora Operations
    mount_path: /operations
    deployment_config: app/config/deployments/operations.yaml

  - id: data-platform
    name: Ixora Data Platform
    mount_path: /data-platform
    deployment_config: app/config/deployments/data-platform.yaml
```

Each deployment config lists specific component keys:

```yaml
# Example: security.yaml
include_dependencies: true
agents:
  - ibmi-security-researcher
  - ibmi-security-analyst
  - ibmi-security-devils-advocate
teams:
  - security-team-v2
workflows:
  - security-assessment-v2
knowledge:
  - ibmi-knowledge
  - security-knowledge
```

Override the instances config on Railway:

```bash
railway variables --set "IAASSIST_INSTANCES_CONFIG=app/config/instances.custom.yaml" --service ixora
```

See [deployment.md](deployment.md) for the component registry.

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

**Multi-instance slow startup** — Loading multiple instances takes longer. Railway may return 502 during this window. If you see OOM kills, increase the memory limit in `railway.json`.

**Multi-instance rollback** — To revert to single-instance mode: `railway variables --set "AGENTOS_APP=app.main:app" --service ixora && railway up --service ixora -d`.

**OpenSearch OOM** — OpenSearch defaults to 768MB heap in `Dockerfile.opensearch`. Override with `OPENSEARCH_JAVA_OPTS="-Xms4g -Xmx4g"` on the Railway service if you see OOM kills. The 118K-chunk knowledge base needs ~4GB heap to run reliably.

**RAG API can't connect to OpenSearch** — The RAG API depends on OpenSearch being healthy. Check `railway logs --service opensearch` to verify the snapshot restore completed. The restore runs automatically on first boot and is idempotent on restarts.

**Knowledge Agent errors** — If the Knowledge Agent returns errors, verify `RAG_API_URL` is set on the ixora service: `railway variables --service ixora | grep RAG`. If not set, add it: `railway variables --set 'RAG_API_URL=http://${{rag-api.RAILWAY_PRIVATE_DOMAIN}}:8000' --service ixora`.
