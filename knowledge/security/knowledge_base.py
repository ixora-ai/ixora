"""Security Knowledge Base — curated attack vectors, rules, and findings.

Separate from ``ibmi_knowledge`` (the learnings store). This is the static/curated
layer that agents auto-search before each response via ``search_knowledge=True``.

Tables (auto-created on first use):
  - security_knowledge           — PgVector embeddings + metadata
  - security_knowledge_contents  — Full document content storage
"""

from knowledge.factory import create_knowledge

NAME = "IBM i Security Knowledge"
DESCRIPTION = (
    "Curated security knowledge base — attack vectors, security rules, and "
    "verified findings. Auto-searched by security agents before each response."
)

security_knowledge = create_knowledge(
    name=NAME,
    table_name="security_knowledge",
)
