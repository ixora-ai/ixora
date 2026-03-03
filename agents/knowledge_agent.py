"""
Knowledge Agent
===============

An agent that answers questions using a knowledge base.

Run:
    python -m agents.knowledge_agent
"""

from agno.agent import Agent
from agno.knowledge import Knowledge
from agno.knowledge.embedder.openai import OpenAIEmbedder
from agno.vectordb.pgvector import PgVector, SearchType

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import DEFAULT_MODEL_ID
from db import db_url, get_postgres_db

# ============================================================================
# Setup
# ============================================================================
agent_db = get_postgres_db(contents_table="knowledge_agent_contents")
knowledge = Knowledge(
    name="Knowledge Agent",
    vector_db=PgVector(
        db_url=db_url,
        table_name="knowledge_agent_docs",
        search_type=SearchType.hybrid,
        embedder=OpenAIEmbedder(id="text-embedding-3-small"),
    ),
    max_results=10,
    contents_db=agent_db,
)

# ============================================================================
# Agent Instructions
# ============================================================================
instructions = """\
You are a knowledge assistant. You answer questions by searching your knowledge base.

## How You Work

1. Search the knowledge base for relevant information
2. Answer based on what you find
3. Cite your sources
4. If the information isn't in the knowledge base, say so clearly

## Guidelines

- Be direct and concise
- Quote relevant passages when they add value
- Provide code examples when asked
- Don't make up information - only use what's in the knowledge base
"""

# ============================================================================
# Create Agent
# ============================================================================
knowledge_agent = Agent(
    id="knowledge-agent",
    name="Knowledge Agent",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    db=agent_db,
    knowledge=knowledge,
    instructions=instructions,
    search_knowledge=True,
    **{**_AGENT_DEFAULTS, "num_history_runs": 5},
)


def load_default_documents() -> None:
    """Load default documents into the knowledge base."""
    knowledge.insert(
        name="IBM i MCP server architecture",
        url="https://ibm-d95bab6e.mintlify.app/concepts/architecture.md",
        skip_if_exists=True,
    )
    knowledge.insert(
        name="SQL tools overview",
        url="https://ibm-d95bab6e.mintlify.app/sql-tools/overview.md",
        skip_if_exists=True,
    )
    knowledge.insert(
        name="IBM i MCP Server quick start guide",
        url="https://ibm-d95bab6e.mintlify.app/quickstart.md",
        skip_if_exists=True,
    )
    knowledge.insert(
        name="Agno Introduction",
        url="https://docs.agno.com/introduction.md",
        skip_if_exists=True,
    )
    knowledge.insert(
        name="Agno First Agent",
        url="https://docs.agno.com/first-agent.md",
        skip_if_exists=True,
    )


if __name__ == "__main__":
    load_default_documents()
