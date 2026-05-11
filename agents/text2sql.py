"""
IBM i Text-to-SQL Agent

Translates natural language questions into Db2 for i SQL queries — schema
exploration, query generation, validation, and execution against IBM i
systems. The go-to agent for ad-hoc SQL work.

Uses the full SQL tool suite (7 tools) for complete database interaction:
  - execute_sql, validate_query, describe_sql_object
  - list_schemas, list_tables_in_schema, get_table_columns, get_related_objects
  - Web research (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.text2sql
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

AGENT_ID = "ibmi-text2sql"
NAME = system_agent_name("IBM i Text-to-SQL Agent")

DESCRIPTION = """\
Translates natural language questions into Db2 for i SQL queries — schema \
exploration, query generation, validation, and execution against IBM i \
systems. The go-to agent for ad-hoc SQL work.\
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
# Tools — SQL tools (include_tools, no MCP toolsets) + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
)

# =============================================================================
# Skills — Schema exploration and SQL error diagnosis (loaded on demand)
# =============================================================================

TEXT2SQL_SKILLS = [
    "schema-exploration",
    "sql-error-diagnosis",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in TEXT2SQL_SKILLS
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

text2sql_agent = Agent(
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

text2sql_team_member = text2sql_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    text2sql_agent.print_response(
        "What tables are in the QIWS schema? Show me the first 5 rows of QCUSTCDT.",
        stream=True,
    )
