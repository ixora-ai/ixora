"""Unit tests for the stored-skills loader and the ``from_dict`` attach patch."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from agno.agent import Agent

import skills.loader as loader_mod
from skills.loader import (
    PlatformSkills,
    StoredSkills,
    clear_cache,
    materialize,
    skills_for_refs,
)
from skills.store import SkillRecord


def _record(skill_id: str = "abc", **overrides) -> SkillRecord:
    files = {
        "SKILL.md": "---\nname: ops-runbook\ndescription: Ops.\n---\n# Runbook\n",
        "references/jobs.md": "# Jobs\n",
        "scripts/check.py": "print('hi')\n",
    }
    base = dict(
        id=skill_id,
        name="ops-runbook",
        version=2,
        user_id=None,
        builtin=False,
        description="Ops.",
        instructions="# Runbook",
        frontmatter={"name": "ops-runbook", "description": "Ops.", "license": "MIT"},
        files=files,
        content_hash="h1",
        created_at=datetime(2026, 9, 17, tzinfo=timezone.utc),
    )
    base.update(overrides)
    return SkillRecord(**base)


class FakeStore:
    def __init__(self, *records: SkillRecord) -> None:
        self.by_id = {r.id: r for r in records}
        self.calls = 0

    def get_by_id(self, skill_id: str) -> SkillRecord | None:
        self.calls += 1
        return self.by_id.get(skill_id)


@pytest.fixture(autouse=True)
def _fresh_cache():
    clear_cache()
    yield
    clear_cache()


def test_materialize_writes_once(tmp_path: Path):
    rec = _record()
    folder = materialize(rec, tmp_path)
    assert (folder / "SKILL.md").read_text().startswith("---")
    assert (folder / "references" / "jobs.md").read_text() == "# Jobs\n"
    (folder / "references" / "jobs.md").write_text("edited")
    assert materialize(rec, tmp_path) == folder
    assert (folder / "references" / "jobs.md").read_text() == "edited"  # not rewritten


def test_stored_skills_loads_agno_skill_objects(tmp_path: Path):
    skills = PlatformSkills(loaders=[StoredSkills([_record()], tmp_path)])
    assert skills.get_skill_names() == ["ops-runbook"]
    skill = skills.get_skill("ops-runbook")
    assert skill is not None
    assert skill.instructions == "# Runbook"
    assert skill.scripts == ["check.py"]
    assert skill.references == ["jobs.md"]
    assert skill.license == "MIT"
    assert skill.source_path == str(tmp_path / "abc")
    snippet = skills.get_system_prompt_snippet()
    assert "ops-runbook" in snippet
    assert {t.name for t in skills.get_tools()} == {
        "get_skill_instructions",
        "get_skill_reference",
        "get_skill_script",
    }


def test_platform_skills_tools_read_but_never_execute(tmp_path: Path):
    skills = PlatformSkills(loaders=[StoredSkills([_record()], tmp_path)])
    ref = json.loads(skills._get_skill_reference("ops-runbook", "jobs.md"))
    assert ref["content"] == "# Jobs\n"
    read = json.loads(skills._get_skill_script("ops-runbook", "check.py"))
    assert read.get("content") == "print('hi')\n"
    ran = json.loads(skills._get_skill_script("ops-runbook", "check.py", execute=True))
    assert "disabled" in ran["error"]
    # The registered tool entrypoint is the override, not agno's.
    script_tool = next(t for t in skills.get_tools() if t.name == "get_skill_script")
    assert script_tool.entrypoint == skills._get_skill_script


def test_skills_for_refs_caches_per_id_tuple_and_skips_missing(monkeypatch, tmp_path):
    store = FakeStore(_record("a"), _record("b", name="other"))
    monkeypatch.setattr(loader_mod, "SKILLS_RAMDIR", tmp_path)
    monkeypatch.setattr("skills.router.get_skills_store", lambda: store)

    assert skills_for_refs(None) is None
    assert skills_for_refs([]) is None
    assert skills_for_refs([{"name": "no-id"}]) is None

    first = skills_for_refs([{"id": "a", "name": "ops-runbook", "version": 2}])
    assert first is not None and first.get_skill_names() == ["ops-runbook"]
    assert skills_for_refs([{"id": "a"}]) is first  # cached
    assert store.calls == 1

    partial = skills_for_refs([{"id": "a"}, {"id": "gone"}])
    assert partial is not None and partial.get_skill_names() == ["ops-runbook"]
    assert skills_for_refs([{"id": "gone"}]) is None


def test_from_dict_patch_attaches_skills(monkeypatch, tmp_path):
    import app._skills_attach  # noqa: F401  — installs the patch
    import agno.agent._storage as storage

    assert getattr(storage, "_ixora_skills_patched", False)
    store = FakeStore(_record("a"))
    monkeypatch.setattr(loader_mod, "SKILLS_RAMDIR", tmp_path)
    monkeypatch.setattr("skills.router.get_skills_store", lambda: store)

    plain = Agent.from_dict({"name": "no-skills", "dependencies": {"x": 1}})
    assert plain.skills is None

    agent = Agent.from_dict(
        {
            "name": "with-skills",
            "dependencies": {
                "skills": [{"id": "a", "name": "ops-runbook", "version": 2}]
            },
        }
    )
    assert agent.skills is not None
    assert agent.skills.get_skill_names() == ["ops-runbook"]
    assert agent.dependencies == {
        "skills": [{"id": "a", "name": "ops-runbook", "version": 2}]
    }

    # A broken store never breaks the load.
    monkeypatch.setattr(
        "skills.router.get_skills_store",
        lambda: (_ for _ in ()).throw(RuntimeError("db")),
    )
    clear_cache()
    agent = Agent.from_dict({"name": "x", "dependencies": {"skills": [{"id": "b"}]}})
    assert agent.skills is None
