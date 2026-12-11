"""User Documents Knowledge Base — general-purpose store for uploads.

Unlike ``security_knowledge`` (curated) or ``learned_knowledge`` (learnings), this
base ships empty: it's the destination for arbitrary documents a user uploads to
an agent. No seed script — the tables are created on the first upload.

Tables (auto-created on first use):
  - user_knowledge           — PgVector embeddings + metadata
  - user_knowledge_contents  — Full document content storage
"""

from knowledge.factory import create_knowledge

NAME = "User Documents"

user_knowledge = create_knowledge(
    name=NAME,
    table_name="user_knowledge",
)
