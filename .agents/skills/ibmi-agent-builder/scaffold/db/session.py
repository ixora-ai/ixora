"""PostgreSQL + PgVector wiring for the IBM i agent workbench.

``get_postgres_db()`` is the persistence layer every agent shares — sessions,
agentic memory, traces. ``create_knowledge()`` adds a PgVector-backed RAG
surface you can hand to an agent via ``knowledge=`` (the extend-agent skill
uses this).

Connection params come from the standard ``DB_*`` env vars; the defaults
match the bundled ``compose.yaml`` so ``docker compose up`` just works.
"""

from __future__ import annotations

from os import getenv

from agno.db.postgres import PostgresDb
from agno.knowledge.embedder.openai import OpenAIEmbedder
from agno.knowledge.knowledge import Knowledge
from agno.vectordb.pgvector import PgVector, SearchType

DB_ID = "workbench"


def _db_url() -> str:
    """Build the SQLAlchemy URL from ``DB_*`` env vars (compose-friendly)."""
    driver = getenv("DB_DRIVER", "postgresql+psycopg")
    user = getenv("DB_USER", "ai")
    password = getenv("DB_PASS", "ai")
    host = getenv("DB_HOST", "localhost")
    port = getenv("DB_PORT", "5432")
    database = getenv("DB_DATABASE", "ai")
    return f"{driver}://{user}:{password}@{host}:{port}/{database}"


def get_postgres_db(contents_table: str | None = None) -> PostgresDb:
    """Return a ``PostgresDb`` for agent persistence.

    Pass ``contents_table`` only when this database backs the *contents*
    side of a :class:`Knowledge` base; for plain agent state, leave it unset.
    """
    if contents_table is not None:
        return PostgresDb(id=DB_ID, db_url=_db_url(), knowledge_table=contents_table)
    return PostgresDb(id=DB_ID, db_url=_db_url())


def create_knowledge(name: str, table_name: str) -> Knowledge:
    """A PgVector knowledge base with hybrid (BM25 + semantic) search.

    Vectors land in ``table_name``; document contents in
    ``{table_name}_contents``. Requires ``OPENAI_API_KEY`` for embeddings.
    """
    return Knowledge(
        name=name,
        vector_db=PgVector(
            db_url=_db_url(),
            table_name=table_name,
            search_type=SearchType.hybrid,
            embedder=OpenAIEmbedder(id="text-embedding-3-small"),
        ),
        contents_db=get_postgres_db(contents_table=f"{table_name}_contents"),
    )
