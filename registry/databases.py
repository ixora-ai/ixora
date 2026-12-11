"""Database entries for the Agno Registry.

Registers the PostgreSQL storage database and PgVector knowledge base
instances so AgentOS Studio's ``/registry`` endpoint exposes database
metadata for discovery.
"""

from __future__ import annotations

from agno.db.base import BaseDb
from agno.knowledge import Knowledge
from agno.vectordb.base import VectorDb

from db import get_postgres_db


def create_db_entries() -> list[BaseDb]:
    """Build database instances for registry registration."""
    return [get_postgres_db()]


def create_vector_db_entries() -> list[VectorDb]:
    """Return the knowledge bases' own vector db instances for the registry.

    agno's ``Registry.add_vector_db`` dedupes by ``id`` and warns about every
    *distinct* instance that shares one. ``PgVector`` derives its id from
    ``(db_url, table_name)``, so a copy rebuilt here would be equal-but-distinct
    from the one each knowledge base searches through, and would collide with
    it every time AgentOS walks a component's knowledge. Handing the registry
    the live objects means it resolves the same vector db the agents use.
    """
    return [
        knowledge.vector_db
        for knowledge in knowledge_entries()
        if knowledge.vector_db is not None
    ]


def create_knowledge_entries() -> list[Knowledge]:
    """Build knowledge instances for registry registration.

    Returns the live ``Knowledge`` objects so agno's ``Agent.from_dict`` can
    resolve a config's ``knowledge: {"name": ...}`` by display name.
    """
    from knowledge.security.knowledge_base import security_knowledge
    from knowledge.user.knowledge_base import user_knowledge
    from learning import learned_knowledge

    return [learned_knowledge, security_knowledge, user_knowledge]


def knowledge_entries() -> list[Knowledge]:
    """The built-in knowledge bases and the ones people created
    (:mod:`knowledge.bases`), the live objects.

    The boot's schema migration reads only the built-in ones
    (:func:`create_knowledge_entries`): it runs before the ``ixora`` tables,
    which list the others, exist.
    """
    from knowledge.bases import custom_knowledge

    return [*create_knowledge_entries(), *custom_knowledge()]
