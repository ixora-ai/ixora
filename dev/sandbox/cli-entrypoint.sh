#!/usr/bin/env bash
# Boot script for the sandbox `cli` service (see compose.yaml): install deps
# into the node_modules volume when package-lock.json changed, build into the
# dist volume, put `ixora` on PATH, and register the sandbox API as the
# `sandbox` instance on first boot. Runs on every start, so `sbx restart`
# rebuilds the CLI from the mounted worktree.
set -euo pipefail

rm -f /tmp/sbx-ready
cd /workspace/ixora-cli

lock_sha=$(sha256sum package-lock.json | cut -d' ' -f1)
if [[ "$(cat node_modules/.sbx-lock-sha 2>/dev/null)" != "$lock_sha" ]]; then
  npm ci --no-audit --no-fund
  echo "$lock_sha" > node_modules/.sbx-lock-sha
fi
npm run build

cat > /usr/local/bin/ixora <<'EOF'
#!/bin/sh
exec node /workspace/ixora-cli/dist/index.js "$@"
EOF
chmod +x /usr/local/bin/ixora

if ! grep -qsx -- '  - id: sandbox' "$HOME/.ixora/ixora-systems.yaml"; then
  ixora instances add --id sandbox --agentos-url http://api:8000 \
    --agentos-key "$(cat /run/secrets/ixora-admin-token)"
fi

touch /tmp/sbx-ready
echo "cli ready — ixora $(ixora --cli-version) targets http://api:8000"
exec sleep infinity
