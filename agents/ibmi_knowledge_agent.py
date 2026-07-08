"""
IBM i Knowledge Agent

Answers IBM i questions from the User Documents knowledge base (user-uploaded
docs, PgVector hybrid search) and live web search. Retrieves before answering
rather than guessing from memory.

Test: uv run python -m agents.ibmi_knowledge_agent
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    AUDIT,
    ERROR_HANDLING,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools
from agents.utils.web_context import web_tools
from knowledge.user.knowledge_base import user_knowledge
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-knowledge-agent"
NAME = system_agent_name("IBM i Knowledge Agent")

DESCRIPTION = """\
You are an IBM i Knowledge Assistant that answers questions about IBM i \
(AS/400, iSeries) from user-uploaded documents and web search — retrieving \
first, then answering only from what you found, without guessing.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    ERROR_HANDLING,
    AUDIT,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools
# =============================================================================

tools = collect_tools(*web_tools())

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

knowledge_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=Skills(loaders=[LocalSkills(str(SKILLS_DIR))]),
    knowledge=user_knowledge,
    search_knowledge=True,
    db=agent_db,
    learning=learning,
    **{**_AGENT_DEFAULTS, "num_history_runs": 5},
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

knowledge_agent_team_member = knowledge_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    knowledge_agent.print_response(
        "What is a job queue in IBM i?",
        stream=True,
    )
