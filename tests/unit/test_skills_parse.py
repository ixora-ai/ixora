"""Unit tests for the platform skills bundle parser (no database)."""

from __future__ import annotations

from pathlib import Path

import pytest

from skills.store import (
    MAX_FILES,
    SkillParseError,
    content_hash,
    parse_skill_files,
    read_skill_folder,
)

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
