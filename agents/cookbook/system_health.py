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
  - Web research   (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.system_health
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
from learning.schemas.health import HEALTH_LEARNING_CONFIG

# =============================================================================
# Agent Configuration
# =============================================================================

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
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i MCP tools (2 toolsets) + Parallel.ai web research sub-agent
# =============================================================================

tools = collect_tools(
    ixora_tools(
        [
            "performance",
            "daily_health",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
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
# Module References
# =============================================================================

learning = get_learning(HEALTH_LEARNING_CONFIG)
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

system_health_agent = Agent(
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

system_health_team_member = system_health_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    system_health_agent.print_response(
        "Give me a full system health check — CPU, memory, and top jobs.",
        stream=True,
    )
