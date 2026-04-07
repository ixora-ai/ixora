"""
IBM i Security Remediation Planner

Generates specific, executable remediation commands for security findings
produced by the scanner agents. Plans CL/SQL commands with execution
order, prerequisites, rollback steps, and impact assessment. Does NOT
execute commands — produces plans for administrator review.

Toolsets:
  - security_all       (17 tools — for looking up affected objects)
  - library_list_all   (8 tools — for library-specific remediation)
  - CORE_SQL_TOOLS     (execute_sql, validate_query, describe_sql_object)
  - introspect_security (security baseline reference)
  - Exa MCP            (web search for IBM documentation)

Test: uv run python -m agents.security_remediation_planner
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
    system_agent_id,
    system_agent_name,
)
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
from knowledge.security.knowledge_base import security_knowledge
from knowledge.security.tools import create_introspect_security_tool
from learnings import Namespace, get_agent_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-remediation-planner"
NAME = system_agent_name("IBM i Security Remediation Planner")

DESCRIPTION = """\
Generates specific CL and SQL remediation commands for security \
findings. Produces execution plans with ordering, prerequisites, \
rollback steps, and application impact assessment. Does NOT execute \
commands — plans are for administrator review and approval only. \
Route findings here AFTER scanner synthesis when CRITICAL or HIGH \
severity items require remediation.\
"""

# =============================================================================
# Instructions
# =============================================================================

SECURITY_CONFIRMATION_TOOLS = [
    "execute_impersonation_lockdown",
    "repopulate_special_authority_detail",
]

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    LEARNING,
    FORMATTING,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — broad security toolset for looking up affected objects
# =============================================================================

tools = collect_tools(
    mcp_tools(
        ["security_all", "library_list_all"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS
        + SECURITY_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_introspect_security_tool(),
)

# =============================================================================
# Skills
# =============================================================================

REMEDIATION_SKILLS = [
    "attack-vector-scanning",
    "severity-classification",
    "compliance-mapping",
]

skills = Skills(
    loaders=[LocalSkills(str(SKILLS_DIR / s)) for s in REMEDIATION_SKILLS]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_remediation_planner = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    knowledge=security_knowledge,
    search_knowledge=True,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY_REMEDIATION),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_remediation_planner_team_member = (
    security_remediation_planner.deep_copy(
        update={
            "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
            "role": DESCRIPTION,
            "id": None,
        }
    )
)

if __name__ == "__main__":
    security_remediation_planner.print_response(
        "Generate remediation commands for *PUBLIC authority on ADDPFTRG.",
        stream=True,
    )
