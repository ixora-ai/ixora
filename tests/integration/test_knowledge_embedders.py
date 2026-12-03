"""Knowledge bases with their own embedders, and the boot guard that records
which embedder built each vector table (``knowledge.embedding_guard``).

Real Postgres with pgvector; the embedders are fakes that hash words into a
fixed number of dimensions and count their calls, so nothing reaches a
network.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from agno.knowledge import Knowledge
from agno.knowledge.embedder.base import Embedder
from agno.vectordb.pgvector import PgVector
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from agents.base import EMBEDDER_MODEL

TABLES = ("embedder_probe_a", "embedder_probe_b")


@dataclass
class _HashEmbedder(Embedder):
    """Each word adds 1 to a dimension picked by its hash."""

    calls: int = 0

    def get_embedding(self, text: str) -> list[float]:
        self.calls += 1
        vector = [0.0] * (self.dimensions or 1)
        for word in text.lower().split():
            digest = hashlib.sha256(word.strip(".,").encode()).digest()
            vector[digest[0] % len(vector)] += 1.0
        return vector

    def get_embedding_and_usage(self, text: str) -> tuple[list[float], Any]:
        return self.get_embedding(text), None

    async def async_get_embedding(self, text: str) -> list[float]:
        return self.get_embedding(text)

    async def async_get_embedding_and_usage(self, text: str) -> tuple[list[float], Any]:
        return self.get_embedding(text), None


def _embedder(model: str, dimensions: int) -> _HashEmbedder:
    embedder = _HashEmbedder(dimensions=dimensions, enable_batch=False)
    setattr(embedder, EMBEDDER_MODEL, model)
    return embedder


def _drop(engine: Engine) -> None:
    with engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f'DROP TABLE IF EXISTS ai."{table}"'))
            conn.execute(text(f'DROP TABLE IF EXISTS ai."{table}_contents"'))


@pytest.fixture
def clean(
    test_engine: Engine, db_conn: Connection, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Engine]:
    import knowledge.factory

    # ``knowledge.factory`` bound ``db_url`` at import (the live stack's).
    monkeypatch.setattr(
        knowledge.factory, "db_url", test_engine.url.render_as_string(False)
    )
    _drop(test_engine)
    yield test_engine
    _drop(test_engine)


def _vector(engine: Engine, table: str, model: str, dimensions: int) -> PgVector:
    return PgVector(
        db_engine=engine, table_name=table, embedder=_embedder(model, dimensions)
    )


def _knowledge(vector_db: PgVector) -> Knowledge:
    return Knowledge(name=vector_db.table_name, vector_db=vector_db)


def _record(engine: Engine, table: str) -> tuple[str, int] | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT embedder, dimensions FROM ixora.knowledge_embedders "
                "WHERE table_name = :t"
            ),
            {"t": table},
        ).first()
    return None if row is None else (row.embedder, row.dimensions)


def _column_dimensions(engine: Engine, table: str) -> int | None:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT atttypmod FROM pg_attribute WHERE attrelid = "
                "to_regclass(:t) AND attname = 'embedding'"
            ),
            {"t": f'ai."{table}"'},
        ).scalar()


def test_two_knowledge_bases_with_different_embedders_coexist(clean: Engine) -> None:
    from knowledge.factory import create_knowledge

    first = create_knowledge(
        "Probe A", TABLES[0], embedder=_embedder("ollama:probe-a", 8)
    )
    second = create_knowledge(
        "Probe B", TABLES[1], embedder=_embedder("cohere:probe-b", 16)
    )
    first.insert(name="alpha", text_content="Alpha notes about journal receivers.")
    second.insert(name="beta", text_content="Beta notes about subsystem queues.")
    a_calls = first.vector_db.embedder.calls  # type: ignore[union-attr]
    b_calls = second.vector_db.embedder.calls  # type: ignore[union-attr]

    found_a = first.search("journal receivers")
    found_b = second.search("subsystem queues")

    assert (
        _column_dimensions(clean, TABLES[0]),
        _column_dimensions(clean, TABLES[1]),
    ) == (8, 16)
    assert [d.content for d in found_a] == ["Alpha notes about journal receivers."]
    assert [d.content for d in found_b] == ["Beta notes about subsystem queues."]
    # Each search embedded its query with its own knowledge base's embedder.
    assert first.vector_db.embedder.calls == a_calls + 1  # type: ignore[union-attr]
    assert second.vector_db.embedder.calls == b_calls + 1  # type: ignore[union-attr]


def test_a_model_string_builds_the_embedder(
    clean: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agents.base
    from knowledge.factory import create_knowledge

    monkeypatch.setattr(agents.base, "_probed", {"gpu-box:bge-m3": 1024})

    knowledge = create_knowledge("Probe A", TABLES[0], embedder="gpu-box:bge-m3")

    assert knowledge.vector_db.dimensions == 1024  # type: ignore[union-attr]
    assert getattr(knowledge.vector_db.embedder, EMBEDDER_MODEL) == "gpu-box:bge-m3"  # type: ignore[union-attr]


def test_a_new_table_records_its_embedder(clean: Engine) -> None:
    from knowledge.embedding_guard import check_knowledge_embedders

    check_knowledge_embedders([_knowledge(_vector(clean, TABLES[0], "ollama:a", 8))])

    assert _record(clean, TABLES[0]) == ("ollama:a", 8)


def test_a_changed_embedder_warns_and_keeps_the_record(
    clean: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    from knowledge.embedding_guard import check_knowledge_embedders

    built = _knowledge(_vector(clean, TABLES[0], "ollama:a", 8))
    check_knowledge_embedders([built])
    built.insert(name="alpha", text_content="Alpha notes.")

    with caplog.at_level(logging.WARNING):
        check_knowledge_embedders(
            [_knowledge(_vector(clean, TABLES[0], "ollama:b", 8))]
        )

    assert _record(clean, TABLES[0]) == ("ollama:a", 8)
    assert (
        "Knowledge base 'embedder_probe_a' was built with ollama:a (8 dimensions), "
        "and the embedder is now ollama:b (8 dimensions): re-ingest it."
    ) in caplog.text


def test_an_unchanged_embedder_is_quiet(
    clean: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    from knowledge.embedding_guard import check_knowledge_embedders

    built = _knowledge(_vector(clean, TABLES[0], "ollama:a", 8))
    check_knowledge_embedders([built])
    built.insert(name="alpha", text_content="Alpha notes.")

    with caplog.at_level(logging.WARNING):
        check_knowledge_embedders(
            [_knowledge(_vector(clean, TABLES[0], "ollama:a", 8))]
        )

    assert "re-ingest" not in caplog.text


def test_an_empty_table_of_other_dimensions_is_created_again(clean: Engine) -> None:
    from knowledge.embedding_guard import check_knowledge_embedders

    old = _vector(clean, TABLES[0], "ollama:a", 8)
    old.create()
    check_knowledge_embedders([_knowledge(old)])

    new = _knowledge(_vector(clean, TABLES[0], "ollama:b", 16))
    check_knowledge_embedders([new])

    assert _column_dimensions(clean, TABLES[0]) == 16
    assert _record(clean, TABLES[0]) == ("ollama:b", 16)
    new.insert(name="beta", text_content="Beta notes.")
    assert [d.content for d in new.search("beta notes")] == ["Beta notes."]


def test_a_table_from_before_the_record_is_checked_by_its_dimensions(
    clean: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    from knowledge.embedding_guard import check_knowledge_embedders

    _knowledge(_vector(clean, TABLES[0], "openai:x", 8)).insert(
        name="alpha", text_content="Alpha notes."
    )
    _knowledge(_vector(clean, TABLES[1], "openai:x", 8)).insert(
        name="beta", text_content="Beta notes."
    )

    with caplog.at_level(logging.WARNING):
        check_knowledge_embedders(
            [
                _knowledge(_vector(clean, TABLES[0], "openai:x", 8)),
                _knowledge(_vector(clean, TABLES[1], "ollama:y", 16)),
            ]
        )

    assert _record(clean, TABLES[0]) == ("openai:x", 8)
    assert _record(clean, TABLES[1]) is None
    assert (
        "Knowledge base 'embedder_probe_b' was built with an embedder of 8 "
        "dimensions, and the embedder is now ollama:y (16 dimensions)"
    ) in caplog.text


def test_an_embedder_of_unknown_dimensions_is_not_checked(
    clean: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    from agents.base import DIMENSIONS_UNKNOWN
    from knowledge.embedding_guard import check_knowledge_embedders

    built = _knowledge(_vector(clean, TABLES[0], "ollama:a", 8))
    check_knowledge_embedders([built])
    built.insert(name="alpha", text_content="Alpha notes.")
    old = _vector(clean, TABLES[1], "ollama:a", 8)
    old.create()
    check_knowledge_embedders([_knowledge(old)])

    unknown = [_knowledge(_vector(clean, table, "ollama:a", 4096)) for table in TABLES]
    for knowledge in unknown:
        setattr(knowledge.vector_db.embedder, DIMENSIONS_UNKNOWN, True)  # type: ignore[union-attr]
    with caplog.at_level(logging.WARNING):
        check_knowledge_embedders(unknown)

    assert "re-ingest" not in caplog.text
    assert "dimensions are unknown" in caplog.text
    # The empty table keeps its dimensions; both records stay.
    assert _column_dimensions(clean, TABLES[1]) == 8
    assert _record(clean, TABLES[0]) == ("ollama:a", 8)
    assert _record(clean, TABLES[1]) == ("ollama:a", 8)
