"""
IBM i Audit & Compliance Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Evaluates audit infrastructure health (QAUDJRN, journal receivers),
PTF currency, SQL obfuscation risks, and compliance framework mapping.
A healthy audit infrastructure is the foundation for detecting all
other security events.

Toolsets:
  - journal_management    (3 tools — journals, receivers, journaled objects)
  - ptf_management        (6 tools — PTF groups, currency, critical updates)
  - CORE_SQL_TOOLS        (execute_sql, validate_query, describe_sql_object)
  - introspect_security    (audit and wrapped_procedures SQL recipes)
  - Exa MCP               (web search)
  - save_finding           (persist to security knowledge base)

Test: uv run python -m agents.security_audit_scanner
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

AGENT_ID = "ibmi-security-audit-scanner"
NAME = system_agent_name("IBM i Audit & Compliance Scanner")

DESCRIPTION = """\
Evaluates IBM i audit infrastructure health and compliance posture: \
audit journal status (QAUDJRN active, receivers attached), audit \
system values (QAUDCTL/QAUDLVL), journal receiver management, PTF \
currency for security groups, and SQL obfuscation detection (wrapped \
procedures). Maps findings to CIS IBM i Benchmark, NIST SP 800-53, \
and PCI DSS. Does NOT handle file authority, user profiles, library \
lists, or network exposure.\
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
        ["journal_management", "ptf_management"],
        include_tools=CORE_SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
    exa_tools(),
    create_introspect_security_tool(),
    create_save_finding_tool(security_knowledge),
)

# =============================================================================
# Skills
# =============================================================================

AUDIT_SKILLS = [
    "audit-compliance",
    "audit-journal-analysis",
    "compliance-mapping",
    "severity-classification",
]

skills = Skills(loaders=[LocalSkills(str(SKILLS_DIR / s)) for s in AUDIT_SKILLS])

# =============================================================================
# Agent Instance
# =============================================================================

security_audit_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_AUDIT_COMPLIANCE),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_audit_scanner_team_member = security_audit_scanner.deep_copy(
    update={
        "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
        "role": DESCRIPTION,
        "id": None,
    }
)

if __name__ == "__main__":
    security_audit_scanner.print_response(
        "Assess audit infrastructure health and PTF currency.",
        stream=True,
    )
