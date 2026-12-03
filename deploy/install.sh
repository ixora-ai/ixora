#!/bin/sh
# =============================================================================
# Ixora — local install
# =============================================================================
#
# Starts one Ixora instance on this machine with Docker or Podman, installs the
# `ixora` CLI and signs it in as admin. It installs the latest stable release,
# or the release named with --version. Each release attaches this file.
#
#   curl -fsSL https://github.com/ixora-ai/ixora/releases/latest/download/install.sh | sh
#
# Flags go after `sh -s --`:
#
#   curl -fsSL <url> | sh -s -- --dir ~/ixora --api-port 28000
#
# Run with --help for every flag. The script never uses sudo, never installs
# Docker or Podman, and never overwrites an existing .env.
#
# Every statement lives in a function, and the last line calls main. A download
# that is cut off partway runs nothing.
# =============================================================================

set -eu

REPO_URL="https://github.com/ixora-ai/ixora"
DOCS_URL="https://github.com/ixora-ai/ixora/blob/main/docs/config.md#release-compose"
# Every 1.x CLI, prereleases of 1.0.0 included. The Windows script uses the
# same range: it has no character that cmd.exe reads as a redirection.
CLI_PACKAGE="@ibm/ixora@1.0.0-0 - 1"
INSTANCE_ID="local"
MIN_FREE_KB=5242880

usage() {
  cat <<'EOF'
Install, upgrade or remove a local Ixora instance.

Usage: install.sh [flags]

  --dir <path>            Folder for compose.yaml and .env (default: ~/ixora)
  --version <tag>         Release to install (default: the latest stable release)
  --runtime docker|podman Container tool (default: Docker if it runs, else Podman)
  --api-port <port>       Host port of the API (default: 18000)
  --ui-port <port>        Host port of the web UI (default: 13000)
  --db-port <port>        Host port of Postgres (default: 15432)
  --no-cli                Do not install the ixora CLI
  --no-register           Do not create the admin or sign the CLI in
  --password-stdin        Read the admin password from standard input
  --yes                   Answer yes to every question
  --upgrade               Move an existing install to the latest stable release,
                          or to the release named with --version
  --uninstall             Stop and remove the containers. Keeps the data
  --purge                 With --uninstall: also delete the data volumes
  --help                  Show this text

Each flag also works as an environment variable: IXORA_DIR, IXORA_VERSION,
IXORA_RUNTIME, IXORA_API_PORT, IXORA_UI_PORT, IXORA_DB_PORT, IXORA_NO_CLI,
IXORA_NO_REGISTER, IXORA_PASSWORD_STDIN, IXORA_YES. IXORA_DOWNLOAD_URL names
another place to download the release files from, such as an internal mirror.

--password-stdin needs the script in a file, because `curl | sh` uses standard
input for the script itself:

  curl -fsSLO <url> && sh install.sh --yes --password-stdin < password.txt
EOF
}

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

truthy() {
  case "${1:-}" in
    1 | true | TRUE | yes | YES | y | Y) return 0 ;;
    *) return 1 ;;
  esac
}

has() { command -v "$1" >/dev/null 2>&1; }

has_tty() { (exec </dev/tty) 2>/dev/null; }

# confirm <question>: yes with --yes; asks on the terminal; no without one.
confirm() {
  if truthy "$YES"; then return 0; fi
  if ! has_tty; then return 1; fi
  printf '%s [y/N] ' "$1" >/dev/tty
  answer=""
  read -r answer </dev/tty || true
  case "$answer" in
    y | Y | yes | YES) return 0 ;;
    *) return 1 ;;
  esac
}

# Runs compose in the install folder. Standard input is never the script.
compose() {
  # shellcheck disable=SC2086  # COMPOSE holds two words: the tool and `compose`.
  (cd "$DIR" && $COMPOSE "$@" </dev/null)
}

# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------

need_value() {
  [ "$#" -ge 2 ] || die "$1 needs a value."
}

