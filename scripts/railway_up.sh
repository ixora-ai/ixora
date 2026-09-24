#!/bin/bash

############################################################################
#
#    Ixora Railway Deployment (internal test)
#
#    Usage: ./scripts/railway_up.sh
#
#    Deploys Postgres (pgvector) and the AgentOS API into the linked
#    Railway environment, creating the "ixora" project first when this
#    directory is not linked. For another environment of the same project,
#    create and link it first:
#
#      railway environment new v1 && railway environment link v1
#
#    Safe to re-run: it keeps Postgres, volumes and the domain, re-applies
#    the API's variables (including every key in .env.railway), and uploads
#    this checkout again.
#
#    Prerequisites:
#      - Railway CLI 5.28+ logged in (`railway login`), jq 1.6+, openssl
#      - Optional: .env.railway (see example.env.railway). Model keys can
#        also be stored after sign-in with `ixora secrets set`.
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

# Every variable in .env.railway goes to the API
FILE_KEYS=()
if [[ -f .env.railway ]]; then
    set -a
    source .env.railway
    set +a
    while IFS= read -r key; do
        FILE_KEYS+=("$key")
    done < <(grep -oE '^[A-Za-z_][A-Za-z0-9_]*=' .env.railway | tr -d '=')
    echo -e "${DIM}Loaded .env.railway${NC}"
fi

# Preflight
for cmd in railway jq openssl; do
    if ! command -v "$cmd" &> /dev/null; then
        echo "$cmd not found."
        exit 1
    fi
done

if ! railway status --json &> /dev/null; then
    echo -e "${BOLD}Initializing project...${NC}"
    echo ""
    railway init -n "ixora"
fi
ENV_ID=$(railway environment list --json | jq -r '.environments[] | select(.isLinked) | .id')

# {"KEY": {"value": "..."}} from KEY=VALUE arguments, for a config patch.
variables() {
    jq -n '[$ARGS.positional[] | capture("^(?<k>[A-Za-z_][A-Za-z0-9_]*)=(?<v>.*)$"; "m") | {(.k): {value: .v}}] | add // {}' --args "$@"
}

# True when the linked environment has <service>.
has_instance() {
    railway service list --json | jq -e --arg n "$1" 'any(.[]; .name == $n)' > /dev/null
}

# Applies a config patch to <service> in the linked environment and prints
# its ID. Service names are unique per project, so a service that another
# environment already has gets an instance here, not a second service.
# `railway environment edit` refuses services the environment does not have
# yet; the API's patch creates the instance.
apply_service() {
    local name="$1" config="$2" id
    id=$(railway status --json | jq -r --arg n "$name" '.services.edges[].node | select(.name == $n) | .id')
    if [[ -z "$id" ]]; then
        id=$(railway add --service "$name" --json | jq -r '.serviceId')
    fi
    railway api 'mutation($e: String!, $p: EnvironmentConfig!) { environmentPatchCommit(environmentId: $e, patch: $p, commitMessage: "railway_up.sh") }' \
        --variables "$(jq -n --arg e "$ENV_ID" --arg id "$id" --argjson c "$config" '{e: $e, p: {services: {($id): $c}}}')" 2> /dev/null \
        | jq -e '.data.environmentPatchCommit' > /dev/null \
        || { echo "Could not configure ${name}." >&2; exit 1; }
    echo "$id"
}

# Attaches a volume to <service> at <path> unless one is mounted there.
ensure_volume() {
    local name="$1" id="$2" path="$3"
    if ! railway service list --json \
        | jq -e --arg n "$name" --arg p "$path" 'any(.[]; .name == $n and any(.volumes[]?; .mountPath == $p))' > /dev/null; then
        railway volume --service "$id" add --mount-path "$path" > /dev/null
    fi
}

# ── Postgres ───────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}Deploying Postgres (pgvector)...${NC}"
echo ""

if has_instance pgvector; then
    # Postgres keeps the password it was initialized with; never reset it.
    echo -e "${DIM}pgvector already runs in this environment${NC}"
else
    # Reached over private networking only; no public TCP proxy.
    PG_VARS=$(variables POSTGRES_USER=ai POSTGRES_DB=ai "POSTGRES_PASSWORD=$(openssl rand -hex 24)")
    PG_ID=$(apply_service pgvector "{\"source\":{\"image\":\"pgvector/pgvector:pg18\"},\"variables\":$PG_VARS}")
    ensure_volume pgvector "$PG_ID" /var/lib/postgresql
fi

# ── API ────────────────────────────────────────────────────────────────────
echo ""
echo -e "${BOLD}Configuring the API...${NC}"
echo ""

API_VARS=()
for key in "${FILE_KEYS[@]}"; do
    API_VARS+=("${key}=${!key}")
done

# The script's wiring comes last, so it wins over .env.railway.
API_VARS+=(
    # The release image, the same one `ixora stack` runs
    RAILWAY_DOCKERFILE_PATH=Dockerfile

    # Railway mounts volumes root-owned; the image's non-root user could not
    # write the vault key to /data.
    RAILWAY_RUN_UID=0

    # PostgreSQL over private networking
    'DB_HOST=${{pgvector.RAILWAY_PRIVATE_DOMAIN}}'
    DB_PORT=5432
    'DB_USER=${{pgvector.POSTGRES_USER}}'
    'DB_PASS=${{pgvector.POSTGRES_PASSWORD}}'
    'DB_DATABASE=${{pgvector.POSTGRES_DB}}'
    WAIT_FOR_DB=True

    # Railway routes the domain and the health check to PORT; the scheduler
    # calls the API on 127.0.0.1:8000.
    PORT=8000
    IXORA_SCHEDULER=true

    # Railway's edge proxy is the only way in: trust its client IPs, and let
    # /mcp answer on the public domain.
    'FORWARDED_ALLOW_IPS=*'
    'IXORA_MCP_ALLOWED_HOSTS=${{RAILWAY_PUBLIC_DOMAIN}}'
)

# Railway's start command replaces the image's ENTRYPOINT, so it names the
# entrypoint (which waits for Postgres) before uvicorn. Uvicorn logs errors
# only: Railway drops logs above 500 lines per second.
API_CONFIG=$(jq -n --argjson v "$(variables "${API_VARS[@]}")" '{
    variables: $v,
    deploy: {
        startCommand: "/app/scripts/entrypoint.sh uvicorn app.main:app --host 0.0.0.0 --port 8000 --log-level error",
        healthcheckPath: "/health"
    }
}')
API_ID=$(apply_service ixora "$API_CONFIG")

# The vault key file (/data/ixora-vault.key) must survive redeploys.
ensure_volume ixora "$API_ID" /data

if railway domain list --service ixora --json | jq -e '.domains | length == 0' > /dev/null; then
    railway domain --service ixora --port 8000
fi

echo ""
echo -e "${BOLD}Deploying the API...${NC}"
echo ""
railway up --service ixora -d -m "railway_up.sh"

echo ""
echo -e "${BOLD}Done.${NC} The build takes about 5 minutes."
echo -e "${DIM}  railway deployment list --service ixora${NC}"
echo -e "${DIM}  railway logs --service ixora${NC}"
echo -e "${DIM}First admin: docs/railway.md, Deploy step 5${NC}"
echo ""
