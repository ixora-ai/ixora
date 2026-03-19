#!/bin/sh
# ixora.sh — Self-contained deployment script for Ixora AI agents on IBM i
# https://github.com/ibmi-agi/ixora
#
# Usage: ixora.sh [command] [options]
# Run with --help for full usage information.

set -e

IXORA_DIR="$HOME/.ixora"
COMPOSE_FILE="$IXORA_DIR/docker-compose.yml"
ENV_FILE="$IXORA_DIR/.env"
SCRIPT_VERSION="0.0.1"
HEALTH_TIMEOUT=30

# ---------------------------------------------------------------------------
# Color / formatting helpers
# ---------------------------------------------------------------------------
if [ -t 1 ]; then
    RED=$(printf '\033[0;31m')
    GREEN=$(printf '\033[0;32m')
    YELLOW=$(printf '\033[1;33m')
    BLUE=$(printf '\033[0;34m')
    CYAN=$(printf '\033[0;36m')
    BOLD=$(printf '\033[1m')
    DIM=$(printf '\033[2m')
    RESET=$(printf '\033[0m')
else
    RED='' GREEN='' YELLOW='' BLUE='' CYAN='' BOLD='' DIM='' RESET=''
fi

info()    { printf "${BLUE}==>${RESET} ${BOLD}%s${RESET}\n" "$*"; }
success() { printf "${GREEN}==>${RESET} ${BOLD}%s${RESET}\n" "$*"; }
warn()    { printf "${YELLOW}Warning:${RESET} %s\n" "$*"; }
error()   { printf "${RED}Error:${RESET} %s\n" "$*" >&2; }
die()     { error "$*"; exit 1; }

# ---------------------------------------------------------------------------
# Detect compose command
# ---------------------------------------------------------------------------
COMPOSE_CMD=""

detect_compose_cmd() {
    if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
        COMPOSE_CMD="docker compose"
    elif command -v podman >/dev/null 2>&1 && podman compose version >/dev/null 2>&1; then
        COMPOSE_CMD="podman compose"
    elif command -v docker-compose >/dev/null 2>&1; then
        COMPOSE_CMD="docker-compose"
    else
        die "Neither 'docker compose', 'podman compose', nor 'docker-compose' found. Please install Docker or Podman first."
    fi
}

# ---------------------------------------------------------------------------
# Compose runner — always operates in ~/.ixora with the right files
# ---------------------------------------------------------------------------
run_compose() {
    $COMPOSE_CMD -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
}

