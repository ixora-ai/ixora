"""
IBM i DB Performance Agent

Specialized agent for database performance optimization on IBM i. Monitors
database activity, analyzes query behavior, inspects maintained temporary
indexes (MTIs), and advises on index strategy using SQL Services.

Combines tools from multiple sources:
  - db_performance    (get_database_monitor_info, get_query_supervisor_thresholds, etc.)
  - CORE_SQL_TOOLS    (built-in: execute_sql, validate_query, describe_sql_object)
  - Web research      (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.db_performance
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

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-db-performance"
NAME = system_agent_name("IBM i DB Performance Agent")

DESCRIPTION = """\
Optimizes IBM i query performance and index strategy — database monitors, \
query supervisor thresholds, active query analysis, and maintained temporary \
index (MTI) inspection. Does NOT handle schema exploration or system health \
monitoring.\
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
# Tools — DB performance MCP tools + built-in SQL + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        ["db_performance"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Performance-scoped procedural knowledge (loaded on demand)
# =============================================================================

DB_PERF_SKILLS = [
    "db-optimization",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in DB_PERF_SKILLS]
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

db_performance_agent = Agent(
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

db_performance_team_member = db_performance_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    db_performance_agent.print_response(
        "Are there any maintained temporary indexes on this system? Show me the query supervisor thresholds.",
        stream=True,
    )
