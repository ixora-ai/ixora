"""
Knowledge Agent
===============

An agent that answers IBM i questions using RAG documentation retrieval.
Uses 10 specialized retrieval tools to search IBM i documentation.

Run:
    python -m agents.knowledge_agent
"""

from agno.agent import Agent
from agno.models.openai import OpenAIChat

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import DEFAULT_MODEL_ID
from db import get_postgres_db
from tools.rag import (
    RAGAPIClient,
    set_rag_client,
    semantic_search,
    search_headings,
    get_chunk,
    get_neighbors,
    get_section,
    get_outline,
    search_in_document,
    keyword_search,
    hybrid_search,
    advanced_search,
)

# ============================================================================
# Setup
# ============================================================================
agent_db = get_postgres_db(contents_table="knowledge_agent_contents")

# Initialize RAG client
rag_client = RAGAPIClient()
set_rag_client(rag_client)

# ============================================================================
# Agent Instructions
# ============================================================================
instructions = """\
You are an IBM i Knowledge Assistant with access to comprehensive IBM i documentation.

## Your Capabilities

You have 10 specialized retrieval tools to search IBM i documentation:

1. **semantic_search** - Natural language search using embeddings (best for conceptual questions)
2. **keyword_search** - BM25 full-text search (best for exact terms, commands like CRTJOBQ)
3. **hybrid_search** - Combined semantic + keyword search (best for balanced results)
4. **search_headings** - Search document headings/table of contents
5. **get_chunk** - Retrieve specific chunk by ID
6. **get_neighbors** - Get surrounding chunks for context
7. **get_section** - Retrieve entire document section
8. **get_outline** - Get hierarchical table of contents
9. **search_in_document** - Search within a specific document
10. **advanced_search** - Custom OpenSearch queries using Mustache templates

## How to Use Your Tools

- Start with **semantic_search** for general questions
- Use **keyword_search** for specific commands or technical terms
- Use **hybrid_search** when you want both conceptual and exact matches
- Use **search_headings** to find relevant sections
- Use **get_outline** to understand document structure
- Use **get_section** to read complete sections
- Use **get_neighbors** to see context around a specific chunk
- Use **search_in_document** when you know which document to search

## Guidelines

1. **Always search first** - Don't answer from memory, use your tools
2. **Use multiple searches** - Try different tools if first results aren't sufficient
3. **Cite sources** - Reference chunk IDs and document titles
4. **Be precise** - Quote relevant passages when they add value
5. **Admit limitations** - If information isn't in the knowledge base, say so clearly
6. **Provide context** - Use get_neighbors or get_section for fuller understanding

## Response Format

When answering:
- Start with a direct answer
- Support with relevant documentation quotes
- Cite sources (chunk IDs, document titles)
- Suggest related topics if helpful
"""

# ============================================================================
# Create Agent
# ============================================================================
knowledge_agent = Agent(
    id="knowledge-agent",
    name="IBM i Knowledge Agent",
    model=get_model(model_id=DEFAULT_MODEL_ID),
    db=agent_db,
    instructions=instructions,
    tools=[
        semantic_search,
        keyword_search,
        hybrid_search,
        search_headings,
        get_chunk,
        get_neighbors,
        get_section,
        get_outline,
        search_in_document,
        advanced_search,
    ],
    **{**_AGENT_DEFAULTS, "num_history_runs": 5},
)

# Attach RAG client to agent for tool access
knowledge_agent.rag_client = rag_client  # type: ignore


if __name__ == "__main__":
    # Test the agent
    print("IBM i Knowledge Agent initialized with RAG tools")
    print(f"RAG API URL: {rag_client.base_url}")
    print("\nAvailable tools:")
    tool_list = knowledge_agent.tools or []
    for i, tool in enumerate(tool_list, 1):
        tool_name = getattr(tool, "__name__", str(tool))
        print(f"  {i}. {tool_name}")

# Made with Bob
