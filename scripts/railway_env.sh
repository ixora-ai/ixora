#!/bin/bash

############################################################################
#
#    Sync .env.railway to Railway services
#
#    Usage:
#      ./scripts/railway_env.sh              # Sync all services
#      ./scripts/railway_env.sh api          # Sync API vars only
#      ./scripts/railway_env.sh mcp          # Sync MCP server vars only
#      ./scripts/railway_env.sh mcp api      # Sync MCP + API
#
#    Services:
#      api          AgentOS API (ixora)
#      mcp          IBM i MCP server
#      system-ui    System UI (admin dashboard)
#      opensearch   OpenSearch (RAG)
#      all          All services (default)
#
#    Reads # [service] section markers in .env.railway to route each
#    variable to the correct Railway service. Handles multiline values
#    (PEM keys, etc.). Variables are set with --skip-deploys to avoid
#    triggering a deploy per variable — redeploy manually after syncing.
#
#    The [deploy] section is skipped (those flags are only for railway_up.sh).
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

# Check if a section should be synced (based on filter)
should_sync() {
    local section="$1"
    # Skip deploy section always
    [[ "$section" = "deploy" ]] && return 1
    # No filter = sync all
    [[ -z "$FILTER" ]] && return 0
    # Check if section is in filter
    echo " $FILTER " | grep -q " $section "
}

# Parse args
FILTER=""

for arg in "$@"; do
    case "$arg" in
        all) FILTER="" ;;
        *)
            rname=$(railway_name "$arg")
            if [[ -z "$rname" ]]; then
                echo -e "${RED}Unknown service: ${arg}${NC}"
                echo "Available: api mcp system-ui opensearch rag all"
                exit 1
            fi
            FILTER="$FILTER $arg"
            ;;
    esac
done

FILTER=$(echo "$FILTER" | xargs)

# Preflight
if ! command -v railway &> /dev/null; then
    echo -e "${RED}Railway CLI not found.${NC} Install: https://docs.railway.app/guides/cli"
    exit 1
fi

# Locate env file
ENV_FILE=".env.railway"
if [[ ! -f "$ENV_FILE" ]]; then
    echo -e "${RED}No ${ENV_FILE} found.${NC}"
    echo "Copy example.env.railway to .env.railway and fill in your values."
    exit 1
fi

echo ""
echo -e "${ORANGE}${BOLD}Ixora Railway Env Sync${NC}"
echo ""

# Parse and sync the env file line by line.
# Track the current section via # [service] markers.
# Variables before any marker default to "api".
current_section="api"
current_key=""
current_value=""
total=0
synced_sections=""
last_section_printed=""

sync_var() {
    if [[ -z "$current_key" ]]; then
        return
    fi

    if ! should_sync "$current_section"; then
        return
    fi

    local rname
    rname=$(railway_name "$current_section")
    if [[ -z "$rname" ]]; then
        return
    fi

    # Print section header on first var in section
    if [[ "$current_section" != "$last_section_printed" ]]; then
        if [[ -n "$last_section_printed" ]]; then
            echo ""
        fi
        echo -e "${BOLD}[${current_section}]${NC} ${DIM}→ ${rname}${NC}"
        last_section_printed="$current_section"
    fi

    if echo "$current_value" | railway variable set "$current_key" --stdin --service "$rname" --skip-deploys 2>/dev/null; then
        echo -e "  ${DIM}${current_key}${NC}"
        total=$((total + 1))
        # Track which sections we actually synced
        if ! echo " $synced_sections " | grep -q " $current_section "; then
            synced_sections="$synced_sections $current_section"
        fi
    else
        echo -e "  ${RED}${current_key} — failed${NC}"
    fi
}

while IFS= read -r line || [[ -n "$line" ]]; do
    # Section marker: # [service] or # [service] — description
    if echo "$line" | grep -qE '^#[[:space:]]*\[[a-zA-Z0-9_-]+\]'; then
        sync_var
        current_key=""
        current_value=""
        current_section=$(echo "$line" | sed -E 's/^#[[:space:]]*\[([a-zA-Z0-9_-]+)\].*/\1/')
        continue
    fi

    # Skip empty lines and comments
    if [[ -z "$line" ]] || echo "$line" | grep -qE '^[[:space:]]*#'; then
        continue
    fi

    # New KEY=VALUE line
    if echo "$line" | grep -qE '^[A-Za-z_][A-Za-z0-9_]*='; then
        sync_var
        current_key="${line%%=*}"
        current_value="${line#*=}"
        # Strip surrounding quotes
        current_value="${current_value%\"}"
        current_value="${current_value#\"}"
        current_value="${current_value%\'}"
        current_value="${current_value#\'}"
    else
        # Continuation of a multiline value
        if [[ -n "$current_key" ]]; then
            current_value="${current_value}
${line}"
        fi
    fi
done < "$ENV_FILE"

# Flush last variable
sync_var

synced_sections=$(echo "$synced_sections" | xargs)

echo ""

if [[ $total -eq 0 ]]; then
    echo -e "${RED}No variables synced.${NC}"
    if [[ -n "$FILTER" ]]; then
        echo -e "${DIM}Check that [${FILTER}] sections exist in ${ENV_FILE}${NC}"
    else
        echo -e "${DIM}Check that ${ENV_FILE} has uncommented variables${NC}"
    fi
    exit 1
fi

echo -e "${GREEN}${BOLD}Done.${NC} Synced ${total} variable(s) to: ${synced_sections}"
echo ""
echo -e "${DIM}Variables were set with --skip-deploys. Redeploy affected services:${NC}"
for svc in $synced_sections; do
    echo -e "${DIM}  ./scripts/railway_redeploy.sh ${svc}${NC}"
done
echo ""
