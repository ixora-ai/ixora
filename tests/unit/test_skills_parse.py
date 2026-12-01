"""Unit tests for the platform skills bundle parser (no database)."""

from __future__ import annotations

import random
import re
import time
from pathlib import Path

import pytest

from skills.store import (
    MAX_FILES,
    SkillParseError,
    _split_frontmatter,
    content_hash,
    parse_skill_files,
    read_skill_folder,
)

# The frontmatter regex of agno's LocalSkills (agno/skills/loaders/local.py),
# which the platform's split must match.
_LOCAL_SKILLS_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_REPO = Path(__file__).resolve().parents[2]

SKILL_MD = """---
name: ops-runbook
description: Runbook for IBM i operations triage.
license: MIT
allowed-tools: [run_tool, validate_and_run_sql]
metadata:
  version: "1"
---
# Ops runbook

Start with `list_tools`.
"""


def test_parse_splits_frontmatter_and_discovers_files():
    files = {
        "SKILL.md": SKILL_MD,
        "references/jobs.md": "# Jobs\n",
        "scripts/check.py": "print('hi')\n",
    }
    parsed = parse_skill_files(files)
    assert parsed.name == "ops-runbook"
    assert parsed.description == "Runbook for IBM i operations triage."
    assert parsed.instructions.startswith("# Ops runbook")
    assert parsed.frontmatter["license"] == "MIT"
    assert parsed.frontmatter["allowed-tools"] == ["run_tool", "validate_and_run_sql"]
    assert parsed.files == files
    assert parsed.content_hash == content_hash(files)


def test_content_hash_is_order_independent_and_content_sensitive():
    a = {"SKILL.md": "x", "references/b.md": "y"}
    b = {"references/b.md": "y", "SKILL.md": "x"}
    assert content_hash(a) == content_hash(b)
    assert content_hash(a) != content_hash({**a, "SKILL.md": "x2"})


def test_name_falls_back_to_folder_name():
    body = "---\ndescription: No name here.\n---\nBody\n"
    parsed = parse_skill_files({"SKILL.md": body}, fallback_name="from-folder")
    assert parsed.name == "from-folder"
    with pytest.raises(
        SkillParseError, match="Missing required field in frontmatter: name"
    ):
        parse_skill_files({"SKILL.md": body})


@pytest.mark.parametrize(
    ("files", "fragment"),
    [
        ({}, "non-empty mapping"),
        ({"references/x.md": "x"}, "missing required SKILL.md"),
        ({"SKILL.md": "no frontmatter"}, "must start with YAML frontmatter"),
        ({"SKILL.md": "---\n- a list\n---\nb"}, "must be a YAML mapping"),
        (
            {"SKILL.md": "---\nname: Bad Name\ndescription: d\n---\nb"},
            "must be lowercase",
        ),
        ({"SKILL.md": SKILL_MD, "../etc/passwd": "x"}, "without '..'"),
        ({"SKILL.md": SKILL_MD, "/abs/path.md": "x"}, "without '..'"),
        ({"SKILL.md": SKILL_MD, "notes.md": "x"}, "only SKILL.md, references"),
        ({"SKILL.md": SKILL_MD, "assets/logo.png": "x"}, "only SKILL.md, references"),
        ({"SKILL.md": SKILL_MD, "references/a.md": 42}, "content must be text"),
        ({"SKILL.md": SKILL_MD, " references/a.md": "x"}, "empty or padded"),
    ],
)
def test_parse_rejects_invalid_bundles(files, fragment):
    with pytest.raises(SkillParseError) as exc_info:
        parse_skill_files(files)  # type: ignore[arg-type]
    assert any(fragment in e for e in exc_info.value.errors), exc_info.value.errors


def test_parse_enforces_size_limits():
    too_many = {"SKILL.md": SKILL_MD}
    too_many.update({f"references/{i}.md": "x" for i in range(MAX_FILES)})
    with pytest.raises(SkillParseError, match="at most"):
        parse_skill_files(too_many)
    with pytest.raises(SkillParseError, match="exceeds"):
        parse_skill_files(
            {"SKILL.md": SKILL_MD, "references/big.md": "x" * (1024 * 1024)}
        )


def test_read_skill_folder_matches_upload_shape(tmp_path: Path):
    folder = tmp_path / "ops-runbook"
    (folder / "references").mkdir(parents=True)
    (folder / "scripts" / "nested").mkdir(parents=True)
    (folder / "SKILL.md").write_text(SKILL_MD)
    (folder / "references" / "jobs.md").write_text("# Jobs\n")
    (folder / "scripts" / "nested" / "run.sh").write_text("echo hi\n")
    (folder / "README.md").write_text("ignored\n")
    files = read_skill_folder(folder)
    assert set(files) == {"SKILL.md", "references/jobs.md", "scripts/nested/run.sh"}
    parsed = parse_skill_files(files, fallback_name=folder.name)
    assert parsed.name == "ops-runbook"


def _local_skills_split(text: str) -> tuple[str, str] | None:
    match = _LOCAL_SKILLS_RE.match(text)
    return None if match is None else (match.group(1), match.group(2))


def test_the_frontmatter_split_matches_agnos_local_skills() -> None:
    shipped = [*_REPO.glob(".skills/**/SKILL.md"), *_REPO.glob(".agents/**/SKILL.md")]
    assert shipped
    for path in shipped:
        text = path.read_text()
        assert _split_frontmatter(text) == _local_skills_split(text), path

    # Blank runs, closings inside and after them, other whitespace, no closing.
    rng = random.Random(7)
    pieces = ["-", "---", "\n", "\n---", "\n\n", " ", "\t", "\r", "\xa0", "a", ":"]
    for _ in range(20_000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        if rng.random() < 0.8:
            text = "---" + text
        assert _split_frontmatter(text) == _local_skills_split(text), repr(text)


@pytest.mark.parametrize(
    "text",
    [
        "---" + "\n" * 32_000,
        "---" + " \n" * 16_000,
        "---" + "\n" * 32_000 + "name: x",
    ],
    ids=["blank-lines", "spaces-and-newlines", "no-closing"],
)
def test_the_frontmatter_split_is_linear(text: str) -> None:
    # agno's regex took about 4 s on each of these; the bound keeps a
    # regression from stalling the suite for long.
    started = time.monotonic()
    with pytest.raises(SkillParseError, match="must start with YAML frontmatter"):
        parse_skill_files({"SKILL.md": text})
    assert time.monotonic() - started < 0.5
