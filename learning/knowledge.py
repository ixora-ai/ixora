"""
Shared IBM i Learned Knowledge Base
====================================

Single PgVector Knowledge instance shared by all agents and the team.
Every writer tags entries with its learning namespace: ``shared`` for the
instance base, ``agent:<id>`` for an agent's own (``learning.namespaces``).

Tables (auto-created on first use):
  - ibmi_learned_knowledge           — PgVector embeddings + metadata
  - ibmi_learned_knowledge_contents  — Full document content storage

The ``ibmi_knowledge`` attribute is constructed lazily on first access
(PEP 562 ``__getattr__``) so importing this module — or anything that
re-exports it — does not require Postgres at import time. That keeps
tier-1 unit tests infrastructure-free.
"""

from typing import Any

from knowledge.factory import create_knowledge

_ibmi_knowledge: Any = None


def __getattr__(name: str) -> Any:
    if name == "ibmi_knowledge":
        global _ibmi_knowledge
        if _ibmi_knowledge is None:
            _ibmi_knowledge = create_knowledge(
                name="IBM i Learned Knowledge",
                table_name="ibmi_learned_knowledge",
                max_results=10,
            )
        return _ibmi_knowledge
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
