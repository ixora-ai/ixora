#!/bin/bash

############################################################################
#
#    OpenSearch Entrypoint — Railway
#
#    Starts OpenSearch, waits for it to be healthy, then restores the
#    knowledge base snapshot on first boot. Subsequent restarts skip
#    the restore (idempotent via restore-snapshot.sh marker file).
#
############################################################################

set -e

OPENSEARCH_HOST="localhost"
OPENSEARCH_PORT="${OPENSEARCH_PORT:-9200}"
export OPENSEARCH_HOST OPENSEARCH_PORT

# ── Start OpenSearch in background ─────────────────────────────────────────
echo "[entrypoint] Starting OpenSearch..."
/usr/share/opensearch/opensearch-docker-entrypoint.sh &
OS_PID=$!

# ── Wait for cluster to become ready ──────────────────────────────────────
echo "[entrypoint] Waiting for OpenSearch to be ready..."
MAX_WAIT=120
WAITED=0
while ! curl -sf "http://localhost:9200/_cluster/health" > /dev/null 2>&1; do
    sleep 2
    WAITED=$((WAITED + 2))
    if [ $WAITED -ge $MAX_WAIT ]; then
        echo "[entrypoint] OpenSearch did not become ready within ${MAX_WAIT}s"
        exit 1
    fi
done
echo "[entrypoint] OpenSearch is ready (waited ${WAITED}s)"

# ── Restore snapshot (idempotent) ─────────────────────────────────────────
echo "[entrypoint] Running snapshot restore..."
bash /usr/local/bin/restore-snapshot.sh
echo "[entrypoint] Snapshot restore complete"

# ── Bring OpenSearch to foreground ────────────────────────────────────────
wait $OS_PID
