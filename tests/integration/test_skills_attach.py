"""A DB-backed agent compiled with ``skills:`` comes back with them attached.

Round trip on real Postgres: push a skill → compile a manifest bundle
referencing it → persist the component through agno's db layer → load it the
way AgentOS does (``get_agent_by_id`` → ``Agent.from_dict``) and prove the
skill tools and system-prompt snippet are live. Also covers the delete guard.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from agno.agent.agent import get_agent_by_id
from agno.db.base import ComponentType

import app._agent_load  # noqa: F401  — installs the from_dict patch
import skills.loader as loader_mod
from app.manifest import Bundle, compile_bundle
from auth.principals import Principal
from skills.loader import clear_cache
from skills.store import SkillsStore

SKILL_MD = (
    "---\nname: ops-runbook\ndescription: Ops triage.\n---\n"
    "# Runbook\n\nRead references/jobs.md first.\n"
)


ALICE = Principal(uuid4(), "alice", "member", False)
BOB = Principal(uuid4(), "bob", "member", False)


def _config(
    agent_id: str, name: str, skills: list[str], applier: Principal | None = None
) -> dict:
    manifest = {
        "apiVersion": "ixora/v3",
        "kind": "Agent",
        "id": agent_id,
        "name": name,
        "skills": skills,
    }
    bundle = Bundle.model_validate({"manifest": manifest})
    return compile_bundle(bundle, principal=applier).config


@pytest.fixture
def store(bound_engine) -> SkillsStore:  # type: ignore[no-untyped-def]
    return SkillsStore(engine=bound_engine)


@pytest.fixture
def agno_db(test_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    return get_postgres_db()


@pytest.fixture
def created(agno_db) -> Iterator[list[str]]:  # type: ignore[no-untyped-def]
    ids: list[str] = []
    yield ids
    for cid in ids:
        try:
            agno_db.delete_component(cid, hard_delete=True)
        except Exception:  # pragma: no cover — best-effort cleanup
            pass


@pytest.fixture(autouse=True)
def _ramdir(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(loader_mod, "SKILLS_RAMDIR", tmp_path)
    clear_cache()
    yield
    clear_cache()


def test_round_trip_attaches_skills_to_db_backed_agent(store, agno_db, created):
    rec, _ = store.push(
        {
            "SKILL.md": SKILL_MD,
            "references/jobs.md": "# Jobs\n",
            "scripts/x.py": "print(1)\n",
        },
        scope="personal",
        owner="alice",
    )
    # An instance skill of the same name: alice's own wins for her, bob gets it.
    shared, _ = store.push(
        {"SKILL.md": SKILL_MD + "\nShared.\n"}, scope="instance", pushed_by="admin"
    )
    assert _config("skills-rt", "Skills RT", ["ops-runbook"], BOB)["dependencies"][
        "skills"
    ] == [{"id": shared.id, "name": "ops-runbook", "version": 1}]
    config = _config("skills-rt", "Skills RT", ["ops-runbook"], ALICE)
    assert config["dependencies"]["skills"] == [
        {"id": rec.id, "name": "ops-runbook", "version": 1}
    ]
    agno_db.create_component_with_config(
        component_id="skills-rt",
        component_type=ComponentType.AGENT,
        name="Skills RT",
        config=config,
        stage="published",
    )
    created.append("skills-rt")

    from registry import create_registry

    agent = get_agent_by_id(agno_db, "skills-rt", registry=create_registry())
    assert agent is not None
    assert agent.skills is not None
    assert agent.skills.get_skill_names() == ["ops-runbook"]
    assert "ops-runbook" in agent.skills.get_system_prompt_snippet()
    tools = {t.name: t for t in agent.skills.get_tools()}
    loaded = json.loads(tools["get_skill_instructions"].entrypoint("ops-runbook"))
    assert loaded["instructions"].startswith("# Runbook")
    ref = json.loads(tools["get_skill_reference"].entrypoint("ops-runbook", "jobs.md"))
    assert ref["content"] == "# Jobs\n"
    ran = json.loads(tools["get_skill_script"].entrypoint("ops-runbook", "x.py", True))
    assert "disabled" in ran["error"]

    # The store now knows the component references the skill; delete is guarded.
    assert store.referenced_by([rec.id]) == [
        {"component_id": "skills-rt", "name": "Skills RT", "version": 1}
    ]
    assert store.referenced_by(["00000000-0000-0000-0000-000000000000"]) == []


def test_referenced_by_ignores_archived_and_old_versions(store, agno_db, created):
    rec, _ = store.push({"SKILL.md": SKILL_MD}, scope="instance", pushed_by="admin")
    cfg = _config("skills-old", "Old", ["ops-runbook"])
    agno_db.create_component_with_config(
        component_id="skills-old",
        component_type=ComponentType.AGENT,
        name="Old",
        config=cfg,
        stage="published",
    )
    created.append("skills-old")
    assert [r["component_id"] for r in store.referenced_by([rec.id])] == ["skills-old"]

    # A newer skill version does not move the pin: the row still says version 1.
    newer, _ = store.push(
        {"SKILL.md": SKILL_MD, "references/x.md": "x"},
        scope="instance",
        pushed_by="admin",
    )
    assert newer.version == 2
    refs = store.referenced_by(store.version_ids("ops-runbook", scope="instance"))
    assert refs == [{"component_id": "skills-old", "name": "Old", "version": 1}]

    # A new current version without the skill releases it.
    without = _config("skills-old", "Old", [])
    agno_db.upsert_config(component_id="skills-old", config=without, stage="published")
    assert store.referenced_by([rec.id]) == []
