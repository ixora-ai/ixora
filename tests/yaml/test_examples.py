"""Every example manifest in the example repositories validates against the
committed ixora/v3 schema: an agent's ``agent.yaml`` against the agent schema, a team's
``team.yaml`` against the team schema."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

from tests.fixtures.examples import EXAMPLES_DIR, manifests, requires_examples

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = json.loads((ROOT / "docs/schemas/agent-manifest.v3.schema.json").read_text())
EXAMPLES = manifests("agent.yaml")
TEAM_SCHEMA = json.loads(
    (ROOT / "docs/schemas/team-manifest.v3.schema.json").read_text()
)
TEAMS = manifests("team.yaml")

pytestmark = requires_examples


def test_there_are_examples() -> None:
    assert EXAMPLES


@pytest.mark.parametrize(
    "path", EXAMPLES, ids=[str(p.parent.relative_to(EXAMPLES_DIR)) for p in EXAMPLES]
)
def test_an_example_validates_against_the_v3_schema(path: Path) -> None:
    manifest = yaml.safe_load(path.read_text())
    assert manifest["apiVersion"] == "ixora/v3"
    errors = [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in Draft202012Validator(SCHEMA).iter_errors(manifest)
    ]
    assert errors == []


def test_there_are_team_examples() -> None:
    assert TEAMS


@pytest.mark.parametrize(
    "path", TEAMS, ids=[str(p.parent.relative_to(EXAMPLES_DIR)) for p in TEAMS]
)
def test_a_team_example_validates_against_the_team_schema(path: Path) -> None:
    manifest = yaml.safe_load(path.read_text())
    assert (manifest["apiVersion"], manifest["kind"]) == ("ixora/v3", "Team")
    errors = [
        f"{'/'.join(map(str, e.absolute_path))}: {e.message}"
        for e in Draft202012Validator(TEAM_SCHEMA).iter_errors(manifest)
    ]
    assert errors == []
    # Its members are example agents in the example repositories.
    examples = {p.parent.name for p in EXAMPLES}
    assert set(manifest["members"]) <= examples
