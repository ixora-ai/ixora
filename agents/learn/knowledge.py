"""
Shared IBM i Learned Knowledge Base
====================================

Single PgVector Knowledge instance shared by all agents. Each agent writes
domain-specific insights tagged with a namespace; the team reads across all
namespaces using namespace="global".

Tables (auto-created on first use):
  - ibmi_learned_knowledge  — PgVector embeddings + metadata
  - ibmi_learned_contents   — Full document content storage
"""

from agno.knowledge import Knowledge
from agno.vectordb.pgvector import PgVector, SearchType

from agents.base import get_embedder
from db import db_url, get_postgres_db

ibmi_knowledge = Knowledge(
    name="IBM i Learned Knowledge",
    vector_db=PgVector(
        db_url=db_url,
        table_name="ibmi_learned_knowledge",
        search_type=SearchType.hybrid,
        embedder=get_embedder(),
    ),
    max_results=10,
    contents_db=get_postgres_db(contents_table="ibmi_learned_contents"),
)
