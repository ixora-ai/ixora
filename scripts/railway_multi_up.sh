#!/bin/bash

############################################################################
#
#    Ixora Railway Deployment — Multi-Instance Mode
#
#    Usage: ./scripts/railway_multi_up.sh
#
#    Deploys AgentOS in multi-instance mode. Currently one full instance;
#    add more instances in app/config/instances.yaml as the agent roster grows.
#
#    Prerequisites:
#      - Railway CLI installed
#      - Logged in via `railway login`
#      - Environment vars set (or in .env):
#          ANTHROPIC_API_KEY  - required
#          DB2i_HOST          - IBM i hostname
#          DB2i_USER          - IBM i user profile
#          DB2i_PASS          - IBM i password
#          OS_SECURITY_KEY    - optional, legacy single-token auth
#          AUTH_MASTER_KEY    - optional, bootstraps API key auth (recommended)
#          AUTH_RATE_LIMIT    - optional, rate limit (default: 100/60)
#          MCP_AUTH_MODE      - set to "ibmi" for multi-user IBM i auth
#          AUTH_ENCRYPTION_KEY - required when MCP_AUTH_MODE=ibmi
#          IBMI_AUTH_KEY_ID   - optional, key ID for MCP auth (default: ixora)
#          IBMI_AUTH_PRIVATE_KEY_B64 - required when MCP_AUTH_MODE=ibmi
#          IBMI_AUTH_PUBLIC_KEY_B64  - required when MCP_AUTH_MODE=ibmi
#          OPENAI_API_KEY     - optional, used for embeddings
#          SLACK_TOKEN        - optional, enables Slack tools for agents
#          DEPLOY_RAG         - set to "true" to deploy OpenSearch + RAG API
#          DEPLOY_SYSTEM_UI   - set to "true" to deploy System UI dashboard
#
############################################################################

set -e

# Colors
ORANGE='\033[38;5;208m'
DIM='\033[2m'
BOLD='\033[1m'
NC='\033[0m'

echo ""
echo -e "${ORANGE}"
cat << 'BANNER'
    ██╗██╗  ██╗ ██████╗ ██████╗  █████╗
    ██║╚██╗██╔╝██╔═══██╗██╔══██╗██╔══██╗
    ██║ ╚███╔╝ ██║   ██║██████╔╝███████║
    ██║ ██╔██╗ ██║   ██║██╔══██╗██╔══██║
    ██║██╔╝ ██╗╚██████╔╝██║  ██║██║  ██║
    ╚═╝╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═╝
BANNER
echo -e "${NC}"
echo -e "    ${BOLD}Multi-Instance Mode${NC}"
echo ""

# Load .env if it exists
if [[ -f .env ]]; then
    set -a
    source .env
    set +a
    echo -e "${DIM}Loaded .env${NC}"
fi

# Preflight
if ! command -v railway &> /dev/null; then
    echo "Railway CLI not found. Install: https://docs.railway.app/guides/cli"
    exit 1
fi

if [[ -z "$ANTHROPIC_API_KEY" ]]; then
    echo "ANTHROPIC_API_KEY not set."
    exit 1
fi

if [[ -z "$DB2i_HOST" ]]; then
    echo "DB2i_HOST not set."
    exit 1
fi

echo -e "${BOLD}Initializing project...${NC}"
echo ""
railway init -n "ixora"

echo ""
echo -e "${BOLD}Deploying PgVector database...${NC}"
echo ""
railway deploy -t 3jJFCA

echo ""
echo -e "${DIM}Waiting 10s for database...${NC}"
sleep 10

# ── Deploy MCP server service ──────────────────────────────────────────────
echo ""
echo -e "${BOLD}Creating MCP server service...${NC}"
echo ""

MCP_VARS=(
    # Build
    --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.mcp"

    # IBM i connection
    --variables "DB2i_HOST=${DB2i_HOST}"
    --variables "DB2i_USER=${DB2i_USER:-${USER}}"
    --variables "DB2i_PASS=${DB2i_PASS}"
    --variables "DB2_PORT=${DB2_PORT:-8076}"

    # MCP server config
    --variables "MCP_TRANSPORT_TYPE=http"
    --variables "MCP_SESSION_MODE=stateless"
    --variables "TOOLS_YAML_PATH=/usr/src/app/tools"
    --variables "YAML_ALLOW_DUPLICATE_SOURCES=true"
    --variables "IBMI_ENABLE_EXECUTE_SQL=true"
    --variables "IBMI_ENABLE_DEFAULT_TOOLS=true"
    --variables "MCP_RATE_LIMIT_ENABLED=true"
    --variables "MCP_RATE_LIMIT_MAX_REQUESTS=5000"
    --variables "MCP_RATE_LIMIT_WINDOW_MS=60000"
    --variables "LOG_LEVEL=error"
)

