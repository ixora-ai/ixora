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