# ---------------------------------------------------------------------------
# Write the embedded docker-compose.yml
# ---------------------------------------------------------------------------
write_compose_file() {
    mkdir -p "$IXORA_DIR"
    cat > "$COMPOSE_FILE" <<'COMPOSEYML'
services:
  agentos-db:
    image: agnohq/pgvector:18
    restart: unless-stopped
    ports:
      - "${DB_PORT:-5432}:5432"
    environment:
      POSTGRES_USER: ${DB_USER:-ai}
      POSTGRES_PASSWORD: ${DB_PASS:-ai}
      POSTGRES_DB: ${DB_DATABASE:-ai}
    volumes:
      - pgdata:/var/lib/postgresql
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${DB_USER:-ai}"]
      interval: 5s
      timeout: 5s
      retries: 5

  ibmi-mcp-server:
    image: ghcr.io/ibmi-agi/ixora-mcp-server:${IXORA_VERSION:-latest}
    restart: unless-stopped
    ports:
      - "3010:3010"
    environment:
      DB2i_HOST: ${DB2i_HOST}
      DB2i_USER: ${DB2i_USER}
      DB2i_PASS: ${DB2i_PASS}
      DB2_PORT: ${DB2_PORT:-8076}
      MCP_TRANSPORT_TYPE: http
      MCP_SESSION_MODE: stateless
      YAML_AUTO_RELOAD: "true"
      TOOLS_YAML_PATH: /usr/src/app/tools
      YAML_ALLOW_DUPLICATE_SOURCES: "true"
      IBMI_ENABLE_EXECUTE_SQL: "true"
      IBMI_ENABLE_DEFAULT_TOOLS: "true"
      MCP_AUTH_MODE: "none"
      IBMI_HTTP_AUTH_ENABLED: "false"
      MCP_RATE_LIMIT_ENABLED: "true"
      MCP_RATE_LIMIT_MAX_REQUESTS: "5000"
      MCP_RATE_LIMIT_WINDOW_MS: "60000"
      MCP_RATE_LIMIT_SKIP_DEV: "true"
    depends_on:
      agentos-db:
        condition: service_healthy
    healthcheck:
      test: ["CMD-SHELL", "node -e \"fetch('http://localhost:3010/healthz').then(function(r){process.exit(r.ok?0:1)}).catch(function(){process.exit(1)})\""]
      interval: 30s
      timeout: 10s
      retries: 5
      start_period: 20s

  ixora-api:
    image: ghcr.io/ibmi-agi/ixora-api:${IXORA_VERSION:-latest}
    command: uvicorn app.main:app --host 0.0.0.0 --port 8000
    restart: unless-stopped
    ports:
      - "8000:8000"
    environment:
      ANTHROPIC_API_KEY: ${ANTHROPIC_API_KEY}
      DB_HOST: agentos-db
      DB_PORT: "5432"
      DB_USER: ${DB_USER:-ai}
      DB_PASS: ${DB_PASS:-ai}
      DB_DATABASE: ${DB_DATABASE:-ai}
      MCP_URL: http://ibmi-mcp-server:3010/mcp
      IAASSIST_DEPLOYMENT_CONFIG: app/config/deployments/${IXORA_PROFILE:-full}.yaml
      DATA_DIR: /data
      RUNTIME_ENV: docker
      WAIT_FOR_DB: "True"
      AUTH_ENABLED: "false"
      MCP_AUTH_MODE: "none"
    volumes:
      - agentos-data:/data
    depends_on:
      agentos-db:
        condition: service_healthy
      ibmi-mcp-server:
        condition: service_started

  ixora-ui:
    image: ghcr.io/ibmi-agi/ixora-ui:${IXORA_VERSION:-latest}
    restart: unless-stopped
    ports:
      - "3000:3000"
    environment:
      NEXT_PUBLIC_API_URL: http://localhost:8000
    depends_on:
      ixora-api:
        condition: service_started

volumes:
  pgdata:
  agentos-data:
COMPOSEYML

    success "Wrote $COMPOSE_FILE"
}

# ---------------------------------------------------------------------------
# .env helpers — read a key from the existing .env (if any)
# ---------------------------------------------------------------------------
env_get() {
    _key="$1"
    if [ -f "$ENV_FILE" ]; then
        # Match KEY=value, strip surrounding quotes
        _val=$(sed -n "s/^${_key}=//p" "$ENV_FILE" | head -1 | sed "s/^[\"']//;s/[\"']$//")
        printf '%s' "$_val"
    fi
}

# ---------------------------------------------------------------------------
# Write .env file — merges prompted values with any existing keys we want
# to preserve. Arguments are passed as the new values.
# ---------------------------------------------------------------------------
write_env_file() {
    _api_key="$1"
    _db2_host="$2"
    _db2_user="$3"
    _db2_pass="$4"
    _profile="$5"
    _version="$6"

    mkdir -p "$IXORA_DIR"

    # Preserve any extra keys the user may have added manually
    _extra=""
    if [ -f "$ENV_FILE" ]; then
        _extra=$(grep -vE '^(ANTHROPIC_API_KEY|DB2i_HOST|DB2i_USER|DB2i_PASS|IXORA_PROFILE|IXORA_VERSION)=' "$ENV_FILE" \
                 | grep -vE '^\s*#' | grep -vE '^\s*$' || true)
    fi

    cat > "$ENV_FILE" <<EOF
ANTHROPIC_API_KEY=${_api_key}
DB2i_HOST=${_db2_host}
DB2i_USER=${_db2_user}
DB2i_PASS=${_db2_pass}
IXORA_PROFILE=${_profile}
IXORA_VERSION=${_version}
EOF

    if [ -n "$_extra" ]; then
        printf '\n# Preserved user settings\n%s\n' "$_extra" >> "$ENV_FILE"
    fi

    chmod 600 "$ENV_FILE"
    success "Wrote $ENV_FILE"
}

# ---------------------------------------------------------------------------
# Interactive prompts
# ---------------------------------------------------------------------------
prompt_value() {
    _prompt_label="$1"
    _default="$2"
    _secret="$3"

    if [ -n "$_default" ]; then
        if [ "$_secret" = "yes" ]; then
            _display="$(printf '%s' "$_default" | sed 's/./*/g' | tail -c 8)"
            printf "${CYAN}  %s${RESET} [****%s]: " "$_prompt_label" "$_display" >&2
        else
            printf "${CYAN}  %s${RESET} [%s]: " "$_prompt_label" "$_default" >&2
        fi
    else
        printf "${CYAN}  %s${RESET}: " "$_prompt_label" >&2
    fi

    if [ "$_secret" = "yes" ]; then
        stty -echo 2>/dev/null || true
        read -r _input
        stty echo 2>/dev/null || true
        printf '\n' >&2
    else
        read -r _input
    fi

    if [ -z "$_input" ]; then
        _input="$_default"
    fi

    printf '%s' "$_input"
}

