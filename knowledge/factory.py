"""Knowledge factory — single pattern for creating Knowledge instances.

All knowledge bases (learned_knowledge, security_knowledge, etc.) should
use this factory to ensure consistent PgVector + contents_db configuration.
"""

from __future__ import annotations

from typing import Any

from agno.knowledge import Knowledge
from agno.knowledge.embedder.base import Embedder
from agno.vectordb.pgvector import PgVector, SearchType

from agents.base import get_embedder
from db import db_url, get_postgres_db


def create_knowledge(
    name: str,
    table_name: str,
    *,
    max_results: int | None = None,
    embedder: Embedder | str | None = None,
    knowledge_class: type[Knowledge] = Knowledge,
) -> Knowledge:
    """Create a Knowledge instance with PgVector hybrid search.

    Args:
        name: Display name for the knowledge base.
        table_name: PostgreSQL table name for vector storage.
        max_results: Optional limit on search results returned.
        embedder: The embedder that builds and searches the table, or its
            ``provider:model`` string (``agents.base.get_embedder``). Default:
            ``IXORA_EMBEDDING_MODEL``.
        knowledge_class: ``Knowledge`` or a subclass of it.

    Returns:
        Configured Knowledge instance.
    """
    kwargs: dict[str, Any] = {
        "name": name,
        "vector_db": PgVector(
            db_url=db_url,
            table_name=table_name,
            search_type=SearchType.hybrid,
            embedder=(
                embedder if isinstance(embedder, Embedder) else get_embedder(embedder)
            ),
        ),
        "contents_db": get_postgres_db(contents_table=f"{table_name}_contents"),
    }
    if max_results is not None:
        kwargs["max_results"] = max_results
    return knowledge_class(**kwargs)