parse_args() {
  DIR="${IXORA_DIR:-$HOME/ixora}"
  VERSION="${IXORA_VERSION:-}"
  RUNTIME="${IXORA_RUNTIME:-}"
  API_PORT="${IXORA_API_PORT:-}"
  UI_PORT="${IXORA_UI_PORT:-}"
  DB_PORT="${IXORA_DB_PORT:-}"
  NO_CLI="${IXORA_NO_CLI:-}"
  NO_REGISTER="${IXORA_NO_REGISTER:-}"
  PASSWORD_STDIN="${IXORA_PASSWORD_STDIN:-}"
  YES="${IXORA_YES:-}"
  DOWNLOAD_URL="${IXORA_DOWNLOAD_URL:-}"
  MODE="install"
  PURGE=""

  # Compose reads these names too, and the shell environment wins over .env.
  # The script owns them from here, so compose sees only what .env holds.
  unset IXORA_VERSION IXORA_API_PORT IXORA_UI_PORT IXORA_DB_PORT

  while [ "$#" -gt 0 ]; do
    case "$1" in
      --dir) need_value "$@"; DIR="$2"; shift ;;
      --version) need_value "$@"; VERSION="$2"; shift ;;
      --runtime) need_value "$@"; RUNTIME="$2"; shift ;;
      --api-port) need_value "$@"; API_PORT="$2"; shift ;;
      --ui-port) need_value "$@"; UI_PORT="$2"; shift ;;
      --db-port) need_value "$@"; DB_PORT="$2"; shift ;;
      --no-cli) NO_CLI=1 ;;
      --no-register) NO_REGISTER=1 ;;
      --password-stdin) PASSWORD_STDIN=1 ;;
      --yes | -y) YES=1 ;;
      --upgrade) MODE="upgrade" ;;
      --uninstall) MODE="uninstall" ;;
      --purge) PURGE=1 ;;
      --help | -h) usage; exit 0 ;;
      *) die "Unknown flag: $1. Run with --help for the list." ;;
    esac
    shift
  done

  if truthy "$PURGE" && [ "$MODE" != "uninstall" ]; then
    die "--purge works only with --uninstall."
  fi
  case "$RUNTIME" in
    "" | docker | podman) ;;
    *) die "--runtime is docker or podman, not '$RUNTIME'." ;;
  esac
  for port in "$API_PORT" "$UI_PORT" "$DB_PORT"; do
    case "$port" in
      *[!0-9]*) die "A port is a number, not '$port'." ;;
    esac
  done

  VERSION_CHOSEN="$VERSION"
  if [ -n "$VERSION" ]; then
    case "$VERSION" in
      *[!A-Za-z0-9._-]*) die "'$VERSION' is not a release tag." ;;
      v[0-9]*) ;;
      *) die "'$VERSION' is not a release tag. A tag looks like v1.0.0." ;;
    esac
  elif [ -n "$DOWNLOAD_URL" ] && [ "$MODE" != "uninstall" ]; then
    die "IXORA_DOWNLOAD_URL needs a release tag. Pass --version <tag>."
  fi
}

# Sets VERSION and DOWNLOAD_URL. With no --version, asks GitHub which release
# is the latest: /releases/latest redirects to /releases/tag/<tag>. GitHub
# never names a prerelease there.
resolve_version() {
  if [ -z "$VERSION" ]; then
    has curl || die "curl is required to download the release."
    latest="$(curl -fsSLI --retry 3 -o /dev/null -w '%{url_effective}' "$REPO_URL/releases/latest" </dev/null)" ||
      die "Could not find the latest release at $REPO_URL/releases/latest. Check your network, or pass --version <tag>."
    case "$latest" in
      */releases/tag/v[0-9]*) VERSION="${latest##*/}" ;;
      *) die "Could not find the latest release at $REPO_URL/releases/latest. Pass --version <tag>." ;;
    esac
    case "$VERSION" in
      *[!A-Za-z0-9._-]*) die "'$VERSION' is not a release tag." ;;
      v0.*) die "The latest stable release is $VERSION, and this script installs v1.0.0 or later.
  To install a prerelease, pass its tag with --version. The tags are listed at $REPO_URL/releases" ;;
    esac
  fi
  [ -n "$DOWNLOAD_URL" ] || DOWNLOAD_URL="$REPO_URL/releases/download/$VERSION"
}

# Reads the password before anything else can touch standard input.
read_password() {
  ADMIN_PASSWORD=""
  truthy "$PASSWORD_STDIN" || return 0
  IFS= read -r ADMIN_PASSWORD || [ -n "$ADMIN_PASSWORD" ] ||
    die "--password-stdin found no password on standard input. Under 'curl | sh', standard input is the script: download install.sh first."
  [ "${#ADMIN_PASSWORD}" -ge 12 ] || die "The admin password needs at least 12 characters."
}

