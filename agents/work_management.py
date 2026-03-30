"""
IBM i Work Management Agent

Manages IBM i jobs, subsystems, locks, spool files, and system operations.
Handles active job monitoring, troubleshooting hung/locked jobs, spool file
management, and CL/PASE command execution through natural language. Core SQL
tools available as backup for ad-hoc queries.

Combines tools from multiple toolsets:
  - job_management    (active_job_info, job_info, job_queue_info, etc.)
  - troubleshooting   (object_lock_info, stack_info, sqlstate_info, sqlcode_info)
  - spool_basic       (output_queue_entries, old_spool_files)
  - system_actions    (execute_cl_command, execute_pase_command)
  - CORE_SQL_TOOLS    (execute_sql, validate_query, describe_sql_object)
  - Exa MCP           (web search for IBM i troubleshooting documentation)

Test: uv run python -m agents.work_management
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

AGENT_ID = "ibmi-work-management"
NAME = system_agent_name("IBM i Work Management Agent")

DESCRIPTION = """\
Manages IBM i jobs, subsystems, locks, spool files, and system operations — \
active job monitoring, troubleshooting hung/locked jobs, spool file management, \
and CL/PASE command execution. Does NOT handle performance monitoring or \
security.\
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
# Tools — Job/troubleshooting/spool/system MCP tools + Exa web search
# =============================================================================

# Write tools that require confirmation
WRITE_TOOLS = ["execute_cl_command", "execute_pase_command"]

tools = collect_tools(
    mcp_tools(
        ["job_management", "troubleshooting", "spool_basic", "system_actions"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + WRITE_TOOLS,
    ),
    exa_tools(),
)

# =============================================================================
# Skills — Operations-scoped procedural knowledge (loaded on demand)
# =============================================================================

WORK_MGMT_SKILLS = [
    "troubleshooting",
    "sql-error-diagnosis",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in WORK_MGMT_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

work_management_agent = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.JOBS),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

work_management_team_member = work_management_agent.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    work_management_agent.print_response(
        "What's locking object CUSTMAST in PRODLIB? Show me the holding job's call stack.",
        stream=True,
    )
