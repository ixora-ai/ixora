#!/usr/bin/env bash
# Download the Knowledge Base snapshot from GitHub Releases
set -euo pipefail

RELEASE_TAG="kb-2026-02"
OUTPUT_DIR="$(cd "$(dirname "$0")/.." && pwd)/artifacts/index"

mkdir -p "$OUTPUT_DIR"

echo "Downloading KB snapshot from release ${RELEASE_TAG}..."
gh release download "$RELEASE_TAG" --pattern "kb-2026-02.tar.gz" --dir "$OUTPUT_DIR" --clobber

echo "Downloaded to ${OUTPUT_DIR}/kb-2026-02.tar.gz"
ls -lh "${OUTPUT_DIR}/kb-2026-02.tar.gz"
