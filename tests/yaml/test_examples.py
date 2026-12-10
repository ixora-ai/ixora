"""Every example manifest under ``examples/`` validates against the committed
ixora/v3 schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "docs/schemas/agent-manifest.v3.schema.json").read_text())
EXAMPLES = sorted((ROOT / "examples").rglob("agent.yaml"))


def test_there_are_examples() -> None:
    assert EXAMPLES


@pytest.mark.parametrize(
    "path", EXAMPLES, ids=[str(p.parent.relative_to(ROOT)) for p in EXAMPLES]
)
def test_an_example_validates_against_the_v3_schema(path: Path) -> None:
    manifest = yaml.safe_load(path.read_text())
    assert manifest["apiVersion"] == "ixora/v3"
    errors = [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in Draft202012Validator(SCHEMA).iter_errors(manifest)
    ]
    assert errors == []
