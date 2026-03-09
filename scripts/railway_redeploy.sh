#!/bin/bash

############################################################################
#
#    Ixora Railway Redeploy
#
#    Rebuild and redeploy one or more Railway services from local code.
#
#    Usage:
#      ./scripts/railway_redeploy.sh <service...>
#      ./scripts/railway_redeploy.sh all
#
#    Services:
#      api          AgentOS API (ixora)
#      mcp          IBM i MCP server
#      system-ui    System UI (admin dashboard)
#      opensearch   OpenSearch (RAG)
#      rag          RAG API
#      all          All of the above
#
#    Examples:
#      ./scripts/railway_redeploy.sh api              # Redeploy API only
#      ./scripts/railway_redeploy.sh mcp api          # Redeploy MCP + API
#      ./scripts/railway_redeploy.sh all              # Redeploy everything
#
#    Options:
#      --restart     Restart instead of rebuild (no code upload)
#
############################################################################

set -e

# Colors
ORANGE='\033[38;5;208m'
DIM='\033[2m'
BOLD='\033[1m'
GREEN='\033[32m'
RED='\033[31m'
NC='\033[0m'

ALL_SERVICES="mcp api system-ui opensearch rag"

# Map friendly name → Railway service name
railway_name() {
    case "$1" in
        api)        echo "ixora" ;;
        mcp)        echo "ibmi-mcp-server" ;;
        system-ui)  echo "system-ui" ;;
        opensearch) echo "opensearch" ;;
        rag)        echo "rag-api" ;;
        *)          echo "" ;;
    esac
}

# Parse args
MODE="up"
SERVICES=""

for arg in "$@"; do
    case "$arg" in
        --restart)  MODE="restart" ;;
        all)        SERVICES="$ALL_SERVICES" ;;
        *)
            rname=$(railway_name "$arg")
            if [[ -z "$rname" ]]; then
                echo -e "${RED}Unknown service: ${arg}${NC}"
                echo "Available: $ALL_SERVICES all"
                exit 1
            fi
            SERVICES="$SERVICES $arg"
            ;;
    esac
done

# Trim leading space
SERVICES=$(echo "$SERVICES" | xargs)

if [[ -z "$SERVICES" ]]; then
    echo -e "${BOLD}Usage:${NC} ./scripts/railway_redeploy.sh <service...>"
    echo ""
    echo "Services:"
    for svc in $ALL_SERVICES; do
        printf "  %-14s → %s\n" "$svc" "$(railway_name "$svc")"
    done
    echo "  all            → all services"
    echo ""
    echo "Options:"
    echo "  --restart      Restart without rebuilding"
    exit 0
fi

# Preflight
if ! command -v railway &> /dev/null; then
    echo -e "${RED}Railway CLI not found.${NC} Install: https://docs.railway.app/guides/cli"
    exit 1
fi

echo ""
echo -e "${ORANGE}${BOLD}Ixora Railway Redeploy${NC}"
echo ""

FAILED=""

for svc in $SERVICES; do
    rname=$(railway_name "$svc")
    echo -e "${BOLD}[$svc]${NC} ${DIM}→ ${rname}${NC}"

    if [[ "$MODE" == "restart" ]]; then
        if railway restart --service "$rname" -y 2>/dev/null; then
            echo -e "  ${GREEN}Restarted${NC}"
        else
            echo -e "  ${RED}Failed${NC}"
            FAILED="$FAILED $svc"
        fi
    else
        if railway up --service "$rname" -d; then
            echo -e "  ${GREEN}Deployed${NC}"
        else
            echo -e "  ${RED}Failed${NC}"
            FAILED="$FAILED $svc"
        fi
    fi
    echo ""
done

FAILED=$(echo "$FAILED" | xargs)

# Summary
if [[ -n "$FAILED" ]]; then
    echo -e "${RED}${BOLD}Failed:${NC} ${FAILED}"
    exit 1
else
    echo -e "${GREEN}${BOLD}All services deployed successfully.${NC}"
fi

echo ""
echo -e "${DIM}Logs:${NC}"
for svc in $SERVICES; do
    echo -e "${DIM}  railway logs --service $(railway_name "$svc")${NC}"
done
echo ""
