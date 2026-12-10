"""
IBM i Agent

Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample),
runs CL commands, and pulls web context when needed.

Tool composition:
  - IBMiToolkit scoped to GENERALIST_TOOLSETS  (fixed SQL/CL surface +
    curated catalog via list_toolsets/list_tools/describe_tool/run_tool)
  - query_web         (WebContextProvider sub-agent — Parallel.ai)

This module defines the built-in IBM i team's member (``teams/ibmi_team.py``),
which runs on the connection of the applied catalog agent ``ibmi-agent``. The
standalone agent is the catalog manifest ``catalog/ibmi-agent``, which an admin
applies; ``build_ibmi_agent()`` builds an agent that is not registered and
exists to be copied.

Test: uv run python -m agents.ibmi_agent
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import SKILLS_DIR, system_agent_id, system_agent_name
from agents.utils.common import (
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY_PRIMARY,
    TOOL_CATALOG,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_tools
from learning import get_learning
from runtime.agents import team_member_of

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-agent"
NAME = system_agent_name("IBM i Agent")

DESCRIPTION = """\
Generalist IBM i agent. Talks to Db2 for i (SQL + describe + sample), \
runs CL commands, and pulls web context when needed.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SQL_POLICY_PRIMARY,
    TOOL_CATALOG,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — providers + curated SQL/system IBM i toolsets
# =============================================================================

GENERALIST_TOOLSETS = [
    "database_investigation",
    "db_utility",
    "object_management",
    "service_discovery",
    "system_health",
    "application_services",
    "message_queue",
    "ifs_operations",
]

tools = collect_tools(
    *web_tools(),
    # Its skills propose changes (CHG*, GRTOBJAUT, ...) that run_cl runs
    # once the user confirms.
    ixora_tools(GENERALIST_TOOLSETS, cl_read_only=False),
)

# =============================================================================
# Skills — procedural knowledge for IBM i work (progressive disclosure)
# =============================================================================

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / "ibmi"))])

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(agent_id=AGENT_ID)
team_model = get_model(agent_id=AGENT_ID, team=True)

# =============================================================================
# Factories — construct on demand from the declarative config above
# =============================================================================
#
# The sections above stay the single declarative source for this agent's
# identity, instructions, tools, and skills. The factories below just assemble
# an ``Agent`` from them, so callers build the agent when they need it instead
# of at import time.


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
    """Construct the team-member variant (deep copy, inherits base model, no id)."""
    agent = build_ibmi_agent()
    member = agent.deep_copy(
        update={
            "model": team_model,
            "role": DESCRIPTION,
            "id": None,
        }
    )
    return team_member_of(member, agent.id)  # type: ignore[arg-type]


# =============================================================================
# Team member
# =============================================================================
#
# ``teams/ibmi_team.py`` imports the team member. The standalone agent is the
# catalog manifest ``catalog/ibmi-agent``, which an admin applies.

ibmi_assistant_team_member = build_ibmi_agent_team_member()


if __name__ == "__main__":
    ibmi_assistant_team_member.print_response(
        "List the schemas on this system, then describe the first one.",
        stream=True,
    )
