"""
IBM i Security Assistant

Conversational security agent for interactive investigation of IBM i security
posture. Focuses on library list security, user profile impersonation risks,
and system security baselines through natural language.

Combines tools from multiple sources:
  - library_list_all   (8 tools — config + security analysis)
  - security_all       (17 tools — vulnerability assessment + audit + remediation)
  - SQL_TOOLS          (built-in: execute_sql, validate_query, describe_sql_object, etc.)
  - introspect_security (pre-built SQL recipes for system value + attack surface inspection)
  - save_finding        (persist findings to security knowledge base)
  - Exa MCP             (web search for IBM i security documentation)

Test: uv run python -m agents.security_assistant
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
    GUARDRAILS,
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

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-assistant"
NAME = "IBM i Security Agent"

DESCRIPTION = """\
Investigates IBM i security posture across all attack domains: library list \
vulnerabilities, trigger attacks, rename attacks, user profile impersonation, \
adopted authority and privilege escalation, *PUBLIC authority exposure on \
database files and commands, limited capabilities bypass, SQL injection \
detection, and system security baselines (QSECURITY, QAUDCTL, QCRTAUT). \
Does NOT handle performance, database development, job management, or \
general system administration.\
"""

# =============================================================================
# Tool Constants
# =============================================================================

SECURITY_CONFIRMATION_TOOLS = [
    "execute_impersonation_lockdown",
    "repopulate_special_authority_detail",
]

# =============================================================================
# Instructions
# =============================================================================

# Security-specific learning protocol (replaces generic LEARNING block)
SECURITY_LEARNING = """\
## Learning Protocol

You have access to `search_learnings`, `search_all_learnings`, and `save_learning` \
tools for building reusable security knowledge over time.

**Before investigation — search first:**
- Call `search_learnings` at the start of a task for relevant past security insights
- Use `search_all_learnings` when cross-domain context may help \
(e.g., performance issues caused by security misconfiguration)
- Use specific queries: "impersonation *ALLOBJ profiles" not "security"

**When to save a learning:**
- Non-obvious IBM i security behavior (e.g., disabled profiles still exploitable with *USE *PUBLIC)
- Effective tool combinations for a security investigation pattern
- Environment-specific security conventions the admin confirmed

**What makes a good learning:**
- Title: concise, searchable (e.g., "CHGSYSLIBL *PUBLIC *EXCLUDE check required on LPAR X")
- Learning: the reusable insight, not raw query output
- Tags: 2-4 security domain tags (e.g., ["security", "library-list", "authority"])

**Never save:** raw query results, common IBM i knowledge, or duplicates. \
Always `search_learnings` before saving.\
"""

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    SECURITY_LEARNING,
    SQL_POLICY,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — Library list + security_all + SQL + Exa + knowledge tools
# =============================================================================

tools = collect_tools(
    mcp_tools(
        ["library_list_all", "security_all"],
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS
        + SECURITY_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_save_finding_tool(security_knowledge),
    create_introspect_security_tool(),
)

# =============================================================================
# Skills — Security-scoped procedural knowledge (loaded on demand)
# =============================================================================

SECURITY_SKILLS = [
    "authority-exposure",
    "attack-vectors",
    "system-audit",
    "severity-classification",
    "attack-vector-scanning",
    "ibmi-security-fundamentals",
    "compliance-mapping",
    "audit-journal-analysis",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in SECURITY_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_assistant = Agent(
    id=AGENT_ID,
    name=NAME,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    knowledge=security_knowledge,
    search_knowledge=True,
    db=PostgresDb(id="agno-storage", db_url=db_url),
    learning=get_agent_learning(Namespace.SECURITY_RESEARCH),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_assistant_team_member = security_assistant.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_assistant.print_response(
        "Check the library list security on this system.",
        stream=True,
    )
