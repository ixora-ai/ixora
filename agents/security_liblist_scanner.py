"""
IBM i Library List Security Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Analyzes system and user library list configuration for search path
attack vulnerabilities (CWE-427), including writable libraries,
CHGSYSLIBL command exposure, and table creation in system libraries.

Toolsets:
  - library_list_all (8 tools — config + security analysis)
  - CORE_SQL_TOOLS   (execute_sql, validate_query, describe_sql_object)
  - Exa MCP          (web search)
  - save_finding      (persist to security knowledge base)

Additional MCP tools:
  - list_system_libraries_allowing_table_creation (from security toolset)

Test: uv run python -m agents.security_liblist_scanner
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

AGENT_ID = "ibmi-security-liblist-scanner"
NAME = system_agent_name("IBM i Library List Security Scanner")

DESCRIPTION = """\
Analyzes IBM i library list configuration for search path attack \
vulnerabilities (CWE-427): system and user library list ordering, \
CHGSYSLIBL command authority, libraries with excessive *PUBLIC \
authority, and system libraries allowing table creation. Does NOT \
handle file authority, user profiles, or system configuration.\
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

LIBLIST_EXTRA_TOOLS = [
    "list_system_libraries_allowing_table_creation",
]

tools = collect_tools(
    mcp_tools(
        ["library_list_all"],
        include_tools=CORE_SQL_TOOLS + LIBLIST_EXTRA_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
)

# =============================================================================
# Skills
# =============================================================================

LIBLIST_SKILLS = [
    "attack-vectors",
    "severity-classification",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / s)) for s in LIBLIST_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_liblist_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_LIBLIST),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_liblist_scanner_team_member = (
    security_liblist_scanner.deep_copy(
        update={
            "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
            "role": DESCRIPTION,
            "id": None,
        }
    )
)

if __name__ == "__main__":
    security_liblist_scanner.print_response(
        "Analyze the library list for search path vulnerabilities.",
        stream=True,
    )
