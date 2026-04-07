"""
IBM i Authority & Access Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Systematically identifies authority-based vulnerabilities across database
files, commands, and programs -- *PUBLIC exposure, trigger/rename attacks,
adopted authority, and command audit gaps.

Toolsets:
  - security_vulnerability_assessment (13 tools)
  - security_audit                    (2 tools)
  - CORE_SQL_TOOLS                    (execute_sql, validate_query, describe_sql_object)
  - Exa MCP                           (web search)
  - save_finding                       (persist to security knowledge base)

Test: uv run python -m agents.security_authority_scanner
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
from knowledge.security.tools import create_save_finding_tool
from learnings import Namespace, get_agent_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-authority-scanner"
NAME = system_agent_name("IBM i Authority & Access Scanner")

DESCRIPTION = """\
Scans IBM i authority and access vulnerabilities: *PUBLIC exposure on \
database files (read/write/delete/update), trigger and rename attack \
surfaces, adopted authority programs with public access, command \
authority on attack vector commands, and command audit settings. \
Does NOT handle user profile analysis, library list security, or \
system configuration baselines.\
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
# Tools
# =============================================================================

SECURITY_CONFIRMATION_TOOLS = ["repopulate_special_authority_detail"]

tools = collect_tools(
    mcp_tools(
        ["security_vulnerability_assessment", "security_audit"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS
        + SECURITY_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
)

# =============================================================================
# Skills
# =============================================================================

AUTHORITY_SKILLS = [
    "attack-vectors",
    "authority-exposure",
    "severity-classification",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / s)) for s in AUTHORITY_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_authority_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_AUTHORITY),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_authority_scanner_team_member = (
    security_authority_scanner.deep_copy(
        update={
            "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
            "role": DESCRIPTION,
            "id": None,
        }
    )
)

if __name__ == "__main__":
    security_authority_scanner.print_response(
        "Scan all authority and access attack vectors on this system.",
        stream=True,
    )