# Optional: Multi-user IBM i auth (per-request credentials)
if [[ "$MCP_AUTH_MODE" = "ibmi" ]]; then
    MCP_VARS+=(--variables "IBMI_HTTP_AUTH_ENABLED=true")
    MCP_VARS+=(--variables "IBMI_AUTH_KEY_ID=${IBMI_AUTH_KEY_ID:-ixora}")
    MCP_VARS+=(--variables "IBMI_AUTH_PRIVATE_KEY_PATH=/secrets/private.pem")
    MCP_VARS+=(--variables "IBMI_AUTH_PUBLIC_KEY_PATH=/secrets/public.pem")
    MCP_VARS+=(--variables "IBMI_AUTH_ALLOW_HTTP=true")
    MCP_VARS+=(--variables "IBMI_AUTH_PRIVATE_KEY_B64=${IBMI_AUTH_PRIVATE_KEY_B64}")
    MCP_VARS+=(--variables "IBMI_AUTH_PUBLIC_KEY_B64=${IBMI_AUTH_PUBLIC_KEY_B64}")
    echo -e "${DIM}MCP server configured for multi-user auth${NC}"
fi

railway add --service ibmi-mcp-server "${MCP_VARS[@]}"

echo ""
echo -e "${BOLD}Deploying MCP server...${NC}"
echo ""
railway up --service ibmi-mcp-server -d

echo ""
echo -e "${DIM}Waiting 15s for MCP server...${NC}"
sleep 15

# ── Deploy OpenSearch + RAG API (optional) ─────────────────────────────────
if [[ "$DEPLOY_RAG" = "true" ]]; then
    echo ""
    echo -e "${BOLD}Creating OpenSearch service...${NC}"
    echo ""

    OS_VARS=(
        --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.opensearch"
    )

    railway add --service opensearch "${OS_VARS[@]}"

    echo ""
    echo -e "${BOLD}Deploying OpenSearch...${NC}"
    echo ""
    railway up --service opensearch -d

    echo ""
    echo -e "${DIM}Waiting 60s for OpenSearch + snapshot restore...${NC}"
    sleep 60

    echo ""
    echo -e "${BOLD}Creating RAG API service...${NC}"
    echo ""

    RAG_VARS=(
        --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.rag"
        --variables 'OPENSEARCH_HOST=${{opensearch.RAILWAY_PRIVATE_DOMAIN}}'
        --variables "OPENSEARCH_PORT=9200"
        --variables "OPENSEARCH_INDEX=ibmi-docs"
        --variables "MODEL_PATH=/models/all-MiniLM-L6-v2"
        --variables "LOG_LEVEL=INFO"
    )

    railway add --service rag-api "${RAG_VARS[@]}"

    echo ""
    echo -e "${BOLD}Deploying RAG API...${NC}"
    echo ""
    railway up --service rag-api -d

    echo ""
    echo -e "${DIM}Waiting 30s for RAG API...${NC}"
    sleep 30
fi

# ── Deploy application service (multi-instance) ─────────────────────────────
echo ""
echo -e "${BOLD}Creating application service (multi-instance)...${NC}"
echo ""

API_VARS=(
    # Build
    --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.railway"

    # Multi-instance mode
    --variables "AGENTOS_APP=app.multi_main:app"

    # PostgreSQL (Railway pgvector references)
    --variables 'DB_USER=${{pgvector.PGUSER}}'
    --variables 'DB_PASS=${{pgvector.PGPASSWORD}}'
    --variables 'DB_HOST=${{pgvector.PGHOST}}'
    --variables 'DB_PORT=${{pgvector.PGPORT}}'
    --variables 'DB_DATABASE=${{pgvector.PGDATABASE}}'
    --variables "DB_DRIVER=postgresql+psycopg"
    --variables "WAIT_FOR_DB=True"

    # MCP server (Railway service reference)
    --variables 'MCP_URL=http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010/mcp'
    --variables 'MCP_UPSTREAM_URL=http://${{ibmi-mcp-server.RAILWAY_PRIVATE_DOMAIN}}:3010'

    # API keys
    --variables "ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}"

    # Runtime
    --variables "PORT=8000"
    --variables "RUNTIME_ENV=prd"
    --variables "LOG_LEVEL=ERROR"
)

# Optional: endpoint security (legacy single-token)
if [[ -n "$OS_SECURITY_KEY" ]]; then
    API_VARS+=(--variables "OS_SECURITY_KEY=${OS_SECURITY_KEY}")
    echo -e "${DIM}API secured with OS_SECURITY_KEY (legacy)${NC}"
fi

