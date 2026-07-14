# First Deployment

Step-by-step guide for deploying Ixora to Railway for the first time.

## Prerequisites

- Railway CLI installed and logged in (`railway login`)
- IBM i system with Mapepire running on port 8076
- Anthropic API key

## Steps

### 1. Configure environment

```bash
cp example.env.railway .env.railway
```

Set at minimum in `.env.railway`:

```bash
# [mcp] section
DB2i_HOST=your-ibmi-hostname
DB2i_USER=your-ibmi-user
DB2i_PASS=your-ibmi-password

# [api] section
ANTHROPIC_API_KEY=sk-ant-***
```

Optional — enable auth before first deploy:

```bash
# [api] section
AUTH_ENABLED=true
AUTH_MASTER_KEY=ixr_your-key-here

# [deploy] section
DEPLOY_SYSTEM_UI=true
```

### 2. Deploy

```bash
./scripts/railway_up.sh
```

The script:
1. Creates a Railway project named `ixora`
2. Deploys PgVector database (template `3jJFCA`)
3. Creates MCP server service with IBM i connection vars
4. Creates API service with Railway pgvector references and API keys
5. Creates a public domain for the API
6. Optionally deploys System UI and RAG services

### 3. Verify

```bash
# Health check
curl -s https://<domain>.up.railway.app/healthz
# {"status":"ok","instances_count":1}

# List agents (if auth enabled)
curl -s -H "Authorization: Bearer <AUTH_MASTER_KEY>" \
  https://<domain>.up.railway.app/full/agents
```

### 4. Post-deploy setup

#### System UI

If `DEPLOY_SYSTEM_UI=true` was set, configure CORS and the API URL:

```bash
# Get the domains
railway service status --all

# Point system-ui at the API
railway variable set "VITE_API_URL=https://ixora.up.railway.app" --service system-ui
./scripts/railway_redeploy.sh system-ui

# Allow system-ui in CORS
railway variable set "CORS_ORIGINS=https://ixora-system-admin-ui.up.railway.app,https://os.agno.com" --service ixora
```

#### Multi-user auth

```bash
uv run setup-auth --railway
# Copy the printed Railway CLI commands to set variables on both services
./scripts/railway_redeploy.sh mcp api
```

### Multi-instance mode

Use `./scripts/railway_multi_up.sh` instead. Sets `AGENTOS_APP=app.multi_main:app` for path-based routing.

Switch modes later:

```bash
# Single → Multi
railway variable set "AGENTOS_APP=app.multi_main:app" --service ixora
./scripts/railway_redeploy.sh api

# Multi → Single
railway variable set "AGENTOS_APP=app.main:app" --service ixora
./scripts/railway_redeploy.sh api
```
