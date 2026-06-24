"""DB/vector helpers, queries, and delete operations for the learning CLI.

Fresh objects are constructed per call so the ``--db-url`` override on the
CLI works. We intentionally avoid the module-level ``ibmi_knowledge``
singleton here because its PgVector bakes in ``db_url`` at construction
time.

This module is private to ``learning/`` — external callers should go
through ``learning.cli`` or ``learning.factory`` instead.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, TypedDict, cast

from agno.db.postgres import PostgresDb
from agno.knowledge import Knowledge
from agno.knowledge.document import Document
from agno.vectordb.pgvector import PgVector


class KnowledgeRow(TypedDict):
    """A row from ``list_knowledge`` (the ``ibmi_learned_knowledge`` table)."""

    id: str
    name: str | None
    meta_data: dict[str, Any] | None
    content: str | None
    created_at: datetime | None
    updated_at: datetime | None


class StructuredRow(TypedDict, total=False):
    """A structured-learning row from ``list_structured``."""

    learning_id: str
    learning_type: str
    namespace: str
    content: dict[str, Any]
    created_at: datetime
    updated_at: datetime


def _db() -> PostgresDb:
    from db.url import db_url

    return PostgresDb(id="agentos-db", db_url=db_url)


def _vector_db() -> PgVector:
    from agno.vectordb.pgvector import SearchType

    from agents.base import get_embedder
    from db.url import db_url

    return PgVector(
        db_url=db_url,
        table_name="ibmi_learned_knowledge",
        search_type=SearchType.hybrid,
        embedder=get_embedder(),
    )


def _knowledge() -> Knowledge:
    return Knowledge(
        name="IBM i Learned Knowledge",
        vector_db=_vector_db(),
        max_results=10,
        contents_db=_db(),
    )


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def list_knowledge(limit: int = 20) -> list[KnowledgeRow]:
    """List knowledge entries via raw SQL (no embedding needed)."""
    from sqlalchemy import select

    vdb = _vector_db()
    with vdb.Session() as sess:
        stmt = (
            select(
                vdb.table.c.id,
                vdb.table.c.name,
                vdb.table.c.meta_data,
                vdb.table.c.content,
                vdb.table.c.created_at,
                vdb.table.c.updated_at,
            )
            .order_by(vdb.table.c.created_at.desc())
            .limit(limit)
        )
        return [
            cast(KnowledgeRow, dict(r._mapping)) for r in sess.execute(stmt).fetchall()
        ]


def search_knowledge(query: str, limit: int = 10) -> list[Document]:
    """Semantic/hybrid search via Knowledge.search()."""
    return _knowledge().search(query=query, max_results=limit)


def list_structured(
    learning_type: str | None = None,
    limit: int = 20,
) -> list[StructuredRow]:
    """List structured learnings via PostgresDb."""
    rows = _db().get_learnings(learning_type=learning_type, limit=limit)
    return cast("list[StructuredRow]", rows)


def knowledge_stats() -> dict[str, int]:
    """Count knowledge rows per namespace (surfaces stale pre-rebuild rows)."""
    from sqlalchemy import func as F
    from sqlalchemy import select

    vdb = _vector_db()
    with vdb.Session() as sess:
        ns_col = vdb.table.c.meta_data["namespace"].astext.label("ns")
        stmt = (
            select(ns_col, F.count().label("n"))
            .group_by(ns_col)
            .order_by(F.count().desc())
        )
        return {r.ns or "(none)": r.n for r in sess.execute(stmt).fetchall()}


def structured_stats() -> dict[str, int]:
    """Count structured learnings per type."""
    rows = _db().get_learnings()
    counts: dict[str, int] = {}
    for r in rows:
        t = r.get("learning_type", "(unknown)")
        counts[t] = counts.get(t, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Delete operations
# ---------------------------------------------------------------------------


def delete_knowledge_by_id(row_id: str) -> bool:
    return _vector_db().delete_by_id(row_id)


def delete_all_knowledge() -> bool:
    return _vector_db().delete()


def delete_structured_by_id(learning_id: str) -> bool:
    return _db().delete_learning(learning_id)
