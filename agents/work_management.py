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
  - Web research     (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.work_management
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
    SYSTEM_ACTION_TOOLS,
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
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — Job/troubleshooting/spool/system MCP tools + Parallel.ai web research
# =============================================================================

tools = collect_tools(
    ixora_tools(
        ["job_management", "troubleshooting", "spool_basic", "system_actions"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + SYSTEM_ACTION_TOOLS,
    ),
    *web_tools(),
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
# Module References
# =============================================================================

learning = get_learning()
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

# =============================================================================
# Agent Instance
# =============================================================================

work_management_agent = Agent(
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

work_management_team_member = work_management_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    work_management_agent.print_response(
        "What's locking object CUSTMAST in PRODLIB? Show me the holding job's call stack.",
        stream=True,
    )
