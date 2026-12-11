# shellcheck shell=sh
# Sourced by dev/ixora-tb/tb and seed/identities.sh: the demo's CLI settings.
# Needs $repo (the repository root). Holds no secret.

# Where the demo keeps the identities' passwords, token and CLI config:
# ignored by git (.project/ is).
TB_SCRATCH=${TB_SCRATCH:-$repo/.project/ixora-tb/p2/demo}
TB_URL=${TB_URL:-http://127.0.0.1:48000}

# The CLI: IXORA_CLI when set; else the CLI worktree's build next to this
# one (the ixora-dev workspace layout); else `ixora` on PATH.
if [ -z "${IXORA_CLI:-}" ]; then
  cli_build="$repo/../../../../ixora-cli/.claude/worktrees/ixora-tb/dist/index.js"
  if [ -f "$cli_build" ]; then
    IXORA_CLI="node $cli_build"
  else
    IXORA_CLI=ixora
  fi
fi

tb_cli() {
  mkdir -p "$TB_SCRATCH/home"
  # shellcheck disable=SC2086 # IXORA_CLI is a command line
  env -u FORCE_COLOR -u COLORTERM HOME="$TB_SCRATCH/home" \
    XDG_CONFIG_HOME="$TB_SCRATCH/home/.config" $IXORA_CLI "$@"
}