prompt_config() {
    info "Configuring Ixora"
    printf '\n'

    _cur_api_key=$(env_get ANTHROPIC_API_KEY)
    _cur_host=$(env_get DB2i_HOST)
    _cur_user=$(env_get DB2i_USER)
    _cur_pass=$(env_get DB2i_PASS)

    CFG_API_KEY=$(prompt_value "Anthropic API key" "$_cur_api_key" "yes")
    [ -z "$CFG_API_KEY" ] && die "Anthropic API key is required"

    CFG_DB2_HOST=$(prompt_value "IBM i hostname" "$_cur_host" "no")
    [ -z "$CFG_DB2_HOST" ] && die "IBM i hostname is required"

    CFG_DB2_USER=$(prompt_value "IBM i username" "$_cur_user" "no")
    [ -z "$CFG_DB2_USER" ] && die "IBM i username is required"

    CFG_DB2_PASS=$(prompt_value "IBM i password" "$_cur_pass" "yes")
    [ -z "$CFG_DB2_PASS" ] && die "IBM i password is required"

    printf '\n'
}

prompt_profile() {
    _cur_profile=$(env_get IXORA_PROFILE)
    _cur_profile="${_cur_profile:-full}"

    info "Select an agent profile"
    printf '\n'
    printf "  ${BOLD}1)${RESET} full          All agents, teams, and workflows (3 agents, 2 teams, 1 workflow)\n"
    printf "  ${BOLD}2)${RESET} sql-services  SQL Services agent for database queries and performance monitoring\n"
    printf "  ${BOLD}3)${RESET} security      Security agent, multi-system security team, and assessment workflow\n"
    printf "  ${BOLD}4)${RESET} knowledge     Knowledge agent only — documentation retrieval (lightest)\n"
    printf '\n'

    # Determine default number from current profile
    case "$_cur_profile" in
        full)         _def_num=1 ;;
        sql-services) _def_num=2 ;;
        security)     _def_num=3 ;;
        knowledge)    _def_num=4 ;;
        *)            _def_num=1 ;;
    esac

    printf "${CYAN}  Choose profile${RESET} [%s]: " "$_def_num"
    read -r _choice
    _choice="${_choice:-$_def_num}"

    case "$_choice" in
        1) CFG_PROFILE="full" ;;
        2) CFG_PROFILE="sql-services" ;;
        3) CFG_PROFILE="security" ;;
        4) CFG_PROFILE="knowledge" ;;
        *) warn "Invalid choice, defaulting to full"; CFG_PROFILE="full" ;;
    esac

    printf '\n'
    success "Profile: $CFG_PROFILE"
}

# ---------------------------------------------------------------------------
# Wait for the API to become healthy
# ---------------------------------------------------------------------------
wait_for_healthy() {
    info "Waiting for Ixora API to become healthy (up to ${HEALTH_TIMEOUT}s)"
    _elapsed=0
    while [ "$_elapsed" -lt "$HEALTH_TIMEOUT" ]; do
        # Try the healthcheck endpoint
        if command -v curl >/dev/null 2>&1; then
            _status=$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/health 2>/dev/null || echo "000")
        elif command -v wget >/dev/null 2>&1; then
            _status=$(wget -q -O /dev/null --server-response http://localhost:8000/health 2>&1 | sed -n 's/.*HTTP\/[0-9.]* \([0-9]*\).*/\1/p' | tail -1)
            _status="${_status:-000}"
        else
            warn "Neither curl nor wget available — skipping health check"
            return 0
        fi

        if [ "$_status" = "200" ]; then
            printf '\n'
            success "Ixora API is healthy"
            return 0
        fi

        printf '.'
        sleep 2
        _elapsed=$((_elapsed + 2))
    done

    printf '\n'
    warn "API did not become healthy within ${HEALTH_TIMEOUT}s — services may still be starting"
    printf "  Run ${BOLD}ixora.sh logs ixora-api${RESET} to investigate.\n"
}

# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
cmd_install() {
    info "Installing Ixora (v${SCRIPT_VERSION})"
    printf '\n'

    detect_compose_cmd
    info "Using: $COMPOSE_CMD"
    printf '\n'

    prompt_config
    prompt_profile

    _version="${OPT_VERSION:-$(env_get IXORA_VERSION)}"
    _version="${_version:-latest}"

    write_compose_file
    write_env_file "$CFG_API_KEY" "$CFG_DB2_HOST" "$CFG_DB2_USER" "$CFG_DB2_PASS" "$CFG_PROFILE" "$_version"

    if [ "$OPT_NO_PULL" != "yes" ]; then
        info "Pulling images..."
        run_compose pull
    fi

    info "Starting services..."
    run_compose up -d

    wait_for_healthy

    printf '\n'
    success "Ixora is running!"
    printf '\n'
    printf "  ${BOLD}UI:${RESET}   http://localhost:3000\n"
    printf "  ${BOLD}API:${RESET}  http://localhost:8000\n"
    printf "  ${BOLD}Profile:${RESET} %s\n" "$CFG_PROFILE"
    printf '\n'
    printf "  Manage with: ${BOLD}ixora.sh start|stop|status|upgrade|logs${RESET}\n"
    printf "  Config dir:  ${DIM}%s${RESET}\n" "$IXORA_DIR"
    printf '\n'
}

cmd_start() {
    detect_compose_cmd
    [ -f "$COMPOSE_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    # If --profile was provided, update it in .env before starting
    if [ -n "$OPT_PROFILE" ]; then
        _update_profile "$OPT_PROFILE"
    fi

    if [ "$OPT_NO_PULL" != "yes" ]; then
        info "Pulling images..."
        run_compose pull
    fi

    info "Starting Ixora services..."
    run_compose up -d

    wait_for_healthy

    printf '\n'
    success "Ixora is running!"
    printf "  ${BOLD}UI:${RESET}   http://localhost:3000\n"
    printf "  ${BOLD}API:${RESET}  http://localhost:8000\n"
    printf '\n'
}

cmd_stop() {
    detect_compose_cmd
    [ -f "$COMPOSE_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    info "Stopping Ixora services..."
    run_compose down

    success "Services stopped"
}

cmd_status() {
    detect_compose_cmd
    [ -f "$COMPOSE_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    _profile=$(env_get IXORA_PROFILE)
    _profile="${_profile:-full}"
    _version=$(env_get IXORA_VERSION)
    _version="${_version:-latest}"

    printf '\n'
    printf "  ${BOLD}Profile:${RESET}  %s\n" "$_profile"
    printf "  ${BOLD}Version:${RESET}  %s\n" "$_version"
    printf "  ${BOLD}Config:${RESET}   %s\n" "$IXORA_DIR"
    printf '\n'

    run_compose ps
}

cmd_upgrade() {
    detect_compose_cmd
    [ -f "$COMPOSE_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    info "Upgrading Ixora..."

    # Update the embedded compose file in case the script has a newer version
    write_compose_file

    if [ -n "$OPT_VERSION" ]; then
        info "Pinning version to: $OPT_VERSION"
        _update_env_key IXORA_VERSION "$OPT_VERSION"
    fi

    if [ -n "$OPT_PROFILE" ]; then
        _update_profile "$OPT_PROFILE"
    fi

    if [ "$OPT_NO_PULL" != "yes" ]; then
        info "Pulling latest images..."
        run_compose pull
    fi

    info "Restarting services..."
    run_compose up -d

    wait_for_healthy

    printf '\n'
    success "Upgrade complete!"
    printf '\n'
}

cmd_uninstall() {
    detect_compose_cmd

    printf "${YELLOW}This will stop all Ixora services and remove %s${RESET}\n" "$IXORA_DIR"
    printf "Continue? [y/N]: "
    read -r _confirm
    case "$_confirm" in
        y|Y|yes|YES) ;;
        *) info "Cancelled"; exit 0 ;;
    esac

    if [ -f "$COMPOSE_FILE" ]; then
        info "Stopping services..."
        run_compose down -v 2>/dev/null || true
    fi

    info "Removing $IXORA_DIR..."
    rm -rf "$IXORA_DIR"

    success "Ixora has been uninstalled"
    printf "  Docker volumes (pgdata, agentos-data) may still exist.\n"
    printf "  Remove them with: ${BOLD}docker volume prune${RESET}\n"
}

cmd_logs() {
    detect_compose_cmd
    [ -f "$COMPOSE_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    if [ -n "$1" ]; then
        run_compose logs -f "$1"
    else
        run_compose logs -f
    fi
}

# ---------------------------------------------------------------------------
# Config command — view and edit deployment configuration
# ---------------------------------------------------------------------------
_mask_value() {
    _val="$1"
    _len=${#_val}
    if [ "$_len" -le 4 ]; then
        printf '****'
    else
        printf '%s****' "$(printf '%s' "$_val" | cut -c1-4)"
    fi
}

cmd_config() {
    [ -f "$ENV_FILE" ] || die "Ixora is not installed. Run: ixora.sh install"

    _subcmd="${1:-show}"

    case "$_subcmd" in
        show)
            _config_show
            ;;
        set)
            [ -n "${2:-}" ] || die "Usage: ixora.sh config set KEY VALUE"
            [ -n "${3:-}" ] || die "Usage: ixora.sh config set KEY VALUE"
            _config_set "$2" "$3"
            ;;
        edit)
            _config_edit
            ;;
        *)
            die "Unknown config subcommand: $_subcmd (use: show, set, edit)"
            ;;
    esac
}

