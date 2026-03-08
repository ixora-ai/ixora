# Railway Deployment

Deploy Ixora to Railway. Supports single-instance, multi-instance, and optional RAG and System UI services.

## Architecture

Railway runs two separate services with independent lifecycles, restart policies, and logs:

| Service | Port | Purpose |
|---------|------|---------|
| `ibmi-mcp-server` | 3010 (internal) | IBM i MCP tool server (Node.js) |
| `ixora` | 8000 (exposed) | AgentOS API (Python/FastAPI) |
| `system-ui` | 80 (exposed) | Admin dashboard — connection & API key management |
| `opensearch` | 9200 (internal) | OpenSearch with IBM i knowledge base (optional, `DEPLOY_RAG=true`) |
| `rag-api` | 8000 (internal) | RAG retrieval API with embedding generation (optional, `DEPLOY_RAG=true`) |

Services communicate via Railway internal DNS (e.g., `http://ibmi-mcp-server.railway.internal:3010/mcp`). Each service restarts independently without affecting others.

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
| `Dockerfile.system-ui` | System UI image (Node build → nginx) |
| `Dockerfile.opensearch` | OpenSearch with baked-in knowledge base snapshot |
| `Dockerfile.rag` | RAG API with baked-in embedding model |
| `scripts/entrypoint.railway.sh` | Waits for DB, then starts uvicorn |
| `scripts/entrypoint.opensearch.sh` | Starts OpenSearch, restores snapshot on first boot |
| `railway.json` | Railway build/deploy config (shared, Dockerfile selected per service via `RAILWAY_DOCKERFILE_PATH`) |
| `scripts/railway_up.sh` | One-shot deploy script (single-instance) |
| `scripts/railway_multi_up.sh` | One-shot deploy script (multi-instance) |
| `scripts/railway_redeploy.sh` | Redeploy one or more services from local code |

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

### System UI (`system-ui`) — optional, `DEPLOY_SYSTEM_UI=true`

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.system-ui`) | Selects System UI Dockerfile |
| `VITE_API_URL` | Manual (build-time) | AgentOS API URL (e.g., `https://ixora.up.railway.app`). Baked into the SPA at build time. |

The System UI is a static SPA served by nginx. After the initial deploy, set `VITE_API_URL` to the ixora API's public domain and redeploy:

```bash
railway variables --set "VITE_API_URL=https://<ixora-domain>.up.railway.app" --service system-ui
./scripts/railway_redeploy.sh system-ui
```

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

## Multi-User IBM i Authentication

By default, agents use shared IBM i credentials (`DB2i_HOST`/`DB2i_USER`/`DB2i_PASS`). Multi-user auth upgrades this so each API request can use its own IBM i connection via encrypted credential exchange.

### How It Works

1. User authenticates with an **API key** (`Authorization: Bearer <key>`)
2. Request includes an **IBM i connection** (`X-System-Connection: <name>=<uuid>`)
3. API encrypts connection credentials and exchanges them with the MCP server via RSA+AES-256-GCM
4. MCP server decrypts and uses those credentials for the duration of the request

### Setup (Existing Deployment)

```bash
# 1. Generate RSA keys + encryption key with Railway output
uv run setup-auth --railway

# 2. Copy the printed Railway CLI commands to set variables on both services
#    (or set the env vars in .env and re-run railway_up.sh / railway_multi_up.sh)

# 3. Redeploy both services
./scripts/railway_redeploy.sh mcp api
```

The `--railway` flag outputs:
- Base64-encoded RSA keys (`IBMI_AUTH_PRIVATE_KEY_B64`, `IBMI_AUTH_PUBLIC_KEY_B64`)
- Railway CLI commands for both `ibmi-mcp-server` and `ixora` services

### Required Environment Variables

#### MCP Server (`ibmi-mcp-server`)

| Variable | Value | Purpose |
|----------|-------|---------|
| `IBMI_HTTP_AUTH_ENABLED` | `true` | Enable per-request auth |
| `IBMI_AUTH_KEY_ID` | `ixora` | Key identifier for token verification |
| `IBMI_AUTH_PRIVATE_KEY_PATH` | `/secrets/private.pem` | RSA private key (decoded from B64 at startup) |
| `IBMI_AUTH_PUBLIC_KEY_PATH` | `/secrets/public.pem` | RSA public key (decoded from B64 at startup) |
| `IBMI_AUTH_ALLOW_HTTP` | `true` | Allow HTTP (Railway internal traffic) |
| `IBMI_AUTH_PRIVATE_KEY_B64` | (generated) | Base64-encoded private key for entrypoint decoding |
| `IBMI_AUTH_PUBLIC_KEY_B64` | (generated) | Base64-encoded public key for entrypoint decoding |

