"""Integration tests for ``skills.store.SkillsStore`` on real Postgres.

Covers the append-only versioning, content-hash idempotency, the
shared-vs-owned visibility rules, builtin seeding from a folder tree and the
reserved-name guard.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.engine import Engine

from skills.store import SkillNameReservedError, SkillsStore

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\n# Runbook\n"


def _bundle(md: str = SKILL_MD, **extra: str) -> dict[str, str]:
    return {"SKILL.md": md, **extra}


class TestVersions:
    def test_push_versions_and_is_idempotent(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        rec1, action = store.push(_bundle())
        assert action == "created"
        assert (rec1.name, rec1.version, rec1.user_id, rec1.builtin) == (
            "ops-runbook",
            1,
            None,
            False,
        )
        assert rec1.instructions == "# Runbook"

        same, action = store.push(_bundle())
        assert action == "unchanged"
        assert same.id == rec1.id

        rec2, action = store.push(_bundle(**{"references/jobs.md": "# Jobs\n"}))
        assert action == "created"
        assert rec2.version == 2
        assert rec2.references == ["jobs.md"]
        assert store.versions("ops-runbook", user_id=None) == [1, 2]

        latest = store.get("ops-runbook")
        assert latest is not None and latest.version == 2
        pinned = store.get("ops-runbook", version=1)
        assert pinned is not None and pinned.id == rec1.id
        assert store.get_by_id(rec1.id) is not None
        assert store.get("missing") is None

    def test_json_columns_round_trip(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        md = (
            "---\nname: ops-runbook\ndescription: d\nlicense: MIT\n"
            "metadata:\n  team: ops\n---\nbody\n"
        )
        rec, _ = store.push(_bundle(md, **{"scripts/check.py": "print(1)\n"}))
        fetched = store.get_by_id(rec.id)
        assert fetched is not None
        assert fetched.frontmatter["metadata"] == {"team": "ops"}
        assert fetched.files["scripts/check.py"] == "print(1)\n"
        assert fetched.scripts == ["check.py"]


class TestVisibility:
    def test_owned_shadows_shared_and_scoping_hides_others(
        self, bound_engine: Engine
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle())  # shared
        store.push(_bundle(SKILL_MD.replace("Ops", "Bob")), user_id="bob")
        store.push(_bundle(SKILL_MD.replace("Ops", "Alice")), user_id="alice")

        # Unscoped: one row per name, owned rows preferred over shared.
        unscoped = {r.name: r for r in store.list_skills()}
        assert set(unscoped) == {"ops-runbook"}
        assert unscoped["ops-runbook"].user_id is not None

        alice = store.list_skills(scoped_user_id="alice")
        assert [(r.user_id, r.description) for r in alice] == [
            ("alice", "Alice triage.")
        ]
        got = store.get("ops-runbook", scoped_user_id="alice")
        assert got is not None and got.user_id == "alice"

        carol = store.list_skills(scoped_user_id="carol")
        assert [(r.user_id, r.description) for r in carol] == [(None, "Ops triage.")]

        # Versions are per owner.
        assert store.versions("ops-runbook", user_id="alice") == [1]
        assert store.versions("ops-runbook", user_id=None) == [1]

    def test_delete_is_owner_scoped_and_spares_builtin(
        self, bound_engine: Engine
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle())
        store.push(_bundle(SKILL_MD.replace("Ops", "Alice")), user_id="alice")
        assert store.delete("ops-runbook", user_id="alice") == 1
        assert (
            store.get("ops-runbook", scoped_user_id="alice") is not None
        )  # shared survives
        assert store.delete("ops-runbook", user_id=None) == 1
        assert store.get("ops-runbook") is None

        store.push(_bundle(), builtin=True)
        assert store.delete("ops-runbook", user_id=None) == 0


class TestBuiltin:
    def test_seed_builtin_from_folder_tree(
        self, bound_engine: Engine, tmp_path: Path
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        root = tmp_path / "skills"
        good = root / "ops-runbook"
        (good / "references").mkdir(parents=True)
        (good / "SKILL.md").write_text(SKILL_MD)
        (good / "references" / "a.md").write_text("ref\n")
        bad = root / "broken"
        bad.mkdir()
        (bad / "SKILL.md").write_text("no frontmatter\n")
        (root / "not-a-skill").mkdir()

        assert store.seed_builtin(root) == 1
        rec = store.get("ops-runbook")
        assert rec is not None
        assert rec.builtin is True and rec.user_id is None
        assert rec.references == ["a.md"]

        # Unchanged tree → no new version; changed SKILL.md → version 2.
        assert store.seed_builtin(root) == 0
        (good / "SKILL.md").write_text(SKILL_MD + "\nMore.\n")
        assert store.seed_builtin(root) == 1
        assert store.versions("ops-runbook", user_id=None) == [1, 2]

        with pytest.raises(SkillNameReservedError):
            store.push(_bundle(), user_id="alice")
        assert store.is_builtin_name("ops-runbook")

    def test_seed_real_builtin_tree(self, bound_engine: Engine) -> None:
        """The repo's own ``.skills/`` must load: it is what boot seeds."""
        from agents.config import SKILLS_DIR

        store = SkillsStore(engine=bound_engine)
        assert store.seed_builtin(SKILLS_DIR) >= 1
        names = {r.name for r in store.list_skills()}
        assert {"ibmi", "sysadmin"} <= names
        assert all(r.builtin for r in store.list_skills())
