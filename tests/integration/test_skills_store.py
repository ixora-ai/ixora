"""Integration tests for ``skills.store.SkillsStore`` on real Postgres.

Covers the append-only versioning and content-hash idempotency per namespace,
scopes (one name in builtin, instance and several people's personal scopes at
once, resolved most specific first), the race of two pushes into one
namespace, the boot upgrade of a table from before scopes, and builtin
seeding from a folder tree.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from skills.store import (
    SkillSecretError,
    SkillsStore,
    migrate_skills_table,
)

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\n# Runbook\n"
IBMI_MD = "---\nname: ibmi\ndescription: {who}.\n---\nBody\n"


def _bundle(md: str = SKILL_MD, **extra: str) -> dict[str, str]:
    return {"SKILL.md": md, **extra}


def _alice() -> dict:
    return {"scope": "personal", "owner": "alice"}


class TestVersions:
    def test_push_versions_and_is_idempotent(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        rec1, action = store.push(_bundle(), **_alice())
        assert action == "created"
        assert (rec1.name, rec1.version, rec1.scope, rec1.owner, rec1.builtin) == (
            "ops-runbook",
            1,
            "personal",
            "alice",
            False,
        )
        assert rec1.instructions == "# Runbook"

        same, action = store.push(_bundle(), **_alice())
        assert action == "unchanged"
        assert same.id == rec1.id

        rec2, action = store.push(
            _bundle(**{"references/jobs.md": "# Jobs\n"}), **_alice()
        )
        assert (action, rec2.version, rec2.references) == ("created", 2, ["jobs.md"])
        assert store.versions("ops-runbook", **_alice()) == [1, 2]
        assert sorted(store.version_ids("ops-runbook", **_alice())) == sorted(
            [rec1.id, rec2.id]
        )

        latest = store.get("ops-runbook", **_alice())
        assert latest is not None and latest.version == 2
        pinned = store.get("ops-runbook", version=1, **_alice())
        assert pinned is not None and pinned.id == rec1.id
        assert store.get_by_id(rec1.id) is not None
        assert store.get("ops-runbook", scope="instance") is None

    def test_json_columns_round_trip(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        md = (
            "---\nname: ops-runbook\ndescription: d\nlicense: MIT\n"
            "metadata:\n  team: ops\n---\nbody\n"
        )
        rec, _ = store.push(
            _bundle(md, **{"scripts/check.py": "print(1)\n"}), **_alice()
        )
        fetched = store.get_by_id(rec.id)
        assert fetched is not None
        assert fetched.frontmatter["metadata"] == {"team": "ops"}
        assert fetched.files["scripts/check.py"] == "print(1)\n"
        assert fetched.scripts == ["check.py"]

    def test_secret_refused_before_anything_is_stored(
        self, bound_engine: Engine
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        token = "ghp_" + "a1B2" * 9
        with pytest.raises(SkillSecretError) as caught:
            store.push(_bundle(**{"references/x.md": f"t={token}\n"}), **_alice())
        assert str(caught.value) == "references/x.md:1 (GitHub token)"
        # Admins' instance pushes are scanned too.
        with pytest.raises(SkillSecretError):
            store.push(
                _bundle(**{"references/x.md": f"t={token}\n"}),
                scope="instance",
                pushed_by="admin",
            )
        assert store.list_skills() == []


class TestScopes:
    @staticmethod
    def _ibmi_everywhere(store: SkillsStore) -> None:
        store.push(_bundle(IBMI_MD.format(who="Builtin")), scope="builtin")
        store.push(
            _bundle(IBMI_MD.format(who="Shop")), scope="instance", pushed_by="admin"
        )
        store.push(_bundle(IBMI_MD.format(who="Alice")), **_alice())
        store.push(_bundle(IBMI_MD.format(who="Bob")), scope="personal", owner="bob")

    def test_one_name_lives_in_every_namespace(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        self._ibmi_everywhere(store)
        everyone = store.list_skills()
        assert [(r.scope, r.owner, r.version) for r in everyone] == [
            ("personal", "alice", 1),
            ("personal", "bob", 1),
            ("instance", None, 1),
            ("builtin", None, 1),
        ]
        with bound_engine.connect() as conn:
            pushed_by = conn.execute(
                text("SELECT scope, pushed_by FROM ixora_skills ORDER BY scope")
            ).all()
        assert [tuple(r) for r in pushed_by] == [
            ("builtin", None),
            ("instance", "admin"),
            ("personal", None),
            ("personal", None),
        ]

    @pytest.mark.parametrize(
        ("person", "expected"),
        [
            ("alice", ("personal", "alice")),
            ("bob", ("personal", "bob")),
            ("carol", ("instance", None)),
            (None, ("instance", None)),
        ],
    )
    def test_a_name_resolves_most_specific_first(
        self, bound_engine: Engine, person, expected
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        self._ibmi_everywhere(store)
        assert store.resolve("ibmi", person=person) == expected
        assert store.resolve("ibmi", person=person, scope="builtin") == (
            "builtin",
            None,
        )
        assert store.resolve("nope", person=person) is None

        store.delete("ibmi", scope="instance")
        fallback = ("builtin", None) if expected[0] == "instance" else expected
        assert store.resolve("ibmi", person=person) == fallback

    def test_a_list_filters_by_scope_or_owner(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        self._ibmi_everywhere(store)
        store.push(_bundle(IBMI_MD.format(who="Alice v2")), **_alice())
        assert [
            (r.scope, r.owner, r.version) for r in store.list_skills(owner="alice")
        ] == [("personal", "alice", 2)]
        assert [r.scope for r in store.list_skills(owner="carol")] == []
        assert [r.owner for r in store.list_skills(scope="personal")] == [
            "alice",
            "bob",
        ]
        assert [r.scope for r in store.list_skills(scope="builtin")] == ["builtin"]

    def test_delete_removes_one_namespace(self, bound_engine: Engine) -> None:
        store = SkillsStore(engine=bound_engine)
        self._ibmi_everywhere(store)
        store.push(_bundle(IBMI_MD.format(who="Alice v2")), **_alice())
        assert store.delete("ibmi", **_alice()) == 2
        assert store.versions("ibmi", **_alice()) == []
        assert store.versions("ibmi", scope="personal", owner="bob") == [1]
        assert store.versions("ibmi", scope="instance") == [1]
        assert store.versions("ibmi", scope="builtin") == [1]

    def test_racing_pushes_into_one_namespace_both_land(
        self, bound_engine: Engine, monkeypatch
    ) -> None:
        """Both pushers read no version; the unique index lets one insert v1
        and the other retries as v2."""
        store = SkillsStore(engine=bound_engine)
        real_get = store.get
        barrier = threading.Barrier(2)
        first_reads: set[str] = set()

        def get(name: str, **kwargs):
            result = real_get(name, **kwargs)
            who = threading.current_thread().name
            if who not in first_reads:
                first_reads.add(who)
                barrier.wait(timeout=10)  # both have read before either inserts
            return result

        monkeypatch.setattr(store, "get", get)
        outcomes: dict[str, object] = {}

        def run(who: str) -> None:
            md = SKILL_MD.replace("Ops", who)
            try:
                outcomes[who] = store.push(_bundle(md), **_alice())[0].version
            except Exception as exc:  # noqa: BLE001 — recorded for the assert
                outcomes[who] = exc

        threads = [threading.Thread(target=run, args=(w,), name=w) for w in "ab"]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert sorted(outcomes.values()) == [1, 2]  # type: ignore[type-var]
        assert store.versions("ops-runbook", **_alice()) == [1, 2]


class TestBootMigration:
    """A table from before scopes: a ``builtin`` flag, owners in ``user_id``,
    one name under several owners (the per-owner index of the first builds),
    and a row pushed where agno recorded no caller."""

    @pytest.fixture
    def legacy(self, bound_engine: Engine) -> Iterator[Engine]:
        rows = [
            # name, version, owner, builtin
            ("ibmi", 1, None, True),
            ("ibmi", 2, None, True),
            ("ibmi", 1, "bob", False),  # a builtin name pushed before reservation
            ("ops", 1, "alice", False),
            ("ops", 2, "alice", False),
            ("ops", 1, "bob", False),
            ("notes", 1, None, False),  # IXORA_AUTH=none: no owner recorded
        ]
        with bound_engine.begin() as conn:
            conn.execute(text("DROP TABLE ixora_skills"))
            conn.execute(
                text("""
                    CREATE TABLE ixora_skills (
                        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                        name VARCHAR(64) NOT NULL,
                        version INTEGER NOT NULL,
                        user_id VARCHAR,
                        builtin BOOLEAN NOT NULL DEFAULT FALSE,
                        description TEXT NOT NULL,
                        instructions TEXT NOT NULL,
                        frontmatter JSONB NOT NULL DEFAULT '{}'::jsonb,
                        files JSONB NOT NULL DEFAULT '{}'::jsonb,
                        content_hash VARCHAR(64) NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                    )
                """)
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX uq_ixora_skills_name_version_owner "
                    "ON ixora_skills (name, version, COALESCE(user_id, ''))"
                )
            )
            for name, version, owner, builtin in rows:
                conn.execute(
                    text("""
                        INSERT INTO ixora_skills (name, version, user_id, builtin,
                          description, instructions, content_hash, files)
                        VALUES (:name, :version, :owner, :builtin, :owner_d, 'i',
                          :hash, CAST(:files AS jsonb))
                    """),
                    {
                        "name": name,
                        "version": version,
                        "owner": owner,
                        "builtin": builtin,
                        "owner_d": f"{owner}'s",
                        "hash": f"{name}-{owner}-{version}",
                        "files": '{"SKILL.md": "x"}',
                    },
                )
        try:
            yield bound_engine
        finally:
            # Never leave the shared test database in the old shape.
            with bound_engine.begin() as conn:
                conn.execute(text("DROP TABLE IF EXISTS ixora_skills"))
            migrate_skills_table(bound_engine)

    @staticmethod
    def _rows(engine: Engine) -> list[tuple]:
        with engine.connect() as conn:
            return [
                tuple(r)
                for r in conn.execute(
                    text(
                        "SELECT name, version, scope, user_id FROM ixora_skills "
                        "ORDER BY name, scope, user_id NULLS FIRST, version"
                    )
                )
            ]

    @staticmethod
    def _schema(engine: Engine) -> tuple[set[str], set[str]]:
        with engine.connect() as conn:
            columns = {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_name = 'ixora_skills' "
                        "AND table_schema = current_schema()"
                    )
                )
            }
            indexes = {
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename = 'ixora_skills'"
                    )
                )
            }
        return columns, indexes

    def test_rows_move_to_scopes_and_nothing_is_deleted(self, legacy: Engine) -> None:
        migrate_skills_table(legacy)

        assert self._rows(legacy) == [
            ("ibmi", 1, "builtin", None),
            ("ibmi", 2, "builtin", None),
            ("ibmi", 1, "personal", "bob"),
            ("notes", 1, "instance", None),
            ("ops", 1, "personal", "alice"),
            ("ops", 2, "personal", "alice"),
            ("ops", 1, "personal", "bob"),
        ]
        columns, indexes = self._schema(legacy)
        assert {"scope", "pushed_by"} <= columns
        assert "builtin" not in columns
        assert "uq_ixora_skills_scope_owner_name_version" in indexes
        assert "uq_ixora_skills_name_version_owner" not in indexes
        assert "uq_ixora_skills_name_version" not in indexes

        # Idempotent: a second boot changes nothing.
        migrate_skills_table(legacy)
        assert len(self._rows(legacy)) == 7

        # The store works on the upgraded table: bob keeps his ibmi, alice
        # gets the builtin one, and a new push lands in its own namespace.
        store = SkillsStore(engine=legacy)
        assert store.resolve("ibmi", person="bob") == ("personal", "bob")
        assert store.resolve("ibmi", person="alice") == ("builtin", None)
        builtin = store.get("ibmi", scope="builtin")
        assert builtin is not None and builtin.version == 2
        rec, _ = store.push(_bundle(), scope="personal", owner="carol")
        assert rec.version == 1
        with pytest.raises(Exception, match="ixora_skills_scope_check"):
            with legacy.begin() as conn:
                conn.execute(text("UPDATE ixora_skills SET scope = 'team'"))

    def test_a_current_table_gets_no_ddl(self, bound_engine: Engine) -> None:
        """Boot, and every store built, only read the catalog: a no-op ALTER or
        CREATE INDEX still locks the table."""
        statements: list[str] = []

        def record(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
            statements.append(statement)

        event.listen(bound_engine, "before_cursor_execute", record)
        try:
            migrate_skills_table(bound_engine)
            SkillsStore(engine=bound_engine)
        finally:
            event.remove(bound_engine, "before_cursor_execute", record)

        assert statements
        ddl = re.compile(r"\s*(CREATE|ALTER|DROP)\b", re.IGNORECASE)
        assert [s for s in statements if ddl.match(s)] == []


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
        rec = store.get("ops-runbook", scope="builtin")
        assert rec is not None
        assert (rec.builtin, rec.scope, rec.owner) == (True, "builtin", None)
        assert rec.references == ["a.md"]

        # Unchanged tree → no new version; changed SKILL.md → version 2.
        assert store.seed_builtin(root) == 0
        (good / "SKILL.md").write_text(SKILL_MD + "\nMore.\n")
        assert store.seed_builtin(root) == 1
        assert store.versions("ops-runbook", scope="builtin") == [1, 2]

    def test_seeding_never_clashes_with_user_skills(
        self, bound_engine: Engine, tmp_path: Path
    ) -> None:
        store = SkillsStore(engine=bound_engine)
        store.push(_bundle(), **_alice())
        store.push(_bundle(), scope="instance", pushed_by="admin")
        folder = tmp_path / "ops-runbook"
        folder.mkdir()
        (folder / "SKILL.md").write_text(SKILL_MD + "\nBuiltin.\n")
        assert store.seed_builtin(tmp_path) == 1
        assert [r.scope for r in store.list_skills()] == [
            "personal",
            "instance",
            "builtin",
        ]

    def test_seed_real_builtin_tree(self, bound_engine: Engine) -> None:
        """The repo's own ``.skills/`` must load: it is what boot seeds."""
        from agents.config import SKILLS_DIR

        store = SkillsStore(engine=bound_engine)
        assert store.seed_builtin(SKILLS_DIR) >= 1
        listed = store.list_skills()
        assert {"ibmi", "sysadmin"} <= {r.name for r in listed}
        assert all(r.builtin for r in listed)
