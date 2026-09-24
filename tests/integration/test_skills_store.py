"""Integration tests for ``skills.store.SkillsStore`` on real Postgres.

Covers the append-only versioning, content-hash idempotency, one owner per
name (claim, admin append, the race to the unique index), the boot-time
dedupe of names held by several owners, builtin seeding from a folder tree
and the reserved-name guard.
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from skills.store import (
    SkillNameReservedError,
    SkillNameTakenError,
    SkillSecretError,
    SkillsStore,
    migrate_skills_table,
)

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\n# Runbook\n"


def _bundle(md: str = SKILL_MD, **extra: str) -> dict[str, str]:
    return {"SKILL.md": md, **extra}


def _as(who: str) -> dict:
    return {"owner": who, "is_admin": False}


class TestVersions:
    def test_push_versions_and_is_idempotent(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        rec1, action = store.push(_bundle(), **_as("alice"))
        assert action == "created"
        assert (rec1.name, rec1.version, rec1.owner, rec1.builtin) == (
            "ops-runbook",
            1,
            "alice",
            False,
        )
        assert rec1.instructions == "# Runbook"

        same, action = store.push(_bundle(), **_as("alice"))
        assert action == "unchanged"
        assert same.id == rec1.id

        rec2, action = store.push(
            _bundle(**{"references/jobs.md": "# Jobs\n"}), **_as("alice")
        )
        assert action == "created"
        assert rec2.version == 2
        assert rec2.references == ["jobs.md"]
        assert store.versions("ops-runbook") == [1, 2]
        assert sorted(store.version_ids("ops-runbook")) == sorted([rec1.id, rec2.id])

        latest = store.get("ops-runbook")
        assert latest is not None and latest.version == 2
        pinned = store.get("ops-runbook", version=1)
        assert pinned is not None and pinned.id == rec1.id
        assert store.get_by_id(rec1.id) is not None
        assert store.get("missing") is None
        assert store.owner_of("ops-runbook") == (True, "alice", False)
        assert store.owner_of("missing") == (False, None, False)

    def test_json_columns_round_trip(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        md = (
            "---\nname: ops-runbook\ndescription: d\nlicense: MIT\n"
            "metadata:\n  team: ops\n---\nbody\n"
        )
        rec, _ = store.push(
            _bundle(md, **{"scripts/check.py": "print(1)\n"}), **_as("alice")
        )
        fetched = store.get_by_id(rec.id)
        assert fetched is not None
        assert fetched.frontmatter["metadata"] == {"team": "ops"}
        assert fetched.files["scripts/check.py"] == "print(1)\n"
        assert fetched.scripts == ["check.py"]


class TestOwnership:
    def test_everyone_sees_every_name(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_as("alice"))
        store.push(_bundle(SKILL_MD.replace("ops-runbook", "db-tips")), **_as("bob"))
        assert [(r.name, r.owner) for r in store.list_skills()] == [
            ("db-tips", "bob"),
            ("ops-runbook", "alice"),
        ]

    def test_first_push_claims_the_name(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_as("alice"))
        with pytest.raises(SkillNameTakenError) as caught:
            store.push(_bundle(SKILL_MD.replace("Ops", "Bob")), **_as("bob"))
        assert caught.value.owner == "alice"
        assert "belongs to alice" in str(caught.value)
        # An unchanged push by a non-owner is refused too, not reported unchanged.
        with pytest.raises(SkillNameTakenError):
            store.push(_bundle(), **_as("sa:ci-nightly"))
        assert store.versions("ops-runbook") == [1]

    def test_admin_appends_under_the_existing_owner(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_as("alice"))
        rec, action = store.push(
            _bundle(SKILL_MD.replace("Ops", "Admin")), owner="admin", is_admin=True
        )
        assert (action, rec.version, rec.owner) == ("created", 2, "alice")
        assert store.owner_of("ops-runbook") == (True, "alice", False)

    def test_racing_first_pushes_become_name_taken(
        self, bound_engine: Engine, monkeypatch
    ) -> None:
        """Both pushers see a free name; the unique index lets one through."""
        store = SkillsStore(engine=bound_engine)
        real_get = store.get
        barrier = threading.Barrier(2)

        def get(name: str, version: int | None = None):
            result = real_get(name, version)
            barrier.wait(timeout=10)  # both have read before either inserts
            return result

        monkeypatch.setattr(store, "get", get)
        outcomes: dict[str, object] = {}

        def run(who: str) -> None:
            md = SKILL_MD.replace("Ops", who)
            try:
                outcomes[who] = store.push(_bundle(md), **_as(who))[0].owner
            except SkillNameTakenError as exc:
                outcomes[who] = exc

        threads = [threading.Thread(target=run, args=(w,)) for w in ("alice", "bob")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        winners = [w for w, o in outcomes.items() if o == w]
        losers = [o for o in outcomes.values() if isinstance(o, SkillNameTakenError)]
        assert len(winners) == 1 and len(losers) == 1
        assert losers[0].owner == winners[0]
        assert store.versions("ops-runbook") == [1]

    def test_delete_removes_every_version_and_spares_builtin(
        self, bound_engine: Engine
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_as("alice"))
        store.push(_bundle(**{"references/a.md": "a"}), **_as("alice"))
        assert store.delete("ops-runbook") == 2
        assert store.get("ops-runbook") is None

        store.push(_bundle(), owner=None, is_admin=False, builtin=True)
        assert store.delete("ops-runbook") == 0

    def test_secret_refused_before_anything_is_stored(
        self, bound_engine: Engine
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        token = "ghp_" + "a1B2" * 9
        with pytest.raises(SkillSecretError) as caught:
            store.push(_bundle(**{"references/x.md": f"t={token}\n"}), **_as("alice"))
        assert str(caught.value) == "references/x.md:1 (GitHub token)"
        assert store.get("ops-runbook") is None


class TestBootDedupe:
    """A database from before names were instance-wide."""

    @staticmethod
    def _legacy(engine: Engine, rows: list[tuple[str, int, str | None, bool, str]]):
        with engine.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS uq_ixora_skills_name_version"))
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS "
                    "uq_ixora_skills_name_version_owner ON ixora_skills "
                    "(name, version, COALESCE(user_id, ''))"
                )
            )
            for name, version, owner, builtin, created_at in rows:
                conn.execute(
                    text("""
                        INSERT INTO ixora_skills
                          (name, version, user_id, builtin, description,
                           instructions, content_hash, created_at)
                        VALUES (:name, :version, :owner, :builtin, 'd', 'i',
                                :hash, CAST(:created_at AS timestamptz))
                    """),
                    {
                        "name": name,
                        "version": version,
                        "owner": owner,
                        "builtin": builtin,
                        "hash": f"{name}-{owner}-{version}",
                        "created_at": created_at,
                    },
                )

    @staticmethod
    def _owners(engine: Engine) -> list[tuple[str, int, str | None]]:
        with engine.connect() as conn:
            return [
                (r[0], r[1], r[2])
                for r in conn.execute(
                    text(
                        "SELECT name, version, user_id FROM ixora_skills "
                        "ORDER BY name, version"
                    )
                )
            ]

    @staticmethod
    def _indexes(engine: Engine) -> set[str]:
        with engine.connect() as conn:
            return {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename = 'ixora_skills'"
                    )
                )
            }

    def test_keeps_builtin_else_oldest_owner_and_logs(
        self, bound_engine: Engine, caplog
    ) -> None:
        self._legacy(
            bound_engine,
            [
                # builtin wins even though bob pushed first
                ("ibmi", 1, "bob", False, "2026-01-01"),
                ("ibmi", 1, None, True, "2026-02-01"),
                # oldest first row wins: alice (Jan) over carol (Mar) and bob
                ("ops", 1, "carol", False, "2026-03-01"),
                ("ops", 1, "alice", False, "2026-01-15"),
                ("ops", 2, "alice", False, "2026-04-01"),
                ("ops", 1, "bob", False, "2026-02-01"),
                ("ops", 2, "bob", False, "2026-02-02"),
                # a single owner is untouched
                ("solo", 1, "dave", False, "2026-01-01"),
            ],
        )
        with caplog.at_level(logging.WARNING, logger="skills.store"):
            migrate_skills_table(bound_engine)

        assert self._owners(bound_engine) == [
            ("ibmi", 1, None),
            ("ops", 1, "alice"),
            ("ops", 2, "alice"),
            ("solo", 1, "dave"),
        ]
        indexes = self._indexes(bound_engine)
        assert "uq_ixora_skills_name_version" in indexes
        assert "uq_ixora_skills_name_version_owner" not in indexes

        messages = [r.getMessage() for r in caplog.records]
        assert len(messages) == 3
        assert any("'ibmi'" in m and "those of bob " in m for m in messages)
        assert any(
            "'ops'" in m and "rows of alice," in m and "carol" in m for m in messages
        )
        bob_ops = next(m for m in messages if "'ops'" in m and "those of bob " in m)
        assert "versions [1, 2]" in bob_ops

        # Idempotent: a second boot changes nothing and logs nothing.
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="skills.store"):
            migrate_skills_table(bound_engine)
        assert caplog.records == []
        assert len(self._owners(bound_engine)) == 4

    def test_building_a_store_does_not_dedupe(
        self, bound_engine: Engine, caplog
    ) -> None:
        """The dedupe is a boot step; a store (built per request) only
        creates what is missing."""
        self._legacy(
            bound_engine,
            [
                ("ops", 1, "alice", False, "2026-01-15"),
                ("ops", 2, "bob", False, "2026-02-01"),
            ],
        )
        with caplog.at_level(logging.WARNING, logger="skills.store"):
            SkillsStore(engine=bound_engine)
        assert caplog.records == []
        assert self._owners(bound_engine) == [("ops", 1, "alice"), ("ops", 2, "bob")]

        migrate_skills_table(bound_engine)
        assert self._owners(bound_engine) == [("ops", 1, "alice")]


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
        assert rec.builtin is True and rec.owner is None
        assert rec.references == ["a.md"]

        # Unchanged tree → no new version; changed SKILL.md → version 2.
        assert store.seed_builtin(root) == 0
        (good / "SKILL.md").write_text(SKILL_MD + "\nMore.\n")
        assert store.seed_builtin(root) == 1
        assert store.versions("ops-runbook") == [1, 2]

        with pytest.raises(SkillNameReservedError):
            store.push(_bundle(), owner="admin", is_admin=True)
        assert store.owner_of("ops-runbook") == (True, None, True)

    def test_seed_skips_a_name_a_user_already_owns(
        self, bound_engine: Engine, tmp_path: Path, caplog
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_as("alice"))
        folder = tmp_path / "ops-runbook"
        folder.mkdir()
        (folder / "SKILL.md").write_text(SKILL_MD + "\nBuiltin.\n")
        with caplog.at_level(logging.WARNING, logger="skills.store"):
            assert store.seed_builtin(tmp_path) == 0
        assert "belongs to alice" in caplog.text
        assert store.owner_of("ops-runbook") == (True, "alice", False)

    def test_seed_real_builtin_tree(self, bound_engine: Engine) -> None:
        """The repo's own ``.skills/`` must load: it is what boot seeds."""
        from agents.config import SKILLS_DIR

        store = SkillsStore(engine=bound_engine)
        assert store.seed_builtin(SKILLS_DIR) >= 1
        names = {r.name for r in store.list_skills()}
        assert {"ibmi", "sysadmin"} <= names
        assert all(r.builtin for r in store.list_skills())
