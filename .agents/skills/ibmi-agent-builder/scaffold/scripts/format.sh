#!/usr/bin/env bash
# Auto-format and sort imports. Safe to run anytime.
set -euo pipefail
cd "$(dirname "$0")/.."
ruff format .
ruff check --select I --fix .
