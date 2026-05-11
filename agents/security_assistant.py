"""
IBM i Security Assistant

Conversational security agent for interactive investigation of IBM i security
posture. Focuses on library list security, user profile impersonation risks,
and system security baselines through natural language.

Combines tools from multiple sources:
  - library_list_all   (8 tools — config + security analysis)
  - security_all       (17 tools — vulnerability assessment + audit + remediation)
  - CORE_SQL_TOOLS     (built-in: execute_sql, validate_query, describe_sql_object)
  - introspect_security (pre-built SQL recipes for system value + attack surface inspection)
  - save_finding        (persist findings to security knowledge base)
  - Web research        (query_web — Parallel.ai via WebContextProvider)

Test: uv run python -m agents.security_assistant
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
from knowledge.security.knowledge_base import security_knowledge
from knowledge.security.tools import (
    create_introspect_security_tool,
    create_save_finding_tool,
)
from learning import get_learning

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-assistant"
NAME = system_agent_name("IBM i Security Agent")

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
# Tools — Library list + security_all + SQL + Parallel.ai web + knowledge tools
# =============================================================================

tools = collect_tools(
    ixora_tools(
        ["library_list_all", "security_all"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS
        + SECURITY_CONFIRMATION_TOOLS,
    ),
    *web_tools(),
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
    "audit-journal-analysis",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / skill_name)) for skill_name in SECURITY_SKILLS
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

security_assistant = Agent(
    id=system_agent_id(AGENT_ID),
    name=NAME,
    model=agent_model,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=tools,
    skills=skills,
    knowledge=security_knowledge,
    search_knowledge=True,
    db=agent_db,
    learning=learning,
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant (deep copy, lighter model)
# =============================================================================

security_assistant_team_member = security_assistant.deep_copy(
    update={
        "model": team_model,
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_assistant.print_response(
        "Check the library list security on this system.",
        stream=True,
    )
