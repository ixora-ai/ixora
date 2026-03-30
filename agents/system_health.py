"""
IBM i System Health Agent

Monitors IBM i system performance and diagnoses resource issues — CPU,
memory, disk/ASP, temp storage, job counts, and collection services.
Uses curated performance and daily health toolsets for structured,
severity-rated assessments. Core SQL tools available as backup for
ad-hoc queries.

Combines tools from multiple toolsets:
  - performance    (system_status, active_job_info, memory_pools, etc.)
  - daily_health   (joblog_info, system_value_lookup)
  - CORE_SQL_TOOLS (execute_sql, validate_query, describe_sql_object)
  - Exa MCP        (web search for IBM i documentation and troubleshooting)

Test: uv run python -m agents.system_health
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

AGENT_ID = "ibmi-system-health"
NAME = system_agent_name("IBM i System Health Agent")

DESCRIPTION = """\
Monitors IBM i system performance and diagnoses resource issues — CPU, \
memory, disk/ASP, temp storage, job counts, and collection services. \
Does NOT handle security, database exploration, or PTF management.\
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
# Tools — IBM i MCP tools (2 toolsets) + Exa web search
# =============================================================================

tools = collect_tools(
    mcp_tools(
        [
            "performance",
            "daily_health",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
)

# =============================================================================
# Skills — Health-check procedural knowledge (loaded on demand)
# =============================================================================

HEALTH_SKILLS = [
    "health-check",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in HEALTH_SKILLS]
)

# =============================================================================
# Agent Instance
# =============================================================================

system_health_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.HEALTH),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

system_health_team_member = system_health_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_health_agent.print_response(
        "Give me a full system health check — CPU, memory, and top jobs.",
        stream=True,
    )
