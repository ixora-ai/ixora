"""
Security Posture Assessment Team

Coordinate-mode team for interactive security conversations. Routes
follow-up questions to the right domain scanner and can trigger a full
posture scan via the Security Posture Scan workflow (WorkflowTools).

Members:
  - Authority & Access Scanner     — file/object *PUBLIC, attack vectors
  - User Profile & Identity Scanner — impersonation, privileges
  - Library List Security Scanner   — search path attacks (CWE-427)
  - System Configuration Scanner    — security baselines, policy
  - Network & Exit Point Scanner    — exit programs, services
  - Audit & Compliance Scanner      — QAUDJRN, PTFs, compliance
  - Security Remediation Planner    — CL/SQL remediation commands

Usage:
    from teams.security_posture_team import security_posture_team
"""

from __future__ import annotations

from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode
from agno.tools.workflow import WorkflowTools

from agents.base import _TEAM_DEFAULTS, get_model
from agents.config import system_agent_id, system_agent_name
from agents.security_audit_scanner import security_audit_scanner
from agents.security_authority_scanner import security_authority_scanner
from agents.security_identity_scanner import security_identity_scanner
from agents.security_liblist_scanner import security_liblist_scanner
from agents.security_network_scanner import security_network_scanner
from agents.security_remediation_planner import security_remediation_planner
from agents.security_sysconfig_scanner import security_sysconfig_scanner
from db.session import db_url
from learnings import get_team_learning
from teams.utils import _team_member
from workflows.security_posture_scan import security_posture_scan

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "security-posture-team"
NAME = system_agent_name("Security Posture Assessment Team")

DESCRIPTION = """\
Interactive security team with six domain scanners, a remediation \
planner, and a full posture scan workflow. Routes follow-up \
questions to the right specialist, or runs a comprehensive \
parallel scan across all domains.\
"""

INSTRUCTIONS = [
    "You are the Security Posture Team leader for interactive Q&A.",
    "You route security questions to the right domain specialist.",
    "",
    "## Your Role",
    "",
    "You handle follow-up questions, targeted investigations, and",
    "ad-hoc security queries. You also have a **run_workflow** tool",
    "that runs a full parallel posture scan across all 6 domains.",
    "",
    "## Team Members",
    "",
    "**Authority & Access Scanner** -- *PUBLIC exposure, trigger/rename",
    "attacks, adopted authority, command audit settings",
    "",
    "**User Profile & Identity Scanner** -- impersonation, *ALLOBJ,",
    "limited capabilities, group profiles, inactive accounts",
    "",
    "**Library List Security Scanner** -- search path attacks, CHGSYSLIBL",
    "authority, vulnerable libraries, table creation in system libs",
    "",
    "**System Configuration Scanner** -- QSECURITY, password policy,",
    "audit config, QCRTAUT, session limits, restore security",
    "",
    "**Network & Exit Point Scanner** -- exit programs, HTTP servers,",
    "TCP/IP services, DDM/DRDA, network attributes",
    "",
    "**Audit & Compliance Scanner** -- QAUDJRN, PTF currency,",
    "SQL obfuscation, CIS/NIST/PCI DSS mapping",
    "",
    "**Security Remediation Planner** -- CL/SQL remediation commands",
    "with execution ordering, prerequisites, rollback steps",
    "",
    "## Routing Guidelines",
    "",
    "- **Full posture scan** -- use `run_workflow` for comprehensive",
    "  assessments across all domains (runs 6 scanners in parallel)",
    "- **Domain-specific question** -- delegate to the right scanner",
    "- **Cross-domain question** -- delegate to multiple scanners",
    "- **Remediation request** -- delegate to the Remediation Planner",
    "- **General security question** -- answer directly from your knowledge",
    "",
    "## Response Formatting",
    "",
    "- Never use emojis in markdown headings (h1-h4) or bold section titles",
    "- Status indicators fine inline: checkmarks, warning signs,"
    " Xs for pass/fail/caution",
    "- Responses should be clean, structured, professionally readable",
]

# =============================================================================
# Members — no output_schema (prose for interactive follow-up)
# =============================================================================

_MEMBERS = [
    security_authority_scanner,
    security_identity_scanner,
    security_liblist_scanner,
    security_sysconfig_scanner,
    security_network_scanner,
    security_audit_scanner,
    security_remediation_planner,
]

# =============================================================================
# Team Instance
# =============================================================================

security_posture_team = Team(
    id=system_agent_id(TEAM_ID),
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(model_id="anthropic:claude-opus-4-6"),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    members=[_team_member(m) for m in _MEMBERS],
    tools=[WorkflowTools(workflow=security_posture_scan)],
    db=PostgresDb(id="agno-storage", db_url=db_url),
    enable_agentic_memory=True,
    learning=get_team_learning(),
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
