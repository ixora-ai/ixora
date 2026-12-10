"""
IBM i Sys Admin Agent

Reference sys admin agent for IBM i. Investigates jobs, job logs, errors,
performance issues, and configuration concerns (PTFs, CVEs, hardware,
software). Combines curated YAML-defined toolsets from the in-process IBM i
toolkit with a web context provider, plus ad-hoc SQL scoped to operational
QSYS2 services. Business-data
schema exploration and general text-to-SQL belong to the generalist
IBM i Agent.

Tool composition:
  - performance, job_management, troubleshooting, ptf_management,
    message_queue, storage_management, service_discovery, and the
    sysadmin_* service-catalog toolsets — reached via
    list_tools → describe_tool → run_tool
  - fixed toolkit surface: discover_services, validate_sql,
    validate_and_run_sql (ad-hoc QSYS2 queries), run_cl (remediation)
  - query_web        (WebContextProvider — Parallel.ai)

This module defines the built-in IBM i team's member (``teams/ibmi_team.py``),
which runs on the connection of the applied catalog agent ``ibmi-agent``. The
standalone agent is the catalog manifest ``catalog/ibmi-sysadmin-agent``, which an admin
applies; the agent object here is not registered and exists to be copied.

Test: uv run python -m agents.ibmi_sysadmin_agent
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import SKILLS_DIR, system_agent_id, system_agent_name
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY_PRIMARY,
    TOOL_CATALOG,
    WEB,
    build_instructions,
)
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_tools
from learning import get_learning
from learning.schemas.health import HEALTH_LEARNING_CONFIG
from runtime.agents import team_member_of

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-sysadmin-agent"
NAME = system_agent_name("IBM i Sys Admin Agent")

DESCRIPTION = """\
Reference sys admin agent for IBM i. Investigates jobs, job logs, errors, \
performance issues, and configuration concerns (PTFs, CVEs, hardware, \
software). Uses curated YAML-defined IBM i toolsets plus a web research \
sub-agent, and writes ad-hoc SQL scoped to operational QSYS2 services. \
Route business-data schema exploration and general text-to-SQL to the \
IBM i Agent.\
"""

# =============================================================================
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY_PRIMARY,
    TOOL_CATALOG,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — curated IBM i toolsets + ad-hoc QSYS2 SQL + web provider
# =============================================================================
# system_actions is deliberately absent: its only tool (execute_cl_command)
# is write-capable and refused by run_tool — CL execution goes through run_cl.

SYSADMIN_TOOLSETS = [
    "performance",
    "job_management",
    "troubleshooting",
    "ptf_management",
    "message_queue",
    "storage_management",
    "service_discovery",
    "sysadmin_discovery",
    "sysadmin_browse",
    "sysadmin_search",
]

tools = collect_tools(
    *web_tools(),
    # Its skills propose changes (CHG*, GRTOBJAUT, ...) that run_cl runs
    # once the user confirms.
    ixora_tools(SYSADMIN_TOOLSETS, cl_read_only=False),
)

# =============================================================================
# Skills — consolidated sysadmin skill (tool-agnostic, progressive disclosure)
# =============================================================================

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / "sysadmin"))])

# =============================================================================
# Module References
# =============================================================================

learning = get_learning(HEALTH_LEARNING_CONFIG)
agent_model = get_model(agent_id=AGENT_ID)
team_model = get_model(agent_id=AGENT_ID, team=True)

# =============================================================================
# Agent Instance
# =============================================================================

sysadmin_agent = Agent(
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
# Team Member Variant (deep copy — inherits the base model unless overridden)
# =============================================================================

sysadmin_team_member = team_member_of(
    sysadmin_agent.deep_copy(
        update={
            "model": team_model,
            "role": DESCRIPTION,
            "id": None,
        }
    ),
    sysadmin_agent.id,  # type: ignore[arg-type]
)

if __name__ == "__main__":
    sysadmin_agent.print_response(
        "Show me top CPU consumers and any locked jobs.",
        stream=True,
    )
