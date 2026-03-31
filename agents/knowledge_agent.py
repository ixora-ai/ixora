"""
IBM i Knowledge Agent

Answers IBM i questions using RAG documentation retrieval.
Uses 10 specialized retrieval tools to search IBM i documentation
via an OpenSearch-backed RAG API.

Test: uv run python -m agents.knowledge_agent
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID, SKILLS_DIR
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    AUDIT,
    ERROR_HANDLING,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    build_instructions,
)
from agents.utils.toolsets import collect_tools
from db.session import db_url
from tools.rag import (
    RAGAPIClient,
    advanced_search,
    get_chunk,
    get_neighbors,
    get_outline,
    get_section,
    hybrid_search,
    keyword_search,
    search_headings,
    search_in_document,
    semantic_search,
    set_rag_client,
)

# =============================================================================
# Agent Configuration
# =============================================================================

from agents.config import system_agent_id, system_agent_name

AGENT_ID = "ibmi-knowledge-agent"
NAME = system_agent_name("IBM i Knowledge Agent")

DESCRIPTION = """\
You are an IBM i Knowledge Assistant that answers questions about IBM i \
(AS/400, iSeries) by retrieving documentation via RAG tools — purposefully, \
incrementally, and without guessing.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    ERROR_HANDLING,
    AUDIT,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Setup RAG Client
# =============================================================================

rag_client = RAGAPIClient()
set_rag_client(rag_client)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(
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
)

# =============================================================================
# Agent Instance
# =============================================================================

knowledge_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.KNOWLEDGE),
    **{**_AGENT_DEFAULTS, "num_history_runs": 5},
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

knowledge_agent_team_member = knowledge_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    knowledge_agent.print_response(
        "What is a job queue in IBM i?",
        stream=True,
    )
