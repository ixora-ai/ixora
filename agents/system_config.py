"""
IBM i System Configuration Agent

Helps administrators understand and manage IBM i system setup and maintenance —
hardware resources, software products, licensing, JVM monitoring, PTF currency,
and critical update identification. Core SQL tools available as backup for
ad-hoc queries.

Combines tools from multiple toolsets:
  - system_configuration  (hardware, software, licensing, JVMs, config status)
  - ptf_management        (PTF currency, outdated groups, critical updates)
  - system_actions         (execute_cl_command, execute_pase_command)
  - CORE_SQL_TOOLS        (execute_sql, validate_query, describe_sql_object)
  - Web research          (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.system_config
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    CORE_SQL_TOOLS,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    SYSTEM_ACTION_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_tools
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-system-config"
NAME = system_agent_name("IBM i System Configuration Agent")

DESCRIPTION = """\
Helps understand and manage IBM i system setup and maintenance — hardware \
resources, software products, licensing, JVM monitoring, PTF currency, and \
critical update identification. Does NOT handle performance monitoring or \
security assessments.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i MCP tools (3 toolsets) + core SQL + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        [
            "system_configuration",
            "ptf_management",
            "system_actions",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + SYSTEM_ACTION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Configuration-scoped procedural knowledge (loaded on demand)
# =============================================================================

CONFIG_SKILLS = [
    "ptf-assessment",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in CONFIG_SKILLS]
)

# =============================================================================
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

system_config_agent = Agent(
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

system_config_team_member = system_config_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_config_agent.print_response(
        "Check my PTF currency. Are there any critical updates I'm missing?",
        stream=True,
    )
