#!/bin/bash
# Snapshot Restore Script for iAssist RAG PoC
# Restores OpenSearch index from prebuilt snapshot on first boot
# Idempotent - safe to run multiple times
#
# Prerequisites: download the snapshot with ./scripts/download-kb.sh

set -e  # Exit on any error

# ============================================================================
# Configuration
# ============================================================================

OPENSEARCH_HOST="${OPENSEARCH_HOST:-localhost}"
OPENSEARCH_PORT="${OPENSEARCH_PORT:-9200}"
OPENSEARCH_URL="http://${OPENSEARCH_HOST}:${OPENSEARCH_PORT}"

# Snapshot repository configuration
REPO_NAME="iassist-snapshots"
REPO_PATH="/usr/share/opensearch/snapshots"
SNAPSHOT_NAME="kb-snapshot"  # Expected snapshot name in archive

# Index configuration
INDEX_NAME="${OPENSEARCH_INDEX:-ibmi-docs}"

# Marker file to track restore completion
RESTORE_MARKER="/usr/share/opensearch/data/.restore_complete"

# Retry configuration
MAX_RETRIES=30
RETRY_INTERVAL=10

# ============================================================================
# Logging Functions
# ============================================================================

log_info() {
    echo "[INFO] $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

log_error() {
    echo "[ERROR] $(date '+%Y-%m-%d %H:%M:%S') - $1" >&2
}

log_success() {
    echo "[SUCCESS] $(date '+%Y-%m-%d %H:%M:%S') - $1"
}

# ============================================================================
# Health Check Functions
# ============================================================================

# Wait for OpenSearch cluster to be ready
wait_for_opensearch() {
    log_info "Waiting for OpenSearch to be ready..."
    
    local retries=0
    while [ $retries -lt $MAX_RETRIES ]; do
        if curl -sf "${OPENSEARCH_URL}/_cluster/health" > /dev/null 2>&1; then
            log_success "OpenSearch is ready"
            return 0
        fi
        
        retries=$((retries + 1))
        log_info "OpenSearch not ready yet (attempt $retries/$MAX_RETRIES), waiting ${RETRY_INTERVAL}s..."
        sleep $RETRY_INTERVAL
    done
    
    log_error "OpenSearch failed to become ready after $MAX_RETRIES attempts"
    return 1
}

# Wait for cluster to reach green or yellow status
wait_for_cluster_health() {
    log_info "Waiting for cluster health to stabilize..."
    
    local retries=0
    while [ $retries -lt $MAX_RETRIES ]; do
        local health_status=$(curl -sf "${OPENSEARCH_URL}/_cluster/health" | grep -o '"status":"[^"]*"' | cut -d'"' -f4)
        
        if [ "$health_status" = "green" ] || [ "$health_status" = "yellow" ]; then
            log_success "Cluster health is $health_status"
            return 0
        fi
        
        retries=$((retries + 1))
        log_info "Cluster health is $health_status (attempt $retries/$MAX_RETRIES), waiting ${RETRY_INTERVAL}s..."
        sleep $RETRY_INTERVAL
    done
    
    log_error "Cluster health did not stabilize after $MAX_RETRIES attempts"
    return 1
}

# ============================================================================
# Snapshot Repository Functions
# ============================================================================

# Register snapshot repository
register_repository() {
    log_info "Registering snapshot repository: $REPO_NAME"
    
    # Check if repository already exists
    if curl -sf "${OPENSEARCH_URL}/_snapshot/${REPO_NAME}" > /dev/null 2>&1; then
        log_info "Repository $REPO_NAME already exists"
        return 0
    fi
    
    # Register new repository
    local response=$(curl -sf -X PUT "${OPENSEARCH_URL}/_snapshot/${REPO_NAME}" \
        -H 'Content-Type: application/json' \
        -d "{
            \"type\": \"fs\",
            \"settings\": {
                \"location\": \"${REPO_PATH}\",
                \"compress\": true,
                \"chunk_size\": \"100mb\"
            }
        }")
    
    if echo "$response" | grep -q '"acknowledged":true'; then
        log_success "Repository registered successfully"
        return 0
    else
        log_error "Failed to register repository: $response"
        return 1
    fi
}

# Verify snapshot exists in repository
verify_snapshot() {
    log_info "Verifying snapshot exists: $SNAPSHOT_NAME"
    
    local response=$(curl -sf "${OPENSEARCH_URL}/_snapshot/${REPO_NAME}/${SNAPSHOT_NAME}")
    
    if echo "$response" | grep -q '"state":"SUCCESS"'; then
        log_success "Snapshot verified: $SNAPSHOT_NAME"
        return 0
    else
        log_error "Snapshot not found or invalid: $response"
        return 1
    fi
}

