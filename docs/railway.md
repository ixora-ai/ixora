# Railway Deployment

Deploy Ixora to Railway. Supports single-instance, multi-instance, and optional RAG and System UI services.

## Architecture

Railway runs separate services with independent lifecycles, restart policies, and logs:

| Service | Port | Purpose |
|---------|------|---------|
| `ibmi-mcp-server` | 3010 (internal) | IBM i MCP tool server (Node.js) |
| `ixora` | 8000 (exposed) | AgentOS API (Python/FastAPI) |
| `system-ui` | 80 (exposed) | Admin dashboard — connection & API key management (optional) |
| `opensearch` | 9200 (internal) | OpenSearch with IBM i knowledge base (optional) |
| `rag-api` | 8000 (internal) | RAG retrieval API with embedding generation (optional) |

Services communicate via Railway internal DNS (e.g., `http://ibmi-mcp-server.railway.internal:3010/mcp`). Each service restarts independently without affecting others.

### Deployment Modes

The `ixora` service supports two modes controlled by the `AGENTOS_APP` env var:

| Mode | `AGENTOS_APP` | Entry Point | Description |
|------|---------------|-------------|-------------|
| Single-instance (default) | `app.main:app` | `app/main.py` | One deployment profile (e.g., `full.yaml`) |
| Multi-instance | `app.multi_main:app` | `app/multi_main.py` | Path-based routing for multiple deployment profiles |

**Multi-instance** mounts deployment profiles under one process. Currently configured with a single full instance at `/full`:

```
https://<domain>.up.railway.app
└── /full           → full.yaml (all agents, teams, workflows)
```

## First Deployment

Step-by-step guide for deploying Ixora to Railway for the first time.

### 1. Install prerequisites

```bash
npm install -g @railway/cli    # or: brew install railway
railway login
```

