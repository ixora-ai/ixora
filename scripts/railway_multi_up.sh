#!/bin/bash

############################################################################
#
#    Ixora Railway Deployment — Multi-Instance Mode
#
#    Usage: ./scripts/railway_multi_up.sh
#
#    Deploys AgentOS with all 5 deployment profiles mounted under one app:
#      /full            → full.yaml (all 24 agents)
#      /triage          → triage.yaml (master triage team)
#      /operations      → operations.yaml (ops team + workflows)
#      /security        → security.yaml (security team)
#      /data-platform   → data-platform.yaml (database team)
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
#          OPENAI_API_KEY     - optional, used for embeddings
#          SLACK_TOKEN        - optional, enables Slack tools for agents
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
    --variables "MCP_RATE_LIMIT_ENABLED=true"
    --variables "MCP_RATE_LIMIT_MAX_REQUESTS=5000"
    --variables "MCP_RATE_LIMIT_WINDOW_MS=60000"
    --variables "LOG_LEVEL=error"
)

railway add --service ibmi-mcp-server "${MCP_VARS[@]}"

echo ""
echo -e "${BOLD}Deploying MCP server...${NC}"
echo ""
railway up --service ibmi-mcp-server -d

echo ""
echo -e "${DIM}Waiting 15s for MCP server...${NC}"
sleep 15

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

railway add --service ixora "${API_VARS[@]}"

echo ""
echo -e "${BOLD}Deploying application (multi-instance)...${NC}"
echo ""
railway up --service ixora -d

echo ""
echo -e "${BOLD}Creating domain...${NC}"
echo ""
railway domain --service ixora

echo ""
echo -e "${BOLD}Done.${NC} Domain may take ~5 minutes."
echo ""
echo -e "${BOLD}Multi-instance endpoints:${NC}"
echo -e "${DIM}  GET /healthz          → Health check (instances_count: 5)${NC}"
echo -e "${DIM}  GET /instances        → List all mounted instances${NC}"
echo -e "${DIM}  GET /full/agents      → Full deployment agents${NC}"
echo -e "${DIM}  GET /triage/agents    → Triage team agents${NC}"
echo -e "${DIM}  GET /operations/agents → Operations team agents${NC}"
echo -e "${DIM}  GET /security/agents  → Security team agents${NC}"
echo -e "${DIM}  GET /data-platform/agents → Data platform agents${NC}"
echo ""
echo -e "${DIM}Logs:${NC}"
echo -e "${DIM}  railway logs --service ibmi-mcp-server${NC}"
echo -e "${DIM}  railway logs --service ixora${NC}"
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