# ---------------------------------------------------------------------------
# Step 1: check the machine
# ---------------------------------------------------------------------------

check_platform() {
  case "$(uname -s)" in
    Darwin) OS="macos" ;;
    Linux) OS="linux" ;;
    *) die "This script runs on macOS and Linux. On Windows, use install.ps1 from the same release." ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) ARCH="x86_64" ;;
    arm64 | aarch64) ARCH="arm64" ;;
    ppc64le) ARCH="ppc64le" ;;
    *) die "Ixora has no image for $(uname -m). It runs on x86_64, arm64 and ppc64le." ;;
  esac
}

docker_ready() { has docker && docker compose version >/dev/null 2>&1 && docker info >/dev/null 2>&1; }

start_podman() {
  podman info >/dev/null 2>&1 && return 0
  if [ "$OS" = "macos" ]; then
    confirm "The Podman machine is not running. Start it now?" ||
      die "Start the Podman machine with 'podman machine start', then run this script again."
    podman machine start </dev/null ||
      die "Podman could not start its machine. If none exists, create it with 'podman machine init'."
    podman info >/dev/null 2>&1 && return 0
  fi
  die "Podman is installed but does not answer. Check it with 'podman info'."
}

find_runtime() {
  if [ -z "$RUNTIME" ]; then
    if docker_ready; then
      RUNTIME="docker"
    elif has podman; then
      RUNTIME="podman"
    elif has docker; then
      RUNTIME="docker"
    else
      die "Docker or Podman is required, and neither is installed.
  Docker Desktop: https://docs.docker.com/get-started/get-docker/
  Podman Desktop: https://podman-desktop.io/downloads"
    fi
  fi
  has "$RUNTIME" || die "'$RUNTIME' is not installed."

  if [ "$RUNTIME" = "docker" ]; then
    docker compose version >/dev/null 2>&1 ||
      die "Docker has no compose plugin. Install it: https://docs.docker.com/compose/install/"
    docker info >/dev/null 2>&1 ||
      die "Docker is installed but not running. Start Docker Desktop, or the docker service, then run this script again."
  else
    start_podman
    podman compose version >/dev/null 2>&1 ||
      die "Podman has no compose provider. Install the docker-compose binary: https://github.com/ixora-ai/ixora/blob/main/docs/docker-guide.md#podman"
  fi
  COMPOSE="$RUNTIME compose"

  # Readiness comes from 'compose up --wait' only. The script never polls a port.
  # shellcheck disable=SC2086
  $COMPOSE up --help 2>&1 </dev/null | grep -q -- '--wait' ||
    die "'$COMPOSE up' has no --wait flag. Update to Docker Compose 2.1.1 or later."
  say "Container tool: $COMPOSE"
}

# Lists listening sockets. Never connects to a port.
port_in_use() {
  if has ss; then
    ss -Hltn "sport = :$1" 2>/dev/null | grep -q .
  elif has netstat; then
    netstat -an 2>/dev/null | grep -i 'listen' | grep -Eq "[.:]$1[[:space:]]"
  elif has lsof; then
    lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
  else
    return 1
  fi
}

check_ports() {
  if ! has ss && ! has netstat && ! has lsof; then
    warn "No tool to list listening ports (ss, netstat, lsof). Skipping the port check."
    return 0
  fi
  busy=""
  for port in "$EFFECTIVE_API_PORT" "$EFFECTIVE_UI_PORT" "$EFFECTIVE_DB_PORT"; do
    if port_in_use "$port"; then busy="$busy $port"; fi
  done
  [ -z "$busy" ] ||
    die "These ports are in use:$busy. Stop what holds them, or choose others with --api-port, --ui-port and --db-port."
}

check_disk() {
  free_kb="$(df -Pk "$1" 2>/dev/null | awk 'NR==2 {print $4}')"
  case "$free_kb" in
    "" | *[!0-9]*) return 0 ;;
  esac
  if [ "$free_kb" -lt "$MIN_FREE_KB" ]; then
    warn "Less than 5 GB is free on the disk that holds $1. The images need about 4 GB."
  fi
}

