"""
IBM i SQL Services Agent

A comprehensive agent built from the SQL Services covered in Vern Hamberg's
"Working with SQL Services" session (WMCPA 2026). Provides daily health checks,
troubleshooting, spool file management, database investigation, schema
exploration, SQL Service discovery, and system actions through natural language.

Combines tools from multiple toolsets:
  - performance        (system_status, active_job_info, memory_pools, etc.)
  - daily_health       (joblog_info, system_value_lookup)
  - troubleshooting    (object_lock_info, job_info, stack_info, sqlstate/sqlcode)
  - spool_basic        (output_queue_entries, old_spool_files)
  - database_investigation (object_statistics, compare_file, validate_data)
  - SQL_TOOLS          (built-in: list_tables_in_schema, validate_query, execute_sql, etc.)
  - sysadmin_*         (SQL Service discovery, browse, search)
  - system_actions     (execute_cl_command — requires confirmation)
  - Exa MCP            (web search for IBM i documentation and troubleshooting)

Test: uv run python -m agents.ibmi_services
"""

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SKILLS_DIR,
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
)
from agents.learn import Namespace, get_agent_learning
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    SQL_POLICY,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, exa_tools, mcp_tools
from db.session import db_url

# =============================================================================
# Agent Configuration
# =============================================================================

from agents.config import system_agent_id, system_agent_name

AGENT_ID = "ibmi-sql-services"
NAME = system_agent_name("IBM i SQL Services Agent")

DESCRIPTION = """\
Gateway to IBM i SQL Services: translates natural language into the right \
QSYS2/SYSTOOLS calls for system health, troubleshooting, spool files, \
database investigation, schema exploration, and SQL Service discovery. \
Does NOT handle security assessments or compliance analysis.\
"""

# =============================================================================
# Instructions
# =============================================================================

# Services-specific learning protocol (replaces generic LEARNING block)
SERVICES_LEARNING = """\
## Learning Protocol

You have access to `search_learnings`, `search_all_learnings`, and `save_learning` \
tools for building reusable IBM i knowledge over time.

**Before substantive work — search first:**
- Call `search_learnings` at the start of a task for relevant past insights
- Use `search_all_learnings` when cross-domain context may help
- Use specific queries: "QSYS2.ACTIVE_JOB_INFO CPU filtering" not "jobs"

**When to save a learning:**
- Non-obvious IBM i SQL Service behavior (quirks, defaults, version differences)
- Effective tool combinations for a task (e.g., "use system_status then memory_pools for health checks")
- Troubleshooting steps that resolved a specific error or investigation

**What makes a good learning:**
- Title: concise, searchable (e.g., "FETCH FIRST required for QSYS2.OBJECT_LOCK_INFO")
- Learning: the reusable insight, not raw query output
- Tags: 2-4 domain tags (e.g., ["sql-services", "performance", "troubleshooting"])

**Never save:** raw query results, common IBM i knowledge, or duplicates. \
Always `search_learnings` before saving.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    SERVICES_LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — IBM i MCP tools (7 toolsets + built-in SQL) + Exa web search
# =============================================================================

# Write tools that require confirmation
WRITE_TOOLS = ["execute_cl_command", "execute_pase_command"]

tools = collect_tools(
    mcp_tools(
        [
            "performance",
            "daily_health",
            "troubleshooting",
            "spool_basic",
            "database_investigation",
            "db_utility",
            "sysadmin_discovery",
            "sysadmin_browse",
            "sysadmin_search",
            "system_actions",
        ],
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + WRITE_TOOLS,
    ),
    exa_tools(),
)

# =============================================================================
# Skills — Operations-scoped procedural knowledge (loaded on demand)
# =============================================================================

SERVICES_SKILLS = [
    "health-check",
    "troubleshooting",
    "schema-exploration",
    "sql-service-discovery",
    "sql-error-diagnosis",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in SERVICES_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

ibmi_services_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.IBMI_SERVICES),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

ibmi_services_team_member = ibmi_services_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    ibmi_services_agent.print_response(
        "Give me a full system health check — CPU, memory, and top jobs.",
        stream=True,
    )
