"""
IBM i Security Configuration Scanner

Domain-specialized scanner for the Security Posture Assessment Team.
Evaluates the system's security baseline: security level, password
policy, audit configuration, session controls, and network exposure.
Baseline findings affect the severity of all other scanner results.

Toolsets:
  - performance              (11 tools — includes system_values)
  - communication_services   (8 tools — network exposure)
  - CORE_SQL_TOOLS           (execute_sql, validate_query, describe_sql_object)
  - introspect_security       (pre-built SQL recipes for security baselines)
  - Exa MCP                  (web search)
  - save_finding              (persist to security knowledge base)

Test: uv run python -m agents.security_sysconfig_scanner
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

AGENT_ID = "ibmi-security-sysconfig-scanner"
NAME = system_agent_name("IBM i Security Configuration Scanner")

DESCRIPTION = """\
Evaluates IBM i security configuration baselines: security level \
(QSECURITY), password policy (QPWDxxx), audit configuration \
(QAUDCTL/QAUDLVL), default create authority (QCRTAUT), session \
controls, and network exposure (HTTP servers, TCP/IP services, open \
connections). Baseline weaknesses escalate the severity of all other \
security findings. Does NOT handle file authority, user profiles, or \
library lists.\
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
        ["performance", "communication_services"],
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

SYSCONFIG_SKILLS = [
    "system-audit",
    "compliance-mapping",
    "ibmi-security-fundamentals",
]

skills = Skills(
    loaders=[
        LocalSkills(str(SKILLS_DIR / s)) for s in SYSCONFIG_SKILLS
    ]
)

# =============================================================================
# Agent Instance
# =============================================================================

security_sysconfig_scanner = Agent(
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
    learning=get_agent_learning(Namespace.SECURITY_SYSCONFIG),
    **_AGENT_DEFAULTS,
)

# =============================================================================
# Team Member Variant
# =============================================================================

security_sysconfig_scanner_team_member = (
    security_sysconfig_scanner.deep_copy(
        update={
            "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
            "role": DESCRIPTION,
            "id": None,
        }
    )
)

if __name__ == "__main__":
    security_sysconfig_scanner.print_response(
        "Assess the security configuration baseline and network exposure.",
        stream=True,
    )