stack_running() {
  [ -f "$DIR/compose.yaml" ] && [ -f "$DIR/.env" ] && compose ps -q 2>/dev/null | grep -q .
}

# ---------------------------------------------------------------------------
# Step 2: install the CLI
# ---------------------------------------------------------------------------

cli_major() {
  cli_version="$("$1" --cli-version 2>/dev/null </dev/null | head -n 1)"
  cli_version="${cli_version%%.*}"
  case "$cli_version" in
    "" | *[!0-9]*) echo 0 ;;
    *) echo "$cli_version" ;;
  esac
}

install_cli() {
  IXORA_BIN=""
  if has ixora && [ "$(cli_major ixora)" -ge 1 ]; then
    IXORA_BIN="$(command -v ixora)"
    say "The ixora CLI is already installed: $IXORA_BIN"
    return 0
  fi
  if truthy "$NO_CLI"; then
    say "Skipping the ixora CLI (--no-cli)."
    return 0
  fi

  node_major=0
  if has node; then
    node_major="$(node -v 2>/dev/null | sed 's/^v//; s/\..*//')"
    case "$node_major" in
      "" | *[!0-9]*) node_major=0 ;;
    esac
  fi
  if [ "$node_major" -lt 22 ] || ! has npm; then
    warn "The ixora CLI needs Node.js 22 or later with npm. Install it from https://nodejs.org/en/download, then run: npm install -g '$CLI_PACKAGE'"
    return 0
  fi

  # Install where the user can write, so npm never needs sudo.
  npm_prefix="$(npm prefix -g 2>/dev/null </dev/null || true)"
  if [ -n "$npm_prefix" ] && { [ -w "$npm_prefix/lib/node_modules" ] || { [ ! -e "$npm_prefix/lib/node_modules" ] && [ -w "$npm_prefix" ]; }; }; then
    npm install -g "$CLI_PACKAGE" </dev/null || die "npm could not install $CLI_PACKAGE."
    bin_dir="$npm_prefix/bin"
  else
    npm install -g --prefix "$HOME/.local" "$CLI_PACKAGE" </dev/null ||
      die "npm could not install $CLI_PACKAGE into $HOME/.local."
    bin_dir="$HOME/.local/bin"
  fi
  [ -x "$bin_dir/ixora" ] || die "npm finished, but $bin_dir/ixora is missing."
  [ "$(cli_major "$bin_dir/ixora")" -ge 1 ] || die "npm installed an ixora CLI older than 1.0 at $bin_dir/ixora."
  IXORA_BIN="$bin_dir/ixora"
  say "Installed the ixora CLI: $IXORA_BIN"
  case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) PATH_NOTE="$bin_dir" ;;
  esac
}

# ---------------------------------------------------------------------------
# Step 3: get the release
# ---------------------------------------------------------------------------

sha256_of() {
  if has sha256sum; then
    sha256sum "$1" | awk '{print $1}'
  elif has shasum; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    die "Neither sha256sum nor shasum is installed, so the download cannot be checked."
  fi
}

download() {
  curl -fsSL --retry 3 -o "$2" "$DOWNLOAD_URL/$1" </dev/null ||
    die "Could not download $DOWNLOAD_URL/$1. Check the release tag and your network."
}

# fetch_release <file>...: downloads into the install folder, after the
# checksum of each file matches SHA256SUMS.
fetch_release() {
  has curl || die "curl is required to download the release."
  TMP_DIR="$(mktemp -d)"
  trap 'rm -rf "$TMP_DIR"' EXIT
  download SHA256SUMS "$TMP_DIR/SHA256SUMS"
  for file in "$@"; do
    download "$file" "$TMP_DIR/$file"
    expected="$(awk -v f="$file" '$2 == f || $2 == "*" f {print $1}' "$TMP_DIR/SHA256SUMS")"
    [ -n "$expected" ] || die "SHA256SUMS of $VERSION does not list $file."
    [ "$expected" = "$(sha256_of "$TMP_DIR/$file")" ] ||
      die "The checksum of $file does not match SHA256SUMS. Nothing was installed."
  done
  for file in "$@"; do
    mv "$TMP_DIR/$file" "$DIR/$file"
  done
  say "Downloaded $* ($VERSION) to $DIR"
}

