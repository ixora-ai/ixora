"""Skill references named in agent instructions resolve with get_skill_reference.

agno's ``get_skill_reference(skill_name, reference_path)`` accepts only a file
name listed under the skill's ``references/`` directory (``cl-etiquette.md``):
a bare stem or a ``references/`` prefix fails, and the agent has to retry.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INSTRUCTIONS = sorted((ROOT / "agents" / "instructions").glob("*.md"))
REFERENCES = {
    ref.name for ref in (ROOT / ".skills").glob("*/references/*.md") if ref.is_file()
}
# Every backticked ``*.md`` name, and every name after "load **`...`**".
_MD_NAME = re.compile(r"`([^`\s]+\.md)`")
_LOAD_TARGET = re.compile(r"load\s+\*\*`([^`]+)`\*\*")


@pytest.mark.parametrize("path", INSTRUCTIONS, ids=[p.name for p in INSTRUCTIONS])
def test_named_references_exist(path: Path) -> None:
    text = path.read_text()
    named = set(_MD_NAME.findall(text)) | set(_LOAD_TARGET.findall(text))
    unresolved = sorted(name for name in named if name not in REFERENCES)
    assert not unresolved, (
        f"{path.name} names references get_skill_reference cannot load: "
        f"{unresolved}. Use the bare file name, e.g. 'cl-etiquette.md'."
    )
