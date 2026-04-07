"""
IBM i User Profile & Identity Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Assesses identity-based security risks: impersonation vulnerabilities,
excessive privileges, limited capability bypasses, and special authority
distribution.

Tools:
  - 4 targeted MCP tools (impersonation, limited caps, *ALLOBJ users)
  - CORE_SQL_TOOLS        (for ad-hoc QSYS2.USER_INFO queries)
  - introspect_security    (special authority summary recipes)
  - Exa MCP               (web search)
  - save_finding           (persist to security knowledge base)

Test: uv run python -m agents.security_identity_scanner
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
from knowledge.security.tools import (
    create_introspect_security_tool,
    create_save_finding_tool,
)
from learnings import Namespace, get_agent_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-identity-scanner"
NAME = system_agent_name("IBM i User Profile & Identity Scanner")

DESCRIPTION = """\
Assesses IBM i user profile and identity risks: profiles vulnerable to \
impersonation, users with *ALLOBJ or broad Db2 access, limited \
capability bypass paths, special authority distribution, and inactive \
privileged accounts. Uses ad-hoc SQL against QSYS2.USER_INFO for \
deeper investigation. Does NOT handle file authority, attack vectors, \
library lists, or system configuration.\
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
# Tools — curated MCP tools (not a full toolset) + SQL + introspect
# =============================================================================

IDENTITY_TOOLS = [
    "list_user_profiles_vulnerable_to_impersonation",
    "users_with_limited_capabilities",
    "commands_allowed_for_users_with_limited_capabilities",
    "list_users_who_can_see_all_db2_data",
]

tools = collect_tools(
    mcp_tools(
        include_tools=CORE_SQL_TOOLS + IDENTITY_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_introspect_security_tool(),
    create_save_finding_tool(security_knowledge),
)

# =============================================================================
# Skills
# =============================================================================

IDENTITY_SKILLS = [
    "security-sql-services",
    "severity-classification",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / s)) for s in IDENTITY_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_identity_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_IDENTITY),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_identity_scanner_team_member = (
    security_identity_scanner.deep_copy(
        update={
            "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
            "role": DESCRIPTION,
            "id": None,
        }
    )
)

if __name__ == "__main__":
    security_identity_scanner.print_response(
        "Scan user profiles for identity risks and privilege issues.",
        stream=True,
    )