installed_version() {
  # shellcheck disable=SC2016  # The sed pattern matches a literal ${...}.
  sed -n 's/.*ixora-api:\${IXORA_VERSION:-\([^}]*\)}.*/\1/p' "$DIR/compose.yaml" 2>/dev/null | head -n 1
}

# ---------------------------------------------------------------------------
# Step 4: write settings
# ---------------------------------------------------------------------------

env_value() {
  sed -n "s/^$1=//p" "$DIR/.env" 2>/dev/null | tail -n 1
}

# The ports of an existing .env, or of the flags before one exists.
read_ports() {
  EFFECTIVE_API_PORT="$API_PORT"
  EFFECTIVE_UI_PORT="$UI_PORT"
  EFFECTIVE_DB_PORT="$DB_PORT"
  if [ -f "$DIR/.env" ]; then
    EFFECTIVE_API_PORT="$(env_value IXORA_API_PORT)"
    EFFECTIVE_UI_PORT="$(env_value IXORA_UI_PORT)"
    EFFECTIVE_DB_PORT="$(env_value IXORA_DB_PORT)"
  fi
  : "${EFFECTIVE_API_PORT:=18000}" "${EFFECTIVE_UI_PORT:=13000}" "${EFFECTIVE_DB_PORT:=15432}"
  API_URL="http://127.0.0.1:$EFFECTIVE_API_PORT"
  UI_URL="http://localhost:$EFFECTIVE_UI_PORT"
}

write_env() {
  db_pass="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
  [ "${#db_pass}" -eq 48 ] || die "Could not generate a database password."
  (
    umask 077
    sed "s/^DB_PASS=\$/DB_PASS=$db_pass/" "$DIR/example.env" >"$DIR/.env.new"
  )
  grep -q '^DB_PASS=.' "$DIR/.env.new" || {
    rm -f "$DIR/.env.new"
    die "example.env of $VERSION has no empty DB_PASS line."
  }
  {
    [ -z "$API_PORT" ] || printf 'IXORA_API_PORT=%s\n' "$API_PORT"
    [ -z "$UI_PORT" ] || printf 'IXORA_UI_PORT=%s\n' "$UI_PORT"
    [ -z "$DB_PORT" ] || printf 'IXORA_DB_PORT=%s\n' "$DB_PORT"
    # The default Postgres image has no ppc64le build.
    [ "$ARCH" != "ppc64le" ] || printf 'IXORA_DB_IMAGE=ghcr.io/ixora-ai/ixora-db:%s\n' "$VERSION"
  } >>"$DIR/.env.new"
  mv "$DIR/.env.new" "$DIR/.env"
  say "Wrote $DIR/.env with a random database password."
}

warn_ignored_ports() {
  if [ -n "$API_PORT$UI_PORT$DB_PORT" ]; then
    warn "$DIR/.env already exists, so the port flags were not applied. Edit the ports in .env, then run this script again."
  fi
}

# ---------------------------------------------------------------------------
# Step 5: start
# ---------------------------------------------------------------------------

start_failed() {
  say ""
  say "The instance did not become healthy. Container status:"
  compose ps 2>&1 || true
  say ""
  say "Last lines of the API log:"
  compose logs --tail 40 api 2>&1 || true
  say ""
  say "Likely causes:"
  say "  - A port is in use. Choose others in $DIR/.env (IXORA_API_PORT, IXORA_UI_PORT, IXORA_DB_PORT)."
  say "  - Podman on macOS: the machine is stopped or out of memory. Run 'podman machine start'."
  say "  - Podman: the compose provider is missing. Check 'podman compose version'."
  say "  - The database volume holds another password. This happens when .env was deleted and made again."
  die "Fix the cause, then run this script again. It keeps your .env and your data."
}

start_stack() {
  if [ "${1:-}" = "pull" ]; then
    say "Pulling the images. The first pull can take several minutes."
    compose pull ||
      die "Could not pull the images of $(installed_version). Check your network. If the registry asks for a sign-in, run '$RUNTIME login ghcr.io' first."
  fi
  say "Starting the instance and waiting until it is healthy."
  compose up -d --wait || start_failed
}

# ---------------------------------------------------------------------------
# Step 6: create the admin and sign the CLI in
# ---------------------------------------------------------------------------

print_manual_register() {
  say "To create the admin and sign the CLI in, run:"
  say "  cd $DIR"
  say "  $COMPOSE exec api python -m auth invite admin --role admin"
  say "  ixora instances add --id $INSTANCE_ID --agentos-url $API_URL --invite"
}

