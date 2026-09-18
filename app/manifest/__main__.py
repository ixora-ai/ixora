"""Regenerate the committed manifest JSON Schema.

    uv run python -m app.manifest        # writes docs/schemas/agent-manifest.v1.schema.json

CI runs ``make manifest-schema-check`` to fail when the committed file is stale.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.manifest.schema import manifest_json_schema

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "agent-manifest.v1.schema.json"
)


def main() -> None:
    SCHEMA_PATH.parent.mkdir(parents=True, exist_ok=True)
    SCHEMA_PATH.write_text(json.dumps(manifest_json_schema(), indent=2) + "\n")
    print(f"Wrote {SCHEMA_PATH}")


if __name__ == "__main__":
    main()
