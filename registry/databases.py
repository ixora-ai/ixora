"""Database entries for the Agno Registry.

Registers the PostgreSQL storage database and PgVector knowledge base
instances so AgentOS Studio's ``/registry`` endpoint exposes database
metadata for discovery.
"""

from __future__ import annotations

from agno.db.base import BaseDb
from agno.knowledge import Knowledge
from agno.vectordb.base import VectorDb
from agno.vectordb.pgvector import PgVector, SearchType

from agents.base import get_embedder
from db import db_url, get_postgres_db


def create_db_entries() -> list[BaseDb]:
    """Build database instances for registry registration."""
    return [get_postgres_db()]


def create_vector_db_entries() -> list[VectorDb]:
    """Build vector database instances for registry registration."""
    embedder = get_embedder()
    return [
        PgVector(
            db_url=db_url,
            table_name="ibmi_learned_knowledge",
            search_type=SearchType.hybrid,
            embedder=embedder,
        ),
        PgVector(
            db_url=db_url,
            table_name="security_knowledge",
            search_type=SearchType.hybrid,
            embedder=embedder,
        ),
        PgVector(
            db_url=db_url,
            table_name="user_knowledge",
            search_type=SearchType.hybrid,
            embedder=embedder,
        ),
    ]


def create_knowledge_entries() -> list[Knowledge]:
    """Build knowledge instances for registry registration.

    Returns the live ``Knowledge`` objects so agno's ``Agent.from_dict`` can
    resolve a config's ``knowledge: {"name": ...}`` by display name.
    """
    from knowledge.security.knowledge_base import security_knowledge
    from knowledge.user.knowledge_base import user_knowledge
    from learning import ibmi_knowledge

    return [ibmi_knowledge, security_knowledge, user_knowledge]
