"""
IBM i SQL Service Guide

Helps users discover and learn IBM i SQL Services — browse by category, search
by name, view examples, and explore by schema or type. Core SQL tools
available as backup for ad-hoc queries.

Combines tools from multiple toolsets:
  - sysadmin_discovery  (service categories, schema counts)
  - sysadmin_browse     (browse by category, schema, SQL object type)
  - sysadmin_search     (search by name, get examples, locate services)
  - CORE_SQL_TOOLS      (execute_sql, validate_query, describe_sql_object)
  - Web research        (query_web — Parallel.ai via WebContextProvider)

The ``db_application`` toolset (SQL error log / statement parsing / SQLCODE
lookup / name delimiting) is intentionally NOT included: ibmi-mcp-server
v0.5.1 rejects the whole ``tools/db-application.yaml`` at load time
(``QSYS2.DELIMIT_NAME(...)`` trips the read-only validator), so requesting
those tool names made the entire MCP toolkit fail to initialize for this
agent. Tracking restoring the toolset once the validator is fixed upstream.

Test: uv run python -m agents.sql_service_guide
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

AGENT_ID = "ibmi-sql-service-guide"
NAME = system_agent_name("IBM i SQL Service Guide")

DESCRIPTION = """\
Helps users discover and learn IBM i SQL Services — browse by category, \
search by name, view examples, and explore by schema or type. Does NOT \
execute SQL Services; it teaches users about them.\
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
# Tools — IBM i MCP tools (4 toolsets) + core SQL + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        [
            "sysadmin_discovery",
            "sysadmin_browse",
            "sysadmin_search",
        ],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Discovery-scoped procedural knowledge (loaded on demand)
# =============================================================================

GUIDE_SKILLS = [
    "sql-service-discovery",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in GUIDE_SKILLS]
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

sql_service_guide_agent = Agent(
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

sql_service_guide_team_member = sql_service_guide_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    sql_service_guide_agent.print_response(
        "What SQL Services are available for performance monitoring? Show me an example for SYSTEM_STATUS.",
        stream=True,
    )