_config_show() {
    printf '\n'
    printf "  ${BOLD}Configuration${RESET}  %s\n" "$ENV_FILE"
    printf '\n'

    # Required
    printf "  ${DIM}── Required ──────────────────────────────────────${RESET}\n"
    _api_key=$(env_get ANTHROPIC_API_KEY)
    _db2_host=$(env_get DB2i_HOST)
    _db2_user=$(env_get DB2i_USER)
    _db2_pass=$(env_get DB2i_PASS)

    printf "  ${CYAN}ANTHROPIC_API_KEY${RESET}  %s\n" "$(_mask_value "$_api_key")"
    printf "  ${CYAN}DB2i_HOST${RESET}         %s\n" "${_db2_host:-${DIM}(not set)${RESET}}"
    printf "  ${CYAN}DB2i_USER${RESET}         %s\n" "${_db2_user:-${DIM}(not set)${RESET}}"
    printf "  ${CYAN}DB2i_PASS${RESET}         %s\n" "$(_mask_value "$_db2_pass")"
    printf '\n'

    # Profile & Version
    printf "  ${DIM}── Deployment ────────────────────────────────────${RESET}\n"
    _profile=$(env_get IXORA_PROFILE)
    _version=$(env_get IXORA_VERSION)
    _db2_port=$(env_get DB2_PORT)

    printf "  ${CYAN}IXORA_PROFILE${RESET}     %s\n" "${_profile:-full}"
    printf "  ${CYAN}IXORA_VERSION${RESET}     %s\n" "${_version:-latest}"
    printf "  ${CYAN}DB2_PORT${RESET}          %s\n" "${_db2_port:-8076}"
    printf '\n'

    # Any extra user-added keys
    _extra=$(grep -vE '^(ANTHROPIC_API_KEY|DB2i_HOST|DB2i_USER|DB2i_PASS|IXORA_PROFILE|IXORA_VERSION|DB2_PORT)=' "$ENV_FILE" \
             | grep -vE '^\s*#' | grep -vE '^\s*$' || true)
    if [ -n "$_extra" ]; then
        printf "  ${DIM}── Other ─────────────────────────────────────────${RESET}\n"
        echo "$_extra" | while IFS= read -r _line; do
            _key=$(printf '%s' "$_line" | cut -d= -f1)
            _val=$(printf '%s' "$_line" | cut -d= -f2-)
            printf "  ${CYAN}%s${RESET}  %s\n" "$_key" "$_val"
        done
        printf '\n'
    fi

    printf "  ${DIM}Edit with: ixora.sh config edit${RESET}\n"
    printf "  ${DIM}Set a value: ixora.sh config set KEY VALUE${RESET}\n"
    printf '\n'
}

_config_set() {
    _key="$1"
    _val="$2"

    _update_env_key "$_key" "$_val"
    success "Set ${_key}"

    printf "  Restart to apply: ${BOLD}ixora.sh start${RESET}\n"
}

_config_edit() {
    _editor="${EDITOR:-${VISUAL:-}}"
    if [ -z "$_editor" ]; then
        if command -v nano >/dev/null 2>&1; then
            _editor="nano"
        elif command -v vi >/dev/null 2>&1; then
            _editor="vi"
        else
            die "No editor found. Set \$EDITOR or install nano/vi."
        fi
    fi

    info "Opening $_editor..."
    $_editor "$ENV_FILE"

    printf '\n'
    success "Config saved"
    printf "  Restart to apply: ${BOLD}ixora.sh start${RESET}\n"
}

