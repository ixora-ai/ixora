"""Skills under .agents/skills/ are for people who work on this repo.

`npx skills` scans that folder when a user installs from the repo URL. A skill
with `metadata.internal: true` is left out, and its frontmatter must be strict
YAML for the installer to read that key.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
REPO_SKILLS = sorted((ROOT / ".agents/skills").glob("*/SKILL.md"))


def test_repo_skills_exist() -> None:
    assert REPO_SKILLS


@pytest.mark.parametrize("path", REPO_SKILLS, ids=lambda p: p.parent.name)
def test_repo_skill_is_hidden_from_skill_installers(path: Path) -> None:
    match = re.match(r"^---\n(.*?)\n---\n", path.read_text(), re.S)
    assert match, f"{path} has no frontmatter"
    frontmatter = yaml.safe_load(match.group(1))
    assert frontmatter["name"] == path.parent.name
    assert isinstance(frontmatter["description"], str)
    assert frontmatter["metadata"] == {"internal": True}
