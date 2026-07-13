"""Validate every ``tools/*.yaml`` against the IBM i SQL tools config schema.

The create-agent skill writes per-agent tool files into ``tools/`` and the
``ibmi`` CLI consumes them. This is the same JSON Schema the IBM i MCP server
ships (``tools/sql-tools-config.schema.json``). Run via ``scripts/validate.sh``
or directly: ``python scripts/validate_tools.py``. Exit code is non-zero if any
file fails.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "tools" / "sql-tools-config.schema.json"
TOOLS_DIR = ROOT / "tools"


def main() -> int:
    schema = json.loads(SCHEMA_PATH.read_text())
    validator = jsonschema.Draft7Validator(schema)

    yaml_files = sorted(TOOLS_DIR.glob("*.yaml")) + sorted(TOOLS_DIR.glob("*.yml"))
    if not yaml_files:
        print("validate_tools: no tools/*.yaml files yet — nothing to check")
        return 0

    failures = 0
    for path in yaml_files:
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as exc:
            print(f"✘ {path.name}: invalid YAML: {exc}")
            failures += 1
            continue
        errors = sorted(validator.iter_errors(doc), key=lambda e: list(e.path))
        if errors:
            for err in errors:
                loc = "/".join(str(p) for p in err.path) or "(root)"
                print(f"✘ {path.name} [{loc}]: {err.message}")
            failures += len(errors)
        else:
            print(f"✓ {path.name}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
