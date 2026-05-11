"""
IBM i Database Explorer

Investigates IBM i database schemas, objects, and data — schema discovery,
table inspection, file comparison, catalog analysis, dependency tracking,
and data validation. Provides ad-hoc SQL execution with validation guardrails.

Combines tools from multiple toolsets:
  - db_utility               (list_tables_in_schema, describe_sql_object, etc.)
  - database_investigation   (object_statistics, compare_file, validate_data)
  - SQL_TOOLS                (built-in: execute_sql, validate_query, etc.)
  - Web research             (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.db_explorer
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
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

AGENT_ID = "ibmi-db-explorer"
NAME = system_agent_name("IBM i Database Explorer")

DESCRIPTION = """\
Investigates IBM i database schemas, objects, and data — schema discovery, \
table inspection, file comparison, catalog analysis, dependency tracking, \
and data validation. Does NOT handle query performance or security.\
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
# Tools — IBM i MCP tools (2 toolsets + built-in SQL) + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        [
            "db_utility",
            "database_investigation",
        ],
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Schema exploration procedural knowledge (loaded on demand)
# =============================================================================

EXPLORER_SKILLS = [
    "schema-exploration",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in EXPLORER_SKILLS
    ]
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

db_explorer_agent = Agent(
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

db_explorer_team_member = db_explorer_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    db_explorer_agent.print_response(
        "What tables are in the QIWS library? Show me the columns for QCUSTCDT.",
        stream=True,
    )
