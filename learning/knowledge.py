"""
Shared Learned Knowledge Base
=============================

Single PgVector Knowledge instance shared by all agents and the team.
Every writer tags entries with its learning namespace: ``shared`` for the
instance base, ``agent:<id>`` for an agent's own (``learning.namespaces``).

Tables (auto-created on first use):
  - learned_knowledge           — PgVector embeddings + metadata
  - learned_knowledge_contents  — Full document content storage

The ``learned_knowledge`` attribute is constructed lazily on first access
(PEP 562 ``__getattr__``) so importing this module — or anything that
re-exports it — does not require Postgres at import time. That keeps
tier-1 unit tests infrastructure-free.
"""

from typing import Any

from knowledge.factory import create_knowledge

_learned_knowledge: Any = None


def __getattr__(name: str) -> Any:
    if name == "learned_knowledge":
        global _learned_knowledge
        if _learned_knowledge is None:
            _learned_knowledge = create_knowledge(
                name="Learned Knowledge",
                table_name="learned_knowledge",
                max_results=10,
            )
        return _learned_knowledge
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