Ensure your IBM i system has [Mapepire](https://mapepire.github.io) running on port 8076.

### 2. Configure environment

```bash
cp example.env.railway .env.railway
```

Edit `.env.railway` and set at minimum:

| Variable | Section | Required |
|----------|---------|----------|
| `ANTHROPIC_API_KEY` | `[api]` | Yes |
| `DB2i_HOST` | `[mcp]` | Yes |
| `DB2i_USER` | `[mcp]` | Yes |
| `DB2i_PASS` | `[mcp]` | Yes |

See `example.env.railway` for the full template with optional auth, integrations, and deploy flags.

### 3. Deploy

```bash
./scripts/railway_up.sh
```

The script creates a Railway project, deploys PgVector + MCP server + API, and outputs the public URL (~3-5 minutes).

### 4. Verify

```bash
curl -s https://<your-domain>.up.railway.app/healthz
# {"status":"ok","instances_count":1}
```

### 5. Optional services

Set these in `.env.railway` under `[deploy]` before running `railway_up.sh`:

- `DEPLOY_SYSTEM_UI=true` — admin dashboard for API keys and IBM i connections
- `DEPLOY_RAG=true` — OpenSearch + RAG API for knowledge retrieval

Or deploy them later — see the System UI and RAG sections below.

## Prerequisites

- [Railway CLI](https://docs.railway.app/guides/cli) installed and logged in
- IBM i system with [Mapepire](https://mapepire.github.io) running on port 8076
- Production vars in `.env.railway` (copy from `example.env.railway`)

## Quick Start

### Single-Instance

```bash
./scripts/railway_up.sh
```

### Multi-Instance

```bash
./scripts/railway_multi_up.sh
```

Same as `railway_up.sh` but sets `AGENTOS_APP=app.multi_main:app` for path-based routing.

### Subsequent Deploys

The `ixora` API service auto-deploys on commits to main. For other services:

```bash
./scripts/railway_redeploy.sh mcp              # Redeploy MCP server
./scripts/railway_redeploy.sh system-ui        # Redeploy System UI
./scripts/railway_redeploy.sh all              # Redeploy everything
```

### Switching Between Modes

```bash
# Single → Multi
railway variables --set "AGENTOS_APP=app.multi_main:app" --service ixora
railway up --service ixora -d

# Multi → Single
railway variables --set "AGENTOS_APP=app.main:app" --service ixora
railway up --service ixora -d
```

## Authentication

### API Key Auth

When `AUTH_MASTER_KEY` is set, the deploy scripts enable API key authentication:

```bash
# Health check (no auth required)
curl -s https://<domain>.up.railway.app/healthz

# List agents (requires auth)
curl -s -H "Authorization: Bearer <AUTH_MASTER_KEY>" \
  https://<domain>.up.railway.app/full/agents
```

The master key is registered on first boot with `admin` scope. Use the System UI or CLI to create additional keys with limited scopes.

### Multi-User IBM i Auth

By default, agents use shared IBM i credentials (`DB2i_HOST`/`DB2i_USER`/`DB2i_PASS`). Multi-user auth upgrades this so each API request uses its own IBM i connection via encrypted credential exchange.

**How it works:**

1. User authenticates with an **API key** (`Authorization: Bearer <key>`)
2. Request includes an **IBM i connection ID** (`X-System-Connection: <uuid>`)
3. API encrypts the connection's stored credentials and exchanges them with the MCP server via RSA+AES-256-GCM
4. MCP server decrypts and uses those credentials for the duration of the request

#### Setup

```bash
# 1. Generate RSA keys + encryption key
uv run setup-auth --railway

# 2. Copy the printed Railway CLI commands to set variables on both services

# 3. Redeploy both services
./scripts/railway_redeploy.sh mcp api
```

The `--railway` flag outputs base64-encoded RSA keys and Railway CLI commands for both services.

For a fresh deployment, set the variables in `.env` before running the deploy script:

```bash
MCP_AUTH_MODE=ibmi
IBMI_AUTH_PRIVATE_KEY_B64=<from setup output>
IBMI_AUTH_PUBLIC_KEY_B64=<from setup output>
AUTH_ENCRYPTION_KEY=<from setup output>
./scripts/railway_up.sh
```

#### RSA Key Injection on Railway

Railway can't mount volumes, so the `Dockerfile.mcp` includes an entrypoint script that decodes base64-encoded RSA keys from env vars to files at container startup:

1. Checks for `IBMI_AUTH_PRIVATE_KEY_B64` env var
2. Decodes to `/tmp/secrets/private.pem` and `/tmp/secrets/public.pem`
3. Exports `IBMI_AUTH_PRIVATE_KEY_PATH` and `IBMI_AUTH_PUBLIC_KEY_PATH` pointing to the decoded files
4. Falls through to the MCP server CMD

The base image runs as non-root, so the entrypoint writes to `/tmp/secrets` (writable) and uses `COPY --chmod=755` instead of `RUN chmod`.

Verify with: `railway logs --service ibmi-mcp-server` — look for `[entrypoint] RSA keys decoded to /tmp/secrets/`.

#### Required Variables

**MCP Server (`ibmi-mcp-server`):**

| Variable | Value |
|----------|-------|
| `IBMI_HTTP_AUTH_ENABLED` | `true` |
| `IBMI_AUTH_KEY_ID` | `ixora` |
| `IBMI_AUTH_ALLOW_HTTP` | `true` |
| `IBMI_AUTH_PRIVATE_KEY_B64` | Base64-encoded RSA private key |
| `IBMI_AUTH_PUBLIC_KEY_B64` | Base64-encoded RSA public key |

**API Server (`ixora`):**

| Variable | Value |
|----------|-------|
| `MCP_AUTH_MODE` | `ibmi` |
| `AUTH_ENCRYPTION_KEY` | Fernet key for encrypting stored credentials |
| `IBMI_AUTH_KEY_ID` | `ixora` (must match MCP server) |
| `MCP_UPSTREAM_URL` | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010` |

> **Critical:** `MCP_UPSTREAM_URL` must be set. Without it, the token manager defaults to `http://ibmi-mcp-server:3010` (Docker Compose hostname) which doesn't resolve on Railway.

## System UI

The System UI provides a web dashboard for managing API keys and IBM i connections.

### Deploying

```bash
# Via deploy script (set before running railway_up.sh):
export DEPLOY_SYSTEM_UI=true

# Or manually:
railway add --service system-ui --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.system-ui"
railway up --service system-ui -d
railway domain --service system-ui
```

After deploying, set `VITE_API_URL` (build-time variable baked into the SPA) and add CORS:

```bash
# Point system-ui at the ixora API
railway variables --set "VITE_API_URL=https://<ixora-domain>.up.railway.app" --service system-ui
./scripts/railway_redeploy.sh system-ui

# Allow system-ui and Agno UI domains in CORS
railway variables --set "CORS_ORIGINS=https://<system-ui-domain>.up.railway.app,https://os.agno.com" --service ixora
./scripts/railway_redeploy.sh api
```

## RAG (Knowledge Agent)

To deploy the OpenSearch + RAG API stack:

```bash
export DEPLOY_RAG=true
./scripts/railway_up.sh
```

This adds `opensearch` (IBM i knowledge base baked into the image) and `rag-api` (embedding model baked in). The ixora API is automatically configured with `RAG_API_URL`.

**Note:** First builds are large — OpenSearch downloads ~917 MB of snapshot data and RAG API downloads ~90 MB of model weights.

## Verification

```bash
# 1. Health check
curl -s https://<domain>.up.railway.app/healthz
# {"status":"ok","instances_count":1}

# 2. List agents
curl -s -H "Authorization: Bearer <api-key>" \
  https://<domain>.up.railway.app/full/agents

# 3. Run an agent (form data, not JSON)
curl -N -X POST https://<domain>.up.railway.app/full/agents/ibmi-security-researcher/runs \
  -H "Authorization: Bearer <api-key>" \
  -H "X-System-Connection: <connection-uuid>" \
  -F "message=Are there any vulnerable profiles on my system?"

# 4. Check MCP auth is working
railway logs --service ibmi-mcp-server | grep "entrypoint"
```

> **Note:** The agent run endpoint expects `multipart/form-data` (use `-F`), not JSON (not `-d`).

## Environment Variable Management

### The .env split

| File | Purpose | Git-tracked |
|------|---------|-------------|
| `example.env` | Local dev template | Yes |
| `.env` | Local dev values (Docker Compose) | No |
| `example.env.railway` | Railway production template | Yes |
| `.env.railway` | Railway production values | No |

### Syncing variables to Railway

After changing values in `.env.railway`, sync them to Railway services:

```bash
./scripts/railway_env.sh              # Sync all services
./scripts/railway_env.sh api          # Sync API vars only
./scripts/railway_env.sh mcp          # Sync MCP server vars only
./scripts/railway_env.sh mcp api      # Sync MCP + API
```

The script reads `# [service]` section markers in `.env.railway` to route each variable to the correct Railway service. Variables are set with `--skip-deploys` to avoid triggering a deploy per variable. Redeploy affected services after syncing:

```bash
./scripts/railway_redeploy.sh mcp api
```

### Section markers

`.env.railway` uses `# [service]` comments to associate variables with Railway services:

```bash
# [mcp] — ibmi-mcp-server
DB2i_HOST=my-ibmi.example.com
LOG_LEVEL=error

# [api] — ixora
ANTHROPIC_API_KEY=sk-ant-***
LOG_LEVEL=ERROR
```

Variables before any marker default to the `api` service. The `# [deploy]` section is skipped by `railway_env.sh` — those flags are only read by `railway_up.sh`.

### What not to sync

Variables set once by `railway_up.sh` as Railway service references should **not** be in `.env.railway`:

- `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` (Railway pgvector references)
- `MCP_URL`, `MCP_UPSTREAM_URL`, `RAG_API_URL` (Railway internal DNS references)
- `RAILWAY_DOCKERFILE_PATH`, `PORT`, `RUNTIME_ENV`, `WAIT_FOR_DB`
- All `RAILWAY_*` auto-injected variables

## Redeploying Services

The `ixora` API auto-deploys on commits to main. For other services:

```bash
./scripts/railway_redeploy.sh mcp              # Redeploy MCP server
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
railway up --service ibmi-mcp-server -d
railway logs --service ixora
railway domain --service ixora
```

## Files

| File | Purpose |
|------|---------|
| `Dockerfile.mcp` | MCP server image (extends `ghcr.io/ibm/ibmi-mcp-server`, adds RSA key entrypoint) |
| `Dockerfile.railway` | API image (Python 3.12) |
| `Dockerfile.system-ui` | System UI image (Node build → nginx) |
| `Dockerfile.opensearch` | OpenSearch with baked-in knowledge base snapshot |
| `Dockerfile.rag` | RAG API with baked-in embedding model |
| `scripts/entrypoint.mcp.sh` | Decodes base64 RSA keys from env vars to files at startup |
| `scripts/entrypoint.railway.sh` | Waits for DB, then starts uvicorn |
| `scripts/entrypoint.opensearch.sh` | Starts OpenSearch, restores snapshot on first boot |
| `railway.json` | Railway build/deploy config (Dockerfile selected per service via `RAILWAY_DOCKERFILE_PATH`) |
| `scripts/railway_up.sh` | One-shot deploy script (single-instance) |
| `scripts/railway_multi_up.sh` | One-shot deploy script (multi-instance) |
| `scripts/railway_redeploy.sh` | Redeploy one or more services from local code |
| `scripts/railway_env.sh` | Sync `.env.railway` variables to Railway services |
| `example.env.railway` | Production environment template for Railway |

## Environment Variables Reference

### MCP Server (`ibmi-mcp-server`)

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.mcp`) | Selects MCP Dockerfile |
| `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS`, `DB2_PORT` | `.env` | IBM i connection (shared mode) |
| `MCP_TRANSPORT_TYPE` | Static (`http`) | HTTP transport mode |
| `TOOLS_YAML_PATH` | Static (`/usr/src/app/tools`) | Tool definitions directory |
| `MCP_RATE_LIMIT_ENABLED` | Static (`true`) | Rate limiting on |
| `MCP_RATE_LIMIT_MAX_REQUESTS` | Static (`5000`) | Max requests per window |
| `MCP_RATE_LIMIT_WINDOW_MS` | Static (`60000`) | Rate limit window (ms) |
| `LOG_LEVEL` | Static (`error`) | MCP server log level |
| `IBMI_HTTP_AUTH_ENABLED` | Conditional | `true` when `MCP_AUTH_MODE=ibmi` |
| `IBMI_AUTH_KEY_ID` | Conditional | Key ID for token verification (default: `ixora`) |
| `IBMI_AUTH_PRIVATE_KEY_B64` | Conditional | Base64 RSA private key (decoded by entrypoint) |
| `IBMI_AUTH_PUBLIC_KEY_B64` | Conditional | Base64 RSA public key (decoded by entrypoint) |

### API (`ixora`)

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.railway`) | Selects API Dockerfile |
| `AGENTOS_APP` | Static (optional) | Uvicorn app target. Default: `app.main:app`. Set to `app.multi_main:app` for multi-instance |
| `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASS`, `DB_DATABASE` | Railway pgvector | PostgreSQL connection |
| `DB_DRIVER` | Static | `postgresql+psycopg` |
| `MCP_URL` | Railway reference | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010/mcp` |
| `MCP_UPSTREAM_URL` | Railway reference | `http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010` |
| `ANTHROPIC_API_KEY` | `.env` | Claude API access |
| `AUTH_ENABLED` | `.env` (optional) | Enable API key authentication |
| `AUTH_MASTER_KEY` | `.env` (optional) | Admin API key |
| `AUTH_ENCRYPTION_KEY` | `.env` (optional) | Fernet key for credential encryption |
| `MCP_AUTH_MODE` | `.env` (optional) | `ibmi` for per-user credential exchange |
| `CORS_ORIGINS` | `.env` (optional) | Comma-separated allowed origins (include `https://os.agno.com` for Agno UI) |
| `PARALLEL_API_KEY` | `.env` (optional) | Parallel.ai web research (keyless fallback if unset) |
| `SLACK_TOKEN` | `.env` (optional) | Slack integration |
| `RAG_API_URL` | Railway reference (optional) | `http://${{rag-api.RAILWAY_PRIVATE_DOMAIN}}:8000` |
| `LOG_LEVEL` | Static (`ERROR`) | Agno + uvicorn log level |
| `WAIT_FOR_DB` | Static (`True`) | Wait for PostgreSQL before starting |
| `RUNTIME_ENV` | Static (`prd`) | Production mode |

### System UI (`system-ui`)

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.system-ui`) | Selects System UI Dockerfile |
| `VITE_API_URL` | Manual (build-time) | AgentOS API URL — baked into the SPA at build time |

### OpenSearch (`opensearch`) — `DEPLOY_RAG=true`

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.opensearch`) | Selects OpenSearch Dockerfile |

### RAG API (`rag-api`) — `DEPLOY_RAG=true`

| Variable | Source | Purpose |
|----------|--------|---------|
| `RAILWAY_DOCKERFILE_PATH` | Static (`Dockerfile.rag`) | Selects RAG API Dockerfile |
| `OPENSEARCH_HOST` | Railway reference | `${{opensearch.RAILWAY_PRIVATE_DOMAIN}}` |
| `OPENSEARCH_PORT` | Static (`9200`) | OpenSearch HTTP port |
| `OPENSEARCH_INDEX` | Static (`ibmi-docs`) | Index name for document retrieval |
| `MODEL_PATH` | Static (`/models/all-MiniLM-L6-v2`) | Baked-in embedding model path |

## Multi-Instance Endpoints

| Endpoint | Auth | Description |
|----------|------|-------------|
| `GET /healthz` | No | Health check, returns `instances_count` |
| `GET /instances` | Yes | List all mounted instances with their configs |
| `GET /<instance>/agents` | Yes | List agents for a specific instance |
| `GET /<instance>/teams` | Yes | List teams for a specific instance |

## Logging

Railway has a 500 logs/sec rate limit. Both services are configured to minimize log output:

- API: `LOG_LEVEL=ERROR` + `--log-level error` for uvicorn
- MCP server: `LOG_LEVEL=error`

To change temporarily:

```bash
railway variables --set "LOG_LEVEL=INFO" --service ixora
railway variables --set "LOG_LEVEL=info" --service ibmi-mcp-server
```

## Troubleshooting

**502 Bad Gateway** — API still starting. Wait ~30s for database connection and agent initialization.

**Build succeeds but container unchanged** — Check `railway deployment list --service <name>`. If builds show `FAILED`, check build logs: `railway logs --build <deployment-id> --lines 50`. Common causes: `chmod` fails on non-root images (`Operation not permitted`), `mkdir` fails on root-owned directories (`Permission denied`).

**MCP auth 404 (`/api/v1/auth/public-key`)** — RSA keys not decoded. Check entrypoint ran: `railway logs --service ibmi-mcp-server | grep entrypoint`. If missing, the `Dockerfile.mcp` build may have failed — check `railway deployment list --service ibmi-mcp-server` for `FAILED` status.

**Connection not found** — The `X-System-Connection` header should contain just the connection UUID, not `name=uuid`. Example: `-H "X-System-Connection: cbe12237-645a-4ec1-9adc-8eb6a96f5a7e"`.

**System UI / Agno UI "Failed to connect"** — CORS preflight returns 400. Ensure `CORS_ORIGINS` on the ixora service includes all UI origins (system-ui domain + `https://os.agno.com`). For system-ui, also check `VITE_API_URL` points to the correct domain. CORS variable changes trigger auto-redeploy.

**MCP toolkit initialization errors** — Some tools in `tools/*.yaml` may not exist in the current `@ibm/ibmi-mcp-server` release. Non-blocking; affected agents just won't have those tools.

**Rate limit warnings** — If you see `Railway rate limit of 500 logs/sec reached`, lower the log level (see Logging section above).

**MCP server not connecting to IBM i** — Verify `DB2i_HOST`, `DB2i_USER`, `DB2i_PASS` are correct and that Mapepire is running on port 8076.

**OpenSearch OOM** — Override heap with `OPENSEARCH_JAVA_OPTS="-Xms4g -Xmx4g"`. The 118K-chunk knowledge base needs ~4GB heap.

**RAG API can't connect to OpenSearch** — Check `railway logs --service opensearch` to verify snapshot restore completed. Runs automatically on first boot.

**Multi-instance slow startup** — Loading multiple instances takes longer. Railway may return 502 during this window. Increase memory in `railway.json` if needed.

## Deployment Config

### Current Setup

The deployment uses `app/config/deployments/full.yaml` which loads all registered agents, teams, workflows, and knowledge. This is the only config needed while the agent collection is small.

### Future: Multiple Deployment Profiles

As the agent roster grows, author focused deployment configs and mount them as separate instances by adding entries to `app/config/instances.yaml`:

```yaml
instances:
  - id: full
    name: Ixora Full
    mount_path: /full
    deployment_config: app/config/deployments/full.yaml

  - id: security
    name: Ixora Security
    mount_path: /security
    deployment_config: app/config/deployments/custom-security.yaml
```

Each custom deployment config lists specific component keys (same schema as `full.yaml`):

```yaml
# custom-security.yaml — example focused profile
include_dependencies: true
agents:
  - ibmi-security-assistant
teams:
  - multi-system-security
workflows:
  - security-assessment-v2
knowledge: []
```

Component IDs available are listed in `app/config/deployments/manifest.json`, regenerated from `app/registry.py` at every image build. Run `make manifest` to refresh locally.

Override the instances config on Railway:

```bash
railway variables --set "IAASSIST_INSTANCES_CONFIG=app/config/instances.custom.yaml" --service ixora
```

See [deployment.md](deployment.md) for the component registry.
