#!/bin/bash

############################################################################
#
#    Ixora Railway Deployment
#
#    Usage: ./scripts/railway_up.sh
#
#    Prerequisites:
#      - Railway CLI installed
#      - Logged in via `railway login`
#      - Environment vars set (or in .env):
#          ANTHROPIC_API_KEY  - required
#          DB2i_HOST          - IBM i hostname
#          DB2i_USER          - IBM i user profile
#          DB2i_PASS          - IBM i password
#          OS_SECURITY_KEY    - optional, secures the API endpoint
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

echo ""
echo -e "${BOLD}Creating application service...${NC}"
echo ""

# Build variable list
VARS=(
    # PostgreSQL (Railway pgvector references)
    --variables 'DB_USER=${{pgvector.PGUSER}}'
    --variables 'DB_PASS=${{pgvector.PGPASSWORD}}'
    --variables 'DB_HOST=${{pgvector.PGHOST}}'
    --variables 'DB_PORT=${{pgvector.PGPORT}}'
    --variables 'DB_DATABASE=${{pgvector.PGDATABASE}}'
    --variables "DB_DRIVER=postgresql+psycopg"
    --variables "WAIT_FOR_DB=True"

    # IBM i MCP server connection
    --variables "DB2i_HOST=${DB2i_HOST}"
    --variables "DB2i_USER=${DB2i_USER:-${USER}}"
    --variables "DB2i_PASS=${DB2i_PASS}"
    --variables "DB2_PORT=${DB2_PORT:-8076}"

    # API keys
    --variables "ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}"

    # Runtime
    --variables "PORT=8000"
    --variables "RUNTIME_ENV=prd"
    --variables "LOG_LEVEL=ERROR"
)

# Optional: endpoint security
if [[ -n "$OS_SECURITY_KEY" ]]; then
    VARS+=(--variables "OS_SECURITY_KEY=${OS_SECURITY_KEY}")
    echo -e "${DIM}API secured with OS_SECURITY_KEY${NC}"
fi

# Optional: Exa web research
if [[ -n "$EXA_API_KEY" ]]; then
    VARS+=(--variables "EXA_API_KEY=${EXA_API_KEY}")
fi

railway add --service ixora "${VARS[@]}"

echo ""
echo -e "${BOLD}Deploying application...${NC}"
echo ""
railway up --service ixora -d

echo ""
echo -e "${BOLD}Creating domain...${NC}"
echo ""
railway domain --service ixora

echo ""
echo -e "${BOLD}Done.${NC} Domain may take ~5 minutes."
echo -e "${DIM}Logs: railway logs --service ixora${NC}"
if [[ -n "$OS_SECURITY_KEY" ]]; then
    echo -e "${DIM}Auth: Authorization: Bearer <OS_SECURITY_KEY>${NC}"
fi
echo ""