# ---------------------------------------------------------------------------
# Helpers for updating .env in place
# ---------------------------------------------------------------------------
_update_env_key() {
    _k="$1"
    _v="$2"
    if [ -f "$ENV_FILE" ] && grep -q "^${_k}=" "$ENV_FILE"; then
        # Use a temp file for portable in-place edit (works on macOS + Linux)
        _tmp="$ENV_FILE.tmp.$$"
        sed "s|^${_k}=.*|${_k}=${_v}|" "$ENV_FILE" > "$_tmp"
        mv "$_tmp" "$ENV_FILE"
    else
        echo "${_k}=${_v}" >> "$ENV_FILE"
    fi
}

_update_profile() {
    _new_profile="$1"
    case "$_new_profile" in
        full|sql-services|security|knowledge) ;;
        *) die "Invalid profile: $_new_profile (choose: full, sql-services, security, knowledge)" ;;
    esac
    info "Setting profile: $_new_profile"
    _update_env_key IXORA_PROFILE "$_new_profile"
}

# ---------------------------------------------------------------------------
# Usage
# ---------------------------------------------------------------------------
usage() {
    cat <<USAGE
${BOLD}ixora.sh${RESET} — Manage Ixora AI agent deployments

${BOLD}Usage:${RESET}
  ixora.sh [command] [options]

${BOLD}Commands:${RESET}
  install     First-time setup (default if no command given)
  start       Start services
  stop        Stop services
  status      Show service status and deployed profile
  upgrade     Pull latest images and restart
  config      View and edit deployment configuration
  uninstall   Stop services and remove ~/.ixora/
  logs        Tail service logs (optional service name argument)

${BOLD}Options:${RESET}
  --profile <name>   Set agent profile (full|sql-services|security|knowledge)
  --version <tag>    Pin image version (e.g., v1.2.0)
  --no-pull          Skip pulling images
  --help             Show this help

${BOLD}Examples:${RESET}
  ixora.sh                                   # Run install (interactive)
  ixora.sh start --profile security          # Start with security profile
  ixora.sh upgrade --version v2.0.0          # Upgrade and pin version
  ixora.sh config                            # Show current configuration
  ixora.sh config set DB2i_HOST myibmi.com   # Update a config value
  ixora.sh config edit                       # Open config in editor
  ixora.sh logs ixora-api                    # Tail API logs
  ixora.sh status                            # Show running services

${BOLD}Config:${RESET}
  ~/.ixora/docker-compose.yml       # Compose file
  ~/.ixora/.env                     # Environment configuration

USAGE
}

# ---------------------------------------------------------------------------
# Main — parse arguments and dispatch
# ---------------------------------------------------------------------------
main() {
    COMMAND=""
    OPT_PROFILE=""
    OPT_VERSION=""
    OPT_NO_PULL="no"
    LOG_SERVICE=""
    CONFIG_ARGS=""

    while [ $# -gt 0 ]; do
        case "$1" in
            install|start|stop|status|upgrade|uninstall|logs|config)
                COMMAND="$1"
                shift
                ;;
            --profile)
                [ -n "${2:-}" ] || die "--profile requires a value"
                OPT_PROFILE="$2"
                shift 2
                ;;
            --version)
                [ -n "${2:-}" ] || die "--version requires a value"
                OPT_VERSION="$2"
                shift 2
                ;;
            --no-pull)
                OPT_NO_PULL="yes"
                shift
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            -*)
                die "Unknown option: $1 (see --help)"
                ;;
            *)
                # Positional arg — for logs and config commands
                if [ "$COMMAND" = "logs" ]; then
                    LOG_SERVICE="$1"
                elif [ "$COMMAND" = "config" ]; then
                    CONFIG_ARGS="${CONFIG_ARGS:-} $1"
                else
                    die "Unknown argument: $1 (see --help)"
                fi
                shift
                ;;
        esac
    done

    # Default command is install
    COMMAND="${COMMAND:-install}"

    case "$COMMAND" in
        install)   cmd_install ;;
        start)     cmd_start ;;
        stop)      cmd_stop ;;
        status)    cmd_status ;;
        upgrade)   cmd_upgrade ;;
        uninstall) cmd_uninstall ;;
        logs)      cmd_logs "$LOG_SERVICE" ;;
        config)    cmd_config $CONFIG_ARGS ;;
        *)         die "Unknown command: $COMMAND" ;;
    esac
}

main "$@"
