"""
IBM i SQL Service Guide

Helps users discover and learn IBM i SQL Services — browse by category, search
by name, view examples, explore by schema or type, and analyze SQL errors.
Does NOT execute SQL Services; it teaches users about them.

Combines tools from multiple toolsets:
  - sysadmin_discovery  (service categories, schema counts)
  - sysadmin_browse     (browse by category, schema, SQL object type)
  - sysadmin_search     (search by name, get examples, locate services)
  - db_application      (SQL error log, statement parsing, SQLCODE lookup)

Test: uv run python -m agents.sql_service_guide
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
)
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    build_instructions,
)
from agents.utils.toolsets import mcp_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

from agents.config import system_agent_id, system_agent_name

AGENT_ID = "ibmi-sql-service-guide"
NAME = system_agent_name("IBM i SQL Service Guide")

DESCRIPTION = """\
Helps users discover and learn IBM i SQL Services — browse by category, \
search by name, view examples, explore by schema or type, and analyze SQL \
errors. Does NOT execute SQL Services; it teaches users about them.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i MCP tools (4 toolsets, no SQL_TOOLS, no Exa)
# =============================================================================

tools = [
    mcp_tools(
        [
            "sysadmin_discovery",
            "sysadmin_browse",
            "sysadmin_search",
            "db_application",
        ],
    ),
]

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
# Agent Instance
# =============================================================================

sql_service_guide_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SYSADMIN),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

sql_service_guide_team_member = sql_service_guide_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    sql_service_guide_agent.print_response(
        "What SQL Services are available for performance monitoring? Show me an example for SYSTEM_STATUS.",
        stream=True,
    )
