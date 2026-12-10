"""
IBM i Security Assistant

Conversational security agent for interactive investigation of IBM i security
posture. Focuses on library list security, user profile impersonation risks,
and system security baselines through natural language.

Combines tools from multiple sources:
  - library_list_all   (8 tools — config + security analysis)
  - security_all       (17 tools — vulnerability assessment + audit +
                        remediation command generation; the write tools that
                        apply changes are refused by run_tool and run through
                        run_write_tool, which asks the user to confirm)
  - toolkit SQL surface (validate_and_run_sql, validate_sql, describe)
  - introspect_security (pre-built SQL recipes for system value + attack surface inspection)
  - save_finding        (persist findings to security knowledge base)
  - Web research        (query_web — Parallel.ai via WebContextProvider)

This module defines the built-in IBM i team's member (``teams/ibmi_team.py``),
which runs on the connection of the applied catalog agent ``ibmi-agent``. The
standalone agent is the catalog manifest ``catalog/ibmi-security-agent``, which an admin
applies; the agent object here is not registered and exists to be copied.

Test: uv run python -m agents.ibmi_security_agent
"""

from agno.agent import Agent
from agno.skills import LocalSkills, Skills

from agents.base import _AGENT_DEFAULTS, agent_db, get_model
from agents.config import (
    SKILLS_DIR,
    system_agent_id,
    system_agent_name,
)
from agents.utils.common import (
    DOMAIN_RULES,
    FORMATTING,
    GUARDRAILS,
    LEARNING,
    SQL_POLICY,
    TOOL_CATALOG,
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
from runtime.agents import team_member_of

# =============================================================================
# Agent Configuration
# =============================================================================

AGENT_ID = "ibmi-security-agent"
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
# Instructions
# =============================================================================

INSTRUCTIONS = build_instructions(
    GUARDRAILS,
    DOMAIN_RULES,
    SQL_POLICY,
    TOOL_CATALOG,
    LEARNING,
    FORMATTING,
    WEB,
    agent_id=AGENT_ID,
)

# =============================================================================
# Tools — Library list + security_all + SQL + Parallel.ai web + knowledge tools
# =============================================================================

tools = collect_tools(
    # Its skills propose changes (CHG*, GRTOBJAUT, ...) that run_cl runs
    # once the user confirms.
    ixora_tools(["library_list_all", "security_all"], cl_read_only=False),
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
agent_model = get_model(agent_id=AGENT_ID)
team_model = get_model(agent_id=AGENT_ID, team=True)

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
# Team Member Variant (deep copy — inherits the base model unless overridden)
# =============================================================================

security_assistant_team_member = team_member_of(
    security_assistant.deep_copy(
        update={
            "model": team_model,
            "role": DESCRIPTION,
            "id": None,
        }
    ),
    security_assistant.id,  # type: ignore[arg-type]
)

if __name__ == "__main__":
    security_assistant.print_response(
        "Check the library list security on this system.",
        stream=True,
    )