# Prints the URL the CLI holds for the instance, or nothing.
cli_instance_url() {
  "$IXORA_BIN" instances list --json 2>/dev/null </dev/null |
    awk -v id="$INSTANCE_ID" -F'"' '
      $2 == "id" { found = ($4 == id) }
      found && $2 == "url" { print $4; exit }'
}

register() {
  REGISTERED=""
  if truthy "$NO_REGISTER"; then
    say "Skipping the admin and the CLI sign-in (--no-register)."
    return 0
  fi
  if [ -z "$IXORA_BIN" ]; then
    say "The ixora CLI is not installed, so the instance is not registered."
    return 0
  fi

  # An invite for an existing admin resets its password, so a CLI whose
  # sign-in works is left alone. A sign-in that no longer works (the data was
  # deleted and made again) gets a new code.
  action="add"
  known_url="$(cli_instance_url)"
  if [ -n "$known_url" ] && [ "$known_url" != "$API_URL" ]; then
    warn "The CLI already has an instance '$INSTANCE_ID' at $known_url, not $API_URL. It was left as it is. To replace it, run 'ixora instances remove $INSTANCE_ID', then this script again."
    return 0
  fi
  if [ -n "$known_url" ]; then
    if "$IXORA_BIN" status -i "$INSTANCE_ID" >/dev/null 2>&1 </dev/null; then
      say "The CLI is already signed in to '$INSTANCE_ID'. The admin was left as it is."
      REGISTERED=1
      return 0
    fi
    say "The CLI knows '$INSTANCE_ID', but its sign-in no longer works. Signing in again with a new admin password."
    action="login"
  fi

  if ! truthy "$PASSWORD_STDIN" && ! has_tty; then
    say "No terminal to ask for the admin password, and no --password-stdin."
    return 0
  fi

  code="$(compose exec -T api python -m auth invite admin --role admin 2>/dev/null | tr -d '\r' | grep '^ixc_' | head -n 1)" || true
  if [ -z "$code" ]; then
    warn "The API did not return an invite code."
    return 0
  fi

  if [ "$action" = "add" ]; then
    set -- instances add --id "$INSTANCE_ID" --name Local --agentos-url "$API_URL"
  else
    set -- login -i "$INSTANCE_ID"
  fi
  if truthy "$PASSWORD_STDIN"; then
    printf '%s\n%s\n' "$code" "$ADMIN_PASSWORD" | "$IXORA_BIN" "$@" --invite-stdin --password-stdin && REGISTERED=1
  else
    say "Choose the password of the admin user. It needs at least 12 characters."
    "$IXORA_BIN" "$@" --invite "$code" </dev/tty && REGISTERED=1
  fi
  [ -n "$REGISTERED" ] || warn "The CLI did not finish the sign-in."
}

# ---------------------------------------------------------------------------
# Step 7: hand over
# ---------------------------------------------------------------------------

hand_over() {
  step "Ixora $(installed_version) is running"
  say "  API:     $API_URL"
  say "  Web UI:  $UI_URL"
  say "  Folder:  $DIR"
  say ""
  if [ -n "${PATH_NOTE:-}" ]; then
    say "The ixora CLI is in $PATH_NOTE, which is not on your PATH. Add it:"
    say "  export PATH=\"$PATH_NOTE:\$PATH\""
    say ""
  fi
  if [ -z "$REGISTERED" ]; then
    print_manual_register
    say ""
    say "Then:"
  else
    say "The CLI is signed in to '$INSTANCE_ID' as admin. Next:"
  fi
  say "  ixora models providers add anthropic      # add a model provider; prompts for the key"
  say "  ixora models default <provider:model>     # choose the default model"
  say "  ixora connections add                     # store an IBM i connection"
  say "  ixora skills install                      # optional: skills for coding agents"
  say "  ixora ui                                  # open the web UI, signed in"
  say ""
  say "Stop, start and upgrade: $DOCS_URL"
}

# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------