# ============================================================================
# Index Restore Functions
# ============================================================================

# Check if index already exists
index_exists() {
    if curl -sf "${OPENSEARCH_URL}/${INDEX_NAME}" > /dev/null 2>&1; then
        return 0
    else
        return 1
    fi
}

# Restore index from snapshot
restore_index() {
    log_info "Restoring index from snapshot: $INDEX_NAME"
    
    # Check if index already exists
    if index_exists; then
        log_info "Index $INDEX_NAME already exists, skipping restore"
        return 0
    fi
    
    # Restore snapshot
    local response=$(curl -sf -X POST "${OPENSEARCH_URL}/_snapshot/${REPO_NAME}/${SNAPSHOT_NAME}/_restore" \
        -H 'Content-Type: application/json' \
        -d "{
            \"indices\": \"${INDEX_NAME}\",
            \"ignore_unavailable\": false,
            \"include_global_state\": false,
            \"rename_pattern\": \"(.+)\",
            \"rename_replacement\": \"\$1\",
            \"include_aliases\": true
        }")
    
    if echo "$response" | grep -q '"accepted":true'; then
        log_success "Restore initiated successfully"
        return 0
    else
        log_error "Failed to initiate restore: $response"
        return 1
    fi
}

# Wait for restore operation to complete
wait_for_restore() {
    log_info "Waiting for restore operation to complete..."
    
    local retries=0
    while [ $retries -lt $MAX_RETRIES ]; do
        # Check restore status
        local response=$(curl -sf "${OPENSEARCH_URL}/_snapshot/${REPO_NAME}/${SNAPSHOT_NAME}/_status")
        
        # If no active restore operations, check if index exists
        if ! echo "$response" | grep -q '"state":"STARTED"'; then
            if index_exists; then
                log_success "Restore completed successfully"
                return 0
            fi
        fi
        
        retries=$((retries + 1))
        log_info "Restore in progress (attempt $retries/$MAX_RETRIES), waiting ${RETRY_INTERVAL}s..."
        sleep $RETRY_INTERVAL
    done
    
    log_error "Restore did not complete after $MAX_RETRIES attempts"
    return 1
}

# ============================================================================
# Marker File Functions
# ============================================================================

# Check if restore has already been completed
is_restore_complete() {
    if [ -f "$RESTORE_MARKER" ]; then
        return 0
    else
        return 1
    fi
}

# Mark restore as complete
mark_restore_complete() {
    log_info "Creating restore completion marker"
    echo "$(date '+%Y-%m-%d %H:%M:%S')" > "$RESTORE_MARKER"
    log_success "Restore marked as complete"
}

# ============================================================================
# Main Execution
# ============================================================================

main() {
    log_info "Starting snapshot restore process"
    log_info "OpenSearch URL: $OPENSEARCH_URL"
    log_info "Repository: $REPO_NAME at $REPO_PATH"
    log_info "Index: $INDEX_NAME"
    
    # Check if restore already completed
    if is_restore_complete; then
        log_info "Restore already completed (marker file exists)"
        log_info "To force re-restore, delete: $RESTORE_MARKER"
        exit 0
    fi
    
    # Wait for OpenSearch to be ready
    if ! wait_for_opensearch; then
        log_error "OpenSearch is not available"
        exit 1
    fi
    
    # Register snapshot repository
    if ! register_repository; then
        log_error "Failed to register snapshot repository"
        exit 1
    fi
    
    # Verify snapshot exists
    if ! verify_snapshot; then
        log_error "Snapshot verification failed"
        log_error "Ensure snapshot archive is present in: $REPO_PATH"
        exit 1
    fi
    
    # Restore index from snapshot
    if ! restore_index; then
        log_error "Failed to restore index"
        exit 1
    fi
    
    # Wait for restore to complete
    if ! wait_for_restore; then
        log_error "Restore operation did not complete successfully"
        exit 1
    fi
    
    # Wait for cluster health to stabilize
    if ! wait_for_cluster_health; then
        log_error "Cluster health did not stabilize after restore"
        exit 1
    fi
    
    # Mark restore as complete
    mark_restore_complete
    
    log_success "Snapshot restore process completed successfully"
    log_info "Index $INDEX_NAME is ready for queries"
}

# Run main function
main "$@"


