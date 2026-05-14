"""
IBM i Assistant

Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample),
runs PASE / CL commands, queries IBM i docs via a knowledge sub-agent,
and pulls web context when needed.

Tool composition:
  - SQL_TOOLS + SYSTEM_ACTION_TOOLS  (curated MCP toolset)
  - query_web         (WebContextProvider sub-agent — Parallel.ai)
  - query_ibmi_docs   (IBMiKnowledgeContextProvider — knowledge_agent_team_member)

Test: uv run python -m agents.ibmi_assistant
"""

from agents.utils.tools import list_toolsets
from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
    SYSTEM_ACTION_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    TOOL_CATALOG,
    WEB,
    build_instructions,
)
from agents.utils.knowledge_context import ibmi_docs_instructions, ibmi_docs_tools
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-assistant"
NAME = system_agent_name("IBM i Assistant")

DESCRIPTION = """\
Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample), \
runs PASE / CL commands, queries IBM i docs via a knowledge sub-agent, \
and pulls web context when needed.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SQL_POLICY,
    TOOL_CATALOG,
    LEARNING,
    FORMATTING,
    WEB,
    ibmi_docs_instructions(),
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — providers + curated SQL/system MCP toolset
# =============================================================================

tools = collect_tools(
    *web_tools(agent_model_id=DEFAULT_MODEL_ID),
    *ibmi_docs_tools(agent_model_id=DEFAULT_MODEL_ID),
    ixora_tools(
        toolset=list_toolsets(),
        include_tools=SQL_TOOLS + SYSTEM_ACTION_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
)

# =============================================================================
# Skills — procedural knowledge for IBM i work (progressive disclosure)
# =============================================================================

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / "ibmi"))])

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

ibmi_assistant = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=agent_db,
    learning=learning,
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

ibmi_assistant_team_member = ibmi_assistant.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    ibmi_assistant.print_response(
        "List the schemas on this system, then describe the first one.",
        stream=True,
    )