run_install() {
  step "Checking this machine"
  check_platform
  find_runtime
  mkdir -p "$DIR"
  DIR="$(cd "$DIR" && pwd)"
  check_disk "$DIR"

  FRESH=0
  if [ -f "$DIR/.env" ]; then
    say "Found an install in $DIR. Its .env and data are kept."
    warn_ignored_ports
    current="$(installed_version)"
    if [ -n "$VERSION_CHOSEN" ] && [ -n "$current" ] && [ "$VERSION_CHOSEN" != "$current" ]; then
      warn "This install runs $current. To move it to $VERSION_CHOSEN, run this script with --upgrade."
    fi
  else
    FRESH=1
    volume="${COMPOSE_PROJECT_NAME:-ixora}_db-data"
    if "$RUNTIME" volume inspect "$volume" >/dev/null 2>&1 </dev/null; then
      die "The data volume '$volume' of an earlier install exists, but $DIR has no .env with its database password.
  Restore that .env, or run this script from the folder of the earlier install with --dir.
  To delete the old data and start again: $RUNTIME volume rm $volume ${COMPOSE_PROJECT_NAME:-ixora}_ixora-data"
    fi
  fi
  # Before anything is written, so a busy port leaves no half-made install.
  read_ports
  if ! stack_running; then check_ports; fi

  # Before the CLI install, so a release that cannot be found stops here.
  if [ "$FRESH" = "1" ] || [ ! -f "$DIR/compose.yaml" ]; then resolve_version; fi

  step "Installing the ixora CLI"
  install_cli

  pull=""
  if [ "$FRESH" = "1" ]; then
    step "Getting release $VERSION"
    fetch_release compose.yaml example.env
    step "Writing settings"
    write_env
    pull="pull"
  elif [ ! -f "$DIR/compose.yaml" ]; then
    step "Getting release $VERSION"
    fetch_release compose.yaml
    pull="pull"
  fi

  step "Starting Ixora"
  start_stack "$pull"

  step "Creating the admin"
  register
  hand_over
}

run_upgrade() {
  step "Checking this machine"
  check_platform
  find_runtime
  [ -f "$DIR/.env" ] && [ -f "$DIR/compose.yaml" ] ||
    die "No install found in $DIR. Pass its folder with --dir, or run without --upgrade to install."
  DIR="$(cd "$DIR" && pwd)"
  resolve_version
  current="$(installed_version)"
  if [ "$current" = "$VERSION" ]; then
    say "This install already runs $VERSION."
  else
    say "This install runs ${current:-an unknown release}. The upgrade moves it to $VERSION."
    say "The API migrates the database when it starts, and an older release may not read a migrated database."
    say "Back up both volumes first: $DOCS_URL"
    confirm "Upgrade to $VERSION now?" || die "Upgrade cancelled. Nothing changed. Pass --yes to upgrade without a question."
  fi

  step "Getting release $VERSION"
  fetch_release compose.yaml
  read_ports

  step "Starting Ixora $VERSION"
  start_stack pull
  say ""
  say "Ixora $VERSION is running at $API_URL. To update the CLI: npm install -g '$CLI_PACKAGE'"
}

run_uninstall() {
  check_platform
  find_runtime
  [ -f "$DIR/compose.yaml" ] || die "No install found in $DIR. Pass its folder with --dir."
  DIR="$(cd "$DIR" && pwd)"

  if truthy "$PURGE"; then
    say "This deletes the Ixora containers AND the data volumes: the database, stored passwords, keys, agents and sessions."
    say "It cannot be undone."
    confirm "Delete all Ixora data in the install at $DIR?" ||
      die "Nothing was deleted. Pass --yes to delete without a question."
    step "Removing the containers and the data"
    compose down -v || die "'$COMPOSE down -v' failed."
    rm -f "$DIR/compose.yaml" "$DIR/.env" "$DIR/example.env"
    rmdir "$DIR" 2>/dev/null || true
    say "Ixora and its data are removed."
  else
    step "Removing the containers"
    compose down || die "'$COMPOSE down' failed."
    say "The containers are removed. The data volumes and $DIR are kept."
    say "Start again by running this script, or delete the data with --uninstall --purge."
  fi
  say "The ixora CLI is still installed. To remove it:"
  say "  ixora instances remove $INSTANCE_ID"
  say "  npm uninstall -g @ibm/ixora"
}

main() {
  parse_args "$@"
  read_password
  case "$MODE" in
    install) run_install ;;
    upgrade) run_upgrade ;;
    uninstall) run_uninstall ;;
  esac
}

main "$@"
