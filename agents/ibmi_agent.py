"""
IBM i Agent

Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample),
runs CL commands, queries IBM i docs via a knowledge sub-agent,
and pulls web context when needed.

Tool composition:
  - SQL_TOOLS + SYSTEM_ACTION_TOOLS  (curated MCP toolset)
  - query_web         (WebContextProvider sub-agent — Parallel.ai)
  - query_ibmi_docs   (IBMiKnowledgeContextProvider — knowledge_agent_team_member)

Test: uv run python -m agents.ibmi_agent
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
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    WEB,
    build_instructions,
)
from agents.utils.knowledge_context import ibmi_docs_instructions, ibmi_docs_tools
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_instructions, web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-agent"
NAME = system_agent_name("IBM i Agent")

DESCRIPTION = """\
Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample), \
runs CL commands, queries IBM i docs via a knowledge sub-agent, \
and pulls web context when needed.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    WEB,
    ibmi_docs_instructions(),
    web_instructions(),
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — providers + curated SQL/system MCP toolset
# =============================================================================

tools = collect_tools(
    *web_tools(agent_model_id=DEFAULT_MODEL_ID),
    *ibmi_docs_tools(agent_model_id=DEFAULT_MODEL_ID),
    ixora_tools(),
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
# Factories — construct on demand from the declarative config above
# =============================================================================
#
# The sections above stay the single declarative source for this agent's
# identity, instructions, tools, and skills. The factories below just assemble
# an ``Agent`` from them, so callers build the agent when they need it instead
# of at import time. This is the shape the registry redesign consumes via
# ``app/catalog.py`` (see the migration plan).


def build_ibmi_agent() -> Agent:
    """Construct the main IBM i agent."""
    return Agent(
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


def build_ibmi_agent_team_member() -> Agent:
    """Construct the team-member variant (deep copy, lighter model, no id)."""
    return build_ibmi_agent().deep_copy(
        update={
            "model": team_model,
            "role": DESCRIPTION,
            "id": None,
        }
    )


# =============================================================================
# Backward-compat module singletons
# =============================================================================
#
# The registry loader, ``cli.py``, and ``teams/ibmi_team.py`` still import these
# constructed instances. They delegate to the factories above and are removed
# once the loaders call factories directly (see the registry migration plan).

ibmi_assistant = build_ibmi_agent()
ibmi_assistant_team_member = build_ibmi_agent_team_member()


if __name__ == "__main__":
    ibmi_assistant.print_response(
        "List the schemas on this system, then describe the first one.",
        stream=True,
    )
