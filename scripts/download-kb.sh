#!/usr/bin/env bash
# Download the Knowledge Base snapshot from IBM Box
set -euo pipefail

KB_URL="${KB_URL:-https://ibm.box.com/shared/static/j7dcmdw4bxpiu58hzix7tm2turdpg938.tar.gz}"
OUTPUT_DIR="$(cd "$(dirname "$0")/.." && pwd)/artifacts/index"
ARCHIVE="kb-2026-02.tar.gz"

mkdir -p "$OUTPUT_DIR"

echo "Downloading KB snapshot..."
curl -fSL "$KB_URL" -o "${OUTPUT_DIR}/${ARCHIVE}"

echo "Downloaded to ${OUTPUT_DIR}/${ARCHIVE}"
ls -lh "${OUTPUT_DIR}/${ARCHIVE}"