The `Dockerfile.mcp` entrypoint decodes the B64 env vars to files at `/secrets/` before starting the MCP server. Verify with: `railway logs --service ibmi-mcp-server` — look for `[entrypoint] RSA keys decoded to /secrets/`.

#### API Server (`ixora`)

| Variable | Value | Purpose |
|----------|-------|---------|
| `MCP_AUTH_MODE` | `ibmi` | Enable per-request credential exchange |
| `AUTH_ENCRYPTION_KEY` | (generated) | Fernet key for encrypting stored credentials |
| `IBMI_AUTH_KEY_ID` | `ixora` | Must match MCP server's key ID |
| `MCP_UPSTREAM_URL` | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010` | Token exchange endpoint (critical — without this, defaults to Docker Compose hostname) |

### Fresh Deployment with Multi-User Auth

Set these in `.env` before running `railway_up.sh` or `railway_multi_up.sh`:

```bash
# Run setup first
uv run setup-auth --railway

# Then set in .env (or export):
MCP_AUTH_MODE=ibmi
IBMI_AUTH_PRIVATE_KEY_B64=<from setup output>
IBMI_AUTH_PUBLIC_KEY_B64=<from setup output>
AUTH_ENCRYPTION_KEY=<from setup output>
IBMI_AUTH_KEY_ID=ixora

# Deploy
./scripts/railway_up.sh
```

The deploy scripts detect `MCP_AUTH_MODE=ibmi` and automatically configure both services.

### Deploying System UI

The System UI provides a web dashboard for managing API keys and IBM i connections.

```bash
# 1. Deploy (set DEPLOY_SYSTEM_UI=true before running railway_up.sh, or manually):
railway add --service system-ui --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.system-ui"
railway up --service system-ui -d
railway domain --service system-ui

# 2. Set VITE_API_URL to the ixora API domain (build-time variable):
railway variables --set "VITE_API_URL=https://<ixora-domain>.up.railway.app" --service system-ui
./scripts/railway_redeploy.sh system-ui

# 3. Add system-ui domain to CORS on the API:
railway variables --set "CORS_ORIGINS=https://<system-ui-domain>.up.railway.app" --service ixora
./scripts/railway_redeploy.sh api
```

### Verification

```bash
# 1. Check MCP server entrypoint decoded keys
railway logs --service ibmi-mcp-server | grep "entrypoint"

# 2. Login to System UI with AUTH_MASTER_KEY
#    → Create an API key with agents:run scope
#    → Create an IBM i connection (host, user, password)

# 3. Test with curl
curl -N -X POST https://<ixora-domain>.up.railway.app/agents/ibmi-security-researcher/runs \
  -H "Authorization: Bearer <api-key>" \
  -H "X-System-Connection: <connection-name>=<connection-id>" \
  -H "Content-Type: application/json" \
  -d '{"message": "Are there any vulnerable profiles on my system?"}'
```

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

## Redeploying Services

Use the redeploy script to rebuild and push one or more services:

```bash
./scripts/railway_redeploy.sh api              # Redeploy API only
./scripts/railway_redeploy.sh mcp              # Redeploy MCP server only
./scripts/railway_redeploy.sh mcp api          # Redeploy MCP + API
./scripts/railway_redeploy.sh system-ui        # Redeploy System UI
./scripts/railway_redeploy.sh all              # Redeploy everything
./scripts/railway_redeploy.sh api --restart    # Restart without rebuilding
```

Service name mapping:

| Friendly Name | Railway Service |
|---------------|-----------------|
| `api` | `ixora` |
| `mcp` | `ibmi-mcp-server` |
| `system-ui` | `system-ui` |
| `opensearch` | `opensearch` |
| `rag` | `rag-api` |

Or use Railway CLI directly:

```bash
railway up --service ixora -d
railway up --service ibmi-mcp-server -d
railway logs --service ixora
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
