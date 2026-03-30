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
  - Exa MCP               (web search for PTF advisories and IBM documentation)

Test: uv run python -m agents.system_config
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    CORE_SQL_TOOLS,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
)
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

from agents.config import system_agent_id, system_agent_name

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
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i MCP tools (3 toolsets) + core SQL + Exa web search
# =============================================================================

WRITE_TOOLS = ["execute_cl_command", "execute_pase_command"]

tools = collect_tools(
    mcp_tools(
        [
            "system_configuration",
            "ptf_management",
            "system_actions",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + WRITE_TOOLS,
    ),
    exa_tools(),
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
# Agent Instance
# =============================================================================

system_config_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SYS_CONFIG),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

system_config_team_member = system_config_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_config_agent.print_response(
        "Check my PTF currency. Are there any critical updates I'm missing?",
        stream=True,
    )
