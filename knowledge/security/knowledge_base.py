"""Security Knowledge Base — curated attack vectors, rules, and findings.

Separate from ``ibmi_knowledge`` (the learnings store). This is the static/curated
layer agents search on demand: ``search_knowledge=True`` registers a
``search_knowledge_base`` tool the agent calls (agentic RAG), not an automatic
pre-response injection.

Tables (auto-created on first use):
  - security_knowledge           — PgVector embeddings + metadata
  - security_knowledge_contents  — Full document content storage
"""

from knowledge.factory import create_knowledge

NAME = "IBM i Security Knowledge"
DESCRIPTION = (
    "Curated security attack vectors, severity rules, and assessment findings "
    "consumed by the security agent and security assessment workflow."
)

security_knowledge = create_knowledge(
    name=NAME,
    table_name="security_knowledge",
)
