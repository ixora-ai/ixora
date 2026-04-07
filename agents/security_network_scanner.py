"""
IBM i Network & Exit Point Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Assesses network security exposure: exit point coverage, active TCP/IP
services, HTTP server configurations, open connections, and remote
access controls (DDM, PCSACC, ALWANYNET).

Toolsets:
  - communication_services (8 tools — netstat, HTTP, TCP/IP, network attrs)
  - application_services   (8 tools — includes list_exit_programs)
  - CORE_SQL_TOOLS         (execute_sql, validate_query, describe_sql_object)
  - Exa MCP                (web search)
  - save_finding           (persist to security knowledge base)

Test: uv run python -m agents.security_network_scanner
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

AGENT_ID = "ibmi-security-network-scanner"
NAME = system_agent_name("IBM i Network & Exit Point Scanner")

DESCRIPTION = """\
Assesses IBM i network security exposure: exit point and exit program \
coverage, active HTTP servers and TCP/IP services, open network \
connections, DDM/DRDA access controls, and network attribute \
configuration. Missing exit programs on critical exit points (FTP, \
ODBC, DDM, REXEC) indicate unmonitored network entry points. \
Does NOT handle file authority, user profiles, library lists, or \
system value baselines.\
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

tools = collect_tools(
    mcp_tools(
        ["communication_services", "application_services"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
)

# =============================================================================
# Skills
# =============================================================================

NETWORK_SKILLS = [
    "network-security",
    "severity-classification",
]

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / s)) for s in NETWORK_SKILLS])

# =============================================================================
# Agent Instance
# =============================================================================

security_network_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_NETWORK),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_network_scanner_team_member = security_network_scanner.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_network_scanner.print_response(
        "Assess network security: exit points, services, and connections.",
        stream=True,
    )
