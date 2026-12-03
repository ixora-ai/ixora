#!/usr/bin/env bash
# Seed a perf sandbox with a fixed agent set: the two example agents plus
# ten copies of system-status (perf-status-01..10), so list views fan out
# over 4 code + 12 manifest agents. Idempotent: an unchanged apply is a no-op.
#
#   dev/perf/seed.sh [sandbox-name]   (default: perf)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
name=${1:-perf}
sbx() { "$root/dev/sandbox/sbx" --name "$name" "$@"; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

sbx ixora agents apply "$root/dev/sandbox/workspace/agents/system-status.yaml" >/dev/null
sbx ixora agents apply "$root/dev/sandbox/workspace/agents/system-triage" >/dev/null
for i in $(seq -w 1 10); do
  sed -e "s/^id: system-status$/id: perf-status-$i/" \
      -e "s/^name: System Status$/name: Perf Status $i/" \
      "$root/dev/sandbox/workspace/agents/system-status.yaml" > "$work/perf-status-$i.yaml"
  sbx ixora agents apply "$work/perf-status-$i.yaml" >/dev/null
done
sbx ixora agents list -o json | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>console.log(`seeded: ${JSON.parse(s).data.length} agents`))'
