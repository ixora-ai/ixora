"""
Shared IBM i Learned Knowledge Base
====================================

Single PgVector Knowledge instance shared by all agents and the team.
Every writer tags entries with the namespace returned by
``learning.factory.resolve_namespace()`` — currently the fixed literal
``"ibmi"``.

Tables (auto-created on first use):
  - ibmi_learned_knowledge           — PgVector embeddings + metadata
  - ibmi_learned_knowledge_contents  — Full document content storage
"""

from knowledge.factory import create_knowledge

ibmi_knowledge = create_knowledge(
    name="IBM i Learned Knowledge",
    table_name="ibmi_learned_knowledge",
    max_results=10,
)
