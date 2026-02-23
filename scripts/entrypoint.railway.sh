#!/bin/bash

############################################################################
#
#    Railway Entrypoint — runs MCP server + AgentOS API in one container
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

# ── Wait for PostgreSQL ──────────────────────────────────────────────────
if [[ "$WAIT_FOR_DB" = true || "$WAIT_FOR_DB" = True ]]; then
    echo -e "    ${DIM}Waiting for database at ${DB_HOST}:${DB_PORT}...${NC}"
    dockerize -wait tcp://$DB_HOST:$DB_PORT -timeout 300s
    echo -e "    ${BOLD}Database ready.${NC}"
    echo ""
fi

# ── Start MCP server in background ───────────────────────────────────────
export MCP_TRANSPORT_TYPE=http
export TOOLS_YAML_PATH=/app/tools
export YAML_ALLOW_DUPLICATE_SOURCES=true
export IBMI_ENABLE_EXECUTE_SQL=true
export MCP_RATE_LIMIT_ENABLED=true
export MCP_RATE_LIMIT_MAX_REQUESTS=5000
export MCP_RATE_LIMIT_WINDOW_MS=60000
export LOG_LEVEL=${LOG_LEVEL:-error}

echo -e "    ${DIM}Starting MCP server on :3010...${NC}"
npx -y @ibm/ibmi-mcp-server@latest > /dev/null 2>&1 &
MCP_PID=$!

# Wait for MCP server to be healthy
echo -e "    ${DIM}Waiting for MCP server...${NC}"
for i in $(seq 1 30); do
    if node -e "fetch('http://localhost:3010/healthz').then(r=>{process.exit(r.ok?0:1)}).catch(()=>{process.exit(1)})" 2>/dev/null; then
        echo -e "    ${BOLD}MCP server ready.${NC}"
        break
    fi
    if [ $i -eq 30 ]; then
        echo -e "    ${BOLD}Warning: MCP server not healthy after 30s, starting API anyway.${NC}"
    fi
    sleep 1
done
echo ""

# ── Start AgentOS API (foreground) ───────────────────────────────────────
echo -e "    ${DIM}Starting AgentOS API on :${PORT:-8000}...${NC}"
echo ""

exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --log-level error
