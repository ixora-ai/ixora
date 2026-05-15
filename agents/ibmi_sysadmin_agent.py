"""
IBM i Sys Admin Agent

Reference sys admin agent for IBM i. Investigates jobs, job logs, errors,
performance issues, and configuration concerns (PTFs, CVEs, hardware,
software). Combines curated YAML-defined MCP toolsets with IBM i docs +
web context providers. No text-to-SQL or schema exploration tools — the
generalist IBM i Agent owns that surface.

Tool composition:
  - performance, job_management, troubleshooting, ptf_management,
    system_actions toolsets (~19 MCP tools)
  - execute_sql, validate_query (minimal SQL for ad-hoc QSYS2 queries)
  - query_web        (WebContextProvider — Parallel.ai)
  - query_ibmi_docs  (IBMiKnowledgeContextProvider — knowledge_agent)

Test: uv run python -m agents.ibmi_sysadmin_agent
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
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
from agents.utils.knowledge_context import ibmi_docs_instructions, ibmi_docs_tools
from agents.utils.toolsets import collect_tools, ixora_tools
from agents.utils.web_context import web_instructions, web_tools
from learning import get_learning
from learning.schemas.health import HEALTH_LEARNING_CONFIG

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-sysadmin-agent"
NAME = system_agent_name("IBM i Sys Admin Agent")

DESCRIPTION = """\
Reference sys admin agent for IBM i. Investigates jobs, job logs, errors, \
performance issues, and configuration concerns (PTFs, CVEs, hardware, \
software). Uses curated YAML-defined MCP toolsets plus IBM i docs and web \
research sub-agents. Does NOT do schema exploration or text-to-SQL — route \
those to the IBM i Agent.\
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
    ibmi_docs_instructions(),
    web_instructions(),
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — curated MCP toolsets + minimal SQL + docs/web providers
# =============================================================================

SYSADMIN_TOOLSETS = [
    "performance",
    "job_management",
    "troubleshooting",
    "ptf_management",
    "system_actions",
]

# Minimal SQL surface — agents need ad-hoc QSYS2 queries for triage, but
# describe_sql_object / sample_rows / schema browsing are out of scope.
SYSADMIN_SQL_TOOLS = ["execute_sql", "validate_query"]

tools = collect_tools(
    *web_tools(agent_model_id=DEFAULT_MODEL_ID),
    *ibmi_docs_tools(agent_model_id=DEFAULT_MODEL_ID),
    ixora_tools(
        SYSADMIN_TOOLSETS,
        include_tools=SYSADMIN_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS + SYSTEM_ACTION_TOOLS,
    ),
)

# =============================================================================
# Skills — consolidated sysadmin skill (tool-agnostic, progressive disclosure)
# =============================================================================

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / "sysadmin"))])

# =============================================================================
# Module References
# =============================================================================

learning = get_learning(HEALTH_LEARNING_CONFIG)
agent_model = get_model(model_id=DEFAULT_MODEL_ID)
team_model = get_model(model_id=DEFAULT_TEAM_MODEL_ID)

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
# Team Member Variant (deep copy, lighter model)
# =============================================================================

sysadmin_team_member = sysadmin_agent.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    sysadmin_agent.print_response(
        "Show me top CPU consumers and any locked jobs.",
        stream=True,
    )
