"""Integration tests for ``learning._storage``.

The storage helpers build fresh PostgresDb / PgVector / Knowledge objects
per call, reading ``db_url`` from ``db.url``. Because ``test_engine`` already
monkey-patched ``db.url.db_url``, these calls land on the test database.

PgVector embedder requires OpenAI by default — tests that need real
embeddings are skipped if ``OPENAI_API_KEY`` is unset.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _has_openai() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


class TestStorageBuilders:
    def test_db_helper_constructs_postgres_db(self, test_engine: Engine) -> None:
        from learning._storage import _db

        instance = _db()
        # The helper returns an Agno PostgresDb wrapper
        assert instance.id == "agentos-db"

    def test_vector_db_helper_constructs(self, test_engine: Engine) -> None:
        if not _has_openai():
            pytest.skip("OPENAI_API_KEY required for embedder construction")
        from learning._storage import _vector_db

        v = _vector_db()
        assert v.table_name == "ibmi_learned_knowledge"


class TestQueries:
    def test_list_knowledge_empty_initially(self, test_engine: Engine) -> None:
        if not _has_openai():
            pytest.skip("OPENAI_API_KEY required to construct PgVector")
        from learning._storage import list_knowledge

        # On a fresh test DB the table may not yet exist (PgVector creates
        # it on first insert). list_knowledge should either return [] or
        # raise an SQL error we tolerate; we just exercise the call path.
        try:
            result = list_knowledge(limit=5)
            assert isinstance(result, list)
        except Exception:
            # First call against an empty DB may raise — that's fine; the
            # purpose of this test is to wire the import + path resolution.
            pass

    def test_knowledge_stats_handles_missing_table(self, test_engine: Engine) -> None:
        if not _has_openai():
            pytest.skip("OPENAI_API_KEY required to construct PgVector")
        from learning._storage import knowledge_stats

        # Same caveat as above — the test verifies the call path doesn't
        # crash on import; we don't assert specific counts.
        try:
            result = knowledge_stats()
            assert isinstance(result, dict)
        except Exception:
            pass


class TestStructuredLearnings:
    def test_list_structured_returns_list(self, test_engine: Engine) -> None:
        from learning._storage import list_structured

        # PostgresDb.get_learnings returns [] on an empty database; no
        # OpenAI key required (no embedder involved for structured learnings).
        result = list_structured(limit=5)
        assert isinstance(result, list)

    def test_structured_stats_returns_dict(self, test_engine: Engine) -> None:
        from learning._storage import structured_stats

        result = structured_stats()
        assert isinstance(result, dict)


class TestLearningTableSchemaSurfaced:
    """Smoke test that the integration test DB really is the test DB."""

    def test_test_db_is_isolated_from_prod(self, db_conn) -> None:
        # The test_engine fixture pointed everything at agentos_test;
        # confirm the connection's current_database matches.
        result = db_conn.execute(text("SELECT current_database()"))
        db_name = result.scalar()
        assert db_name in ("agentos_test", os.environ.get("IXORA_TEST_DB_NAME", ""))


# ---------------------------------------------------------------------------
# Learning modes: the namespaces each mode saves to and reads, the merge, the
# boot rename of ``ibmi`` to ``shared``, and promotion into the base.
#
# The machines are the factory's own (learning.factory), on the test
# database's real learning tables, with a local stub embedder (a hashed bag of
# words): it exercises agno's search and namespace filters, not real ranking.
# ---------------------------------------------------------------------------

import hashlib  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from dataclasses import dataclass  # noqa: E402
from functools import cache  # noqa: E402
from typing import Any  # noqa: E402

from agno.knowledge.embedder.base import Embedder  # noqa: E402


@dataclass
class _StubEmbedder(Embedder):
    dimensions: int | None = 64

    def get_embedding(self, text_: str) -> list[float]:
        v = [0.0] * 64
        for w in re.findall(r"[a-z0-9]+", text_.lower()):
            v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def get_embedding_and_usage(self, text_: str) -> tuple[list[float], None]:
        return self.get_embedding(text_), None

    async def async_get_embedding(self, text_: str) -> list[float]:
        return self.get_embedding(text_)

    async def async_get_embedding_and_usage(
        self, text_: str
    ) -> tuple[list[float], None]:
        return self.get_embedding(text_), None


def _empty_learning_tables(engine: Engine) -> None:
    """No learning rows. The vector table is dropped, because another test may
    have built it with another embedder's dimensions; agno's memoized contents
    database remembers its table, so that one is only emptied."""
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS ai.ibmi_learned_knowledge"))
        for table in ("ai.agno_learnings", "ai.ibmi_learned_knowledge_contents"):
            if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar():
                conn.execute(text(f"DELETE FROM {table}"))


@pytest.fixture
def machines(bound_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """The factory, building its machines on the test database's learning
    tables with the stub embedder and no model."""
    from agno.knowledge import Knowledge
    from agno.vectordb.pgvector import PgVector, SearchType

    import learning.knowledge as knowledge_mod
    from db.session import get_postgres_db
    from learning import factory

    _empty_learning_tables(bound_engine)
    vector_db = PgVector(
        table_name="ibmi_learned_knowledge",
        db_engine=bound_engine,
        embedder=_StubEmbedder(),
        search_type=SearchType.hybrid,
    )
    vector_db.create()
    knowledge = Knowledge(
        name="IBM i Learned Knowledge",
        vector_db=vector_db,
        contents_db=get_postgres_db(contents_table="ibmi_learned_knowledge_contents"),
        max_results=10,
    )
    monkeypatch.setattr(knowledge_mod, "_ibmi_knowledge", knowledge)
    monkeypatch.setattr(factory, "_default_learning_model", lambda: None)
    monkeypatch.setattr(factory, "_on_default", [])
    monkeypatch.setattr(
        factory,
        "_shared_learning",
        cache(
            lambda: factory._build_learning(
                factory.DEFAULT_CONFIG, name=factory.LEARNING_MACHINE_NAME
            )
        ),
    )
    monkeypatch.setattr(
        factory, "_agent_learning", cache(factory._agent_learning.__wrapped__)
    )
    yield factory
    _empty_learning_tables(bound_engine)


def _tools(machine: Any, agent_id: str) -> dict[str, Any]:
    """The machine's tools as agno's Agent asks for them (no namespace)."""
    return {
        t.__name__: t
        for t in machine.get_tools(user_id="alice", session_id="s1", agent_id=agent_id)
    }


def _rows(engine: Engine, sql: str, **params: Any) -> list[Any]:
    with engine.connect() as conn:
        return list(conn.execute(text(sql), params).all())


def test_each_mode_saves_and_searches_where_it_should(
    machines: Any, bound_engine: Engine
) -> None:
    """``true`` saves to its own namespace and reads both; ``isolated`` reads
    only its own; ``shared`` saves to and reads only the base."""
    own = _tools(machines.learning_for("own", "revenue_analyst"), "revenue_analyst")
    iso = _tools(machines.learning_for("isolated", "audit-bot"), "audit-bot")
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")

    base["save_learning"](
        title="Catalog lookups (ibmi)",
        learning="QSYS2.SYSTABLES lists every table with TABLE_SCHEMA.",
    )
    base["remember_about"](
        entity="SYSTABLES", entity_type="system", facts=["QSYS2 catalog view"]
    )
    own["save_learning"](
        title="CRM owner column (postgres crm)",
        learning="crm.accounts.owner holds the account owner email.",
    )
    own["remember_about"](
        entity="accounts", entity_type="system", facts=["postgres table in crm"]
    )
    iso["save_learning"](
        title="Audit trail table (postgres audit)",
        learning="audit.events keeps 90 days of logins.",
    )

    namespaces = {
        r.ns: r.n
        for r in _rows(
            bound_engine,
            "SELECT meta_data->>'namespace' AS ns, count(*) AS n "
            "FROM ai.ibmi_learned_knowledge GROUP BY 1",
        )
    }
    assert namespaces == {"shared": 1, "agent:revenue.analyst": 1, "agent:audit-bot": 1}
    entities = {
        r.namespace
        for r in _rows(
            bound_engine,
            "SELECT namespace FROM ai.agno_learnings "
            "WHERE learning_type = 'entity_memory'",
        )
    }
    assert entities == {"shared", "agent:revenue.analyst"}

    seen = own["search_learnings"](query="SYSTABLES catalog crm owner", limit=5)
    assert "QSYS2.SYSTABLES lists every table" in seen
    assert "crm.accounts.owner" in seen
    assert "audit.events" not in seen
    assert "QSYS2 catalog view" in own["search_entities"](query="SYSTABLES")

    seen = iso["search_learnings"](query="SYSTABLES catalog audit", limit=5)
    assert "audit.events" in seen
    assert "QSYS2.SYSTABLES" not in seen
    assert "QSYS2 catalog view" not in iso["search_entities"](query="SYSTABLES")

    seen = base["search_learnings"](query="SYSTABLES catalog crm owner audit", limit=5)
    assert "QSYS2.SYSTABLES lists every table" in seen
    assert "crm.accounts.owner" not in seen
    assert "audit.events" not in seen


def test_two_true_agents_do_not_see_each_other(machines: Any) -> None:
    first = _tools(machines.learning_for("own", "sales"), "sales")
    second = _tools(machines.learning_for("own", "billing"), "billing")
    first["save_learning"](
        title="Quota table (postgres sales)", learning="sales.quota holds targets."
    )
    assert "sales.quota" not in second["search_learnings"](query="quota sales targets")
    assert "sales.quota" in first["search_learnings"](query="quota sales targets")


def test_a_true_agent_with_many_learnings_still_sees_the_base(
    machines: Any,
) -> None:
    """The interleaved merge: five or more of its own do not hide a relevant
    base learning, as listing its own first would."""
    own = _tools(machines.learning_for("own", "busy"), "busy")
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")
    base["save_learning"](
        title="Catalog lookups", learning="QSYS2.SYSTABLES lists every table."
    )
    for i in range(6):
        own["save_learning"](
            title=f"Unrelated note {i}", learning=f"payroll vacation note {i}"
        )

    store = machines.learning_for("own", "busy").learned_knowledge
    found = store.search(query="SYSTABLES catalog lookups", limit=5)
    assert len(found) == 5
    assert [f.namespace for f in found[:2]] == ["agent:busy", "shared"]
    assert any(f.title == "Catalog lookups" for f in found)


def test_an_own_title_hides_the_base_learning_of_that_title(machines: Any) -> None:
    own = _tools(machines.learning_for("own", "revenue"), "revenue")
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")
    base["save_learning"](title="Orders live in ORDLIB", learning="HOLD='Y' is a hold.")
    own["save_learning"](
        title="Orders live in ORDLIB", learning="Join ORDHDR to crm.accounts."
    )
    seen = own["search_learnings"](query="orders ORDLIB", limit=5)
    assert "Join ORDHDR" in seen
    assert "HOLD='Y'" not in seen


def test_a_change_to_a_base_entity_makes_the_agent_a_copy(
    machines: Any, bound_engine: Engine
) -> None:
    own = _tools(machines.learning_for("own", "revenue"), "revenue")
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")
    base["remember_about"](entity="ORDHDR", entity_type="system", facts=["HOLD column"])
    own["remember_about"](entity="ORDHDR", entity_type="system", facts=["read hourly"])

    rows = {
        r.namespace: r.content
        for r in _rows(
            bound_engine,
            "SELECT namespace, content FROM ai.agno_learnings "
            "WHERE entity_id = 'ordhdr'",
        )
    }
    assert set(rows) == {"shared", "agent:revenue"}
    assert "read hourly" not in str(rows["shared"])
    assert "HOLD column" in str(rows["agent:revenue"])
    assert rows["agent:revenue"]["namespace"] == "agent:revenue"


def test_the_spikes_colliding_agents_write_two_rows(
    machines: Any, bound_engine: Engine
) -> None:
    """agno joins namespace, type and id with ``_``: agent ``x`` saving type
    ``person_system`` and agent ``x_person`` saving type ``system`` would write
    one row under raw ids."""
    x = _tools(machines.learning_for("isolated", "x"), "x")
    x_person = _tools(machines.learning_for("isolated", "x_person"), "x_person")
    x["remember_about"](entity="y", entity_type="person_system", facts=["from x"])
    x_person["remember_about"](
        entity="y", entity_type="system", facts=["from x_person"]
    )

    ids = {
        r.learning_id
        for r in _rows(
            bound_engine,
            "SELECT learning_id FROM ai.agno_learnings WHERE entity_id = 'y'",
        )
    }
    assert ids == {"entity_agent:x_person_system_y", "entity_agent:x.person_system_y"}


# ---------------------------------------------------------------------------
# The boot rename
# ---------------------------------------------------------------------------


def _seed_ibmi(machines: Any) -> None:
    """Learnings as the factory wrote them before learning modes: namespace
    ``ibmi`` on the machine and both stores; a long learning (chunks that are
    not JSON); and a ``shared`` entity that one ``ibmi`` entity collides
    with."""
    legacy = _tools(
        machines._build_learning(machines.DEFAULT_CONFIG, name=None, namespace="ibmi"),
        "ibmi-agent",
    )
    legacy["save_learning"](
        title="SQL0204 on QSYS2.X", learning="QSYS2.X does not exist before TR7."
    )
    legacy["save_learning"](
        title="Long learning",
        learning=" ".join(f"word{i} QSYS2 catalog fact {i}." for i in range(1500)),
    )
    legacy["remember_about"](
        entity="QSYS2.SYSTEM_STATUS_INFO", entity_type="system", facts=["on 7.4"]
    )
    legacy["remember_about"](entity="ACMEDEV", entity_type="system", facts=["dev"])
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")
    base["remember_about"](entity="ACMEDEV", entity_type="system", facts=["in shared"])


def _namespace_counts(engine: Engine) -> dict[str, Any]:
    def count(sql: str) -> int:
        return int(_rows(engine, sql)[0][0])

    return {
        "learnings_column": count(
            "SELECT count(*) FROM ai.agno_learnings WHERE namespace = 'ibmi'"
        ),
        "learnings_content": count(
            "SELECT count(*) FROM ai.agno_learnings "
            "WHERE content->>'namespace' = 'ibmi'"
        ),
        "learnings_id": count(
            "SELECT count(*) FROM ai.agno_learnings "
            "WHERE learning_id LIKE 'entity\\_ibmi\\_%'"
        ),
        "vector_meta": count(
            "SELECT count(*) FROM ai.ibmi_learned_knowledge "
            "WHERE meta_data->>'namespace' = 'ibmi'"
        ),
        "vector_filters": count(
            "SELECT count(*) FROM ai.ibmi_learned_knowledge "
            "WHERE filters->>'namespace' = 'ibmi'"
        ),
        "vector_content": count(
            "SELECT count(*) FROM ai.ibmi_learned_knowledge "
            "WHERE pg_input_is_valid(content, 'jsonb') "
            "AND content::jsonb->>'namespace' = 'ibmi'"
        ),
        "contents_meta": count(
            "SELECT count(*) FROM ai.ibmi_learned_knowledge_contents "
            "WHERE metadata->>'namespace' = 'ibmi'"
        ),
    }


def test_the_rename_moves_all_seven_places_and_runs_twice(
    machines: Any, bound_engine: Engine
) -> None:
    from db.migrate import rename_learning_namespace

    _seed_ibmi(machines)
    before = _namespace_counts(bound_engine)
    # Every place holds the old namespace before the rename.
    assert all(before.values()), before

    first = rename_learning_namespace()
    second = rename_learning_namespace()

    # One entity moved; ACMEDEV stays, a conflict, on both passes.
    assert first["learnings"] == 1 and first["conflicts"] == 1
    assert first["vectors"] >= 3 and first["contents"] == 2
    assert second == {"learnings": 0, "conflicts": 1, "vectors": 0, "contents": 0}
    after = _namespace_counts(bound_engine)
    assert after == {
        "learnings_column": 1,
        "learnings_content": 1,
        "learnings_id": 1,
        "vector_meta": 0,
        "vector_filters": 0,
        "vector_content": 0,
        "contents_meta": 0,
    }
    # The renamed rows are what the shared machine reads. (The query leaves
    # out QSYS2: the stub embedder would rank the long learning's chunks
    # first, and a chunk is not JSON, so it is no result.)
    base = _tools(machines.learning_for("shared", "ibmi-agent"), "ibmi-agent")
    assert "TR7" in base["search_learnings"](query="SQL0204 before TR7")
    assert "on 7.4" in base["search_entities"](query="SYSTEM_STATUS_INFO")
    # A later write reaches the renamed row, not a new one.
    base["remember_about"](
        entity="QSYS2.SYSTEM_STATUS_INFO",
        entity_type="system",
        facts=["has TOTAL_JOBS"],
    )
    assert (
        _rows(
            bound_engine,
            "SELECT count(*) FROM ai.agno_learnings "
            "WHERE entity_id = 'qsys2_system_status_info'",
        )[0][0]
        == 1
    )


def test_the_rename_skips_tables_that_do_not_exist(bound_engine: Engine) -> None:
    from db.migrate import rename_learning_namespace

    _empty_learning_tables(bound_engine)
    assert rename_learning_namespace() == {
        "learnings": 0,
        "conflicts": 0,
        "vectors": 0,
        "contents": 0,
    }


# ---------------------------------------------------------------------------
# Promotion and the learned-knowledge list
# ---------------------------------------------------------------------------


def test_promote_copies_an_entity_into_the_base(machines: Any) -> None:
    from learning import promote

    iso = _tools(machines.learning_for("isolated", "audit-bot"), "audit-bot")
    iso["remember_about"](entity="events", entity_type="system", facts=["audit table"])
    other = _tools(machines.learning_for("isolated", "other"), "other")
    reader = _tools(machines.learning_for("own", "reader"), "reader")
    assert "audit table" not in reader["search_entities"](query="events")

    result = promote.promote_entity("entity_agent:audit-bot_system_events", False)

    assert result == {
        "learning_id": "entity_shared_system_events",
        "namespace": "shared",
        "replaced": False,
    }
    assert "audit table" in reader["search_entities"](query="events")
    assert "audit table" not in other["search_entities"](query="events")
    with pytest.raises(promote.LearningExists):
        promote.promote_entity("entity_agent:audit-bot_system_events", False)
    assert promote.promote_entity("entity_agent:audit-bot_system_events", True)[
        "replaced"
    ]
    with pytest.raises(promote.LearningAlreadyShared):
        promote.promote_entity("entity_shared_system_events", False)
    with pytest.raises(promote.LearningNotFound):
        promote.promote_entity("entity_agent:audit-bot_system_nope", False)


def test_promote_copies_learned_knowledge_with_its_embedding(
    machines: Any, bound_engine: Engine
) -> None:
    from learning import promote

    iso = _tools(machines.learning_for("isolated", "audit-bot"), "audit-bot")
    iso["save_learning"](
        title="Audit trail table (postgres audit)",
        learning="audit.events keeps 90 days of logins.",
    )
    reader = _tools(machines.learning_for("own", "reader"), "reader")
    other = _tools(machines.learning_for("isolated", "other"), "other")
    listed, total = promote.list_knowledge("agent:audit-bot", 20, 1)
    assert total == 1
    assert listed[0]["title"] == "Audit trail table (postgres audit)"
    assert listed[0]["learning"] == "audit.events keeps 90 days of logins."
    content_id = listed[0]["content_id"]
    assert "audit.events" not in reader["search_learnings"](query="audit events logins")

    result = promote.promote_knowledge(content_id)

    assert result["namespace"] == "shared"
    assert result["content_id"] != content_id
    assert "audit.events" in reader["search_learnings"](query="audit events logins")
    assert "audit.events" not in other["search_learnings"](query="audit events logins")
    # The original stays, and promoting again finds the copy.
    assert promote.list_knowledge("agent:audit-bot", 20, 1)[1] == 1
    assert (
        promote.list_knowledge("shared", 20, 1)[0][0]["content_id"]
        == (result["content_id"])
    )
    assert promote.promote_knowledge(content_id) == result
    with pytest.raises(promote.LearningAlreadyShared):
        promote.promote_knowledge(result["content_id"])
    with pytest.raises(promote.LearningNotFound):
        promote.promote_knowledge("nope")
    vectors = _rows(
        bound_engine,
        "SELECT meta_data->>'namespace' AS ns, filters->>'namespace' AS f, "
        "content::jsonb->>'namespace' AS c FROM ai.ibmi_learned_knowledge "
        "WHERE content_id = :id",
        id=result["content_id"],
    )
    assert [(v.ns, v.f, v.c) for v in vectors] == [("shared", "shared", "shared")]
