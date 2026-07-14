#!/usr/bin/env bash
# Lint + type-check the workbench, and validate every tools/*.yaml against the
# IBM i SQL tools config schema. Reports problems; does not fix.
set -euo pipefail
cd "$(dirname "$0")/.."
ruff check .
mypy app agents db
python scripts/validate_tools.py