# Optional: API key authentication (recommended)
if [[ -n "$AUTH_MASTER_KEY" ]]; then
    API_VARS+=(--variables "AUTH_ENABLED=true")
    API_VARS+=(--variables "AUTH_MASTER_KEY=${AUTH_MASTER_KEY}")
    if [[ -n "$AUTH_RATE_LIMIT" ]]; then
        API_VARS+=(--variables "AUTH_RATE_LIMIT=${AUTH_RATE_LIMIT}")
    fi
    echo -e "${DIM}API secured with API key auth${NC}"
fi

# Optional: Multi-user IBM i auth (per-request credentials)
if [[ "$MCP_AUTH_MODE" = "ibmi" ]]; then
    API_VARS+=(--variables "MCP_AUTH_MODE=ibmi")
    API_VARS+=(--variables "AUTH_ENCRYPTION_KEY=${AUTH_ENCRYPTION_KEY}")
    API_VARS+=(--variables "IBMI_AUTH_KEY_ID=${IBMI_AUTH_KEY_ID:-ixora}")
    echo -e "${DIM}API configured for multi-user IBM i auth${NC}"
fi

# Optional: OpenAI (embeddings)
if [[ -n "$OPENAI_API_KEY" ]]; then
    API_VARS+=(--variables "OPENAI_API_KEY=${OPENAI_API_KEY}")
fi

# Optional: Exa web research
if [[ -n "$EXA_API_KEY" ]]; then
    API_VARS+=(--variables "EXA_API_KEY=${EXA_API_KEY}")
fi

# Optional: Slack integration
if [[ -n "$SLACK_TOKEN" ]]; then
    API_VARS+=(--variables "SLACK_TOKEN=${SLACK_TOKEN}")
fi

# Optional: RAG API (Knowledge Agent)
if [[ "$DEPLOY_RAG" = "true" ]]; then
    API_VARS+=(--variables 'RAG_API_URL=http://${{rag-api.RAILWAY_PRIVATE_DOMAIN}}:8000')
fi

railway add --service ixora "${API_VARS[@]}"

echo ""
echo -e "${BOLD}Deploying application (multi-instance)...${NC}"
echo ""
railway up --service ixora -d

echo ""
echo -e "${BOLD}Creating domain...${NC}"
echo ""
railway domain --service ixora

# ── Deploy System UI (optional) ───────────────────────────────────────────
if [[ "$DEPLOY_SYSTEM_UI" = "true" ]]; then
    echo ""
    echo -e "${BOLD}Creating System UI service...${NC}"
    echo ""

    SUI_VARS=(
        --variables "RAILWAY_DOCKERFILE_PATH=Dockerfile.system-ui"
    )

    railway add --service system-ui "${SUI_VARS[@]}"

    echo ""
    echo -e "${BOLD}Deploying System UI...${NC}"
    echo ""
    railway up --service system-ui -d

    echo ""
    echo -e "${BOLD}Creating System UI domain...${NC}"
    echo ""
    railway domain --service system-ui

    echo ""
    echo -e "${DIM}Set VITE_API_URL on system-ui to point at the ixora API domain:${NC}"
    echo -e "${DIM}  railway variables --set \"VITE_API_URL=https://<ixora-domain>.up.railway.app\" --service system-ui${NC}"
    echo -e "${DIM}  railway up --service system-ui -d${NC}"
fi

echo ""
echo -e "${BOLD}Done.${NC} Domain may take ~5 minutes."
echo ""
echo -e "${BOLD}Multi-instance endpoints:${NC}"
echo -e "${DIM}  GET /healthz          → Health check${NC}"
echo -e "${DIM}  GET /instances        → List all mounted instances${NC}"
echo -e "${DIM}  GET /full/agents      → Full deployment agents${NC}"
echo ""
echo -e "${DIM}Logs:${NC}"
echo -e "${DIM}  railway logs --service ibmi-mcp-server${NC}"
echo -e "${DIM}  railway logs --service ixora${NC}"
if [[ "$DEPLOY_SYSTEM_UI" = "true" ]]; then
    echo -e "${DIM}  railway logs --service system-ui${NC}"
fi
if [[ "$DEPLOY_RAG" = "true" ]]; then
    echo -e "${DIM}  railway logs --service opensearch${NC}"
    echo -e "${DIM}  railway logs --service rag-api${NC}"
fi
if [[ -n "$AUTH_MASTER_KEY" ]]; then
    echo -e "${DIM}Auth: Authorization: Bearer <AUTH_MASTER_KEY>${NC}"
elif [[ -n "$OS_SECURITY_KEY" ]]; then
    echo -e "${DIM}Auth: Authorization: Bearer <OS_SECURITY_KEY>${NC}"
fi
echo ""
echo -e "${BOLD}Rollback to single-instance:${NC}"
echo -e "${DIM}  railway variables --set \"AGENTOS_APP=app.main:app\" --service ixora${NC}"
echo -e "${DIM}  railway up --service ixora -d${NC}"
echo ""
