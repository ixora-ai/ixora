"""Regenerate the committed manifest JSON Schema.

    uv run python -m app.manifest        # writes docs/schemas/{agent,team}-manifest.v3.schema.json

CI runs ``make manifest-schema-check`` to fail when a committed file is stale.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.manifest.schema import manifest_json_schema_v3, team_manifest_json_schema_v3

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "docs" / "schemas"
SCHEMAS = {
    "agent-manifest.v3.schema.json": manifest_json_schema_v3,
    "team-manifest.v3.schema.json": team_manifest_json_schema_v3,
}


def main() -> None:
    SCHEMA_DIR.mkdir(parents=True, exist_ok=True)
    for name, schema in SCHEMAS.items():
        path = SCHEMA_DIR / name
        path.write_text(json.dumps(schema(), indent=2) + "\n")
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
