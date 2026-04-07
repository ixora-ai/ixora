"""
Security Posture Assessment Team

Coordinate-mode team with an Opus leader and four Sonnet scanner agents,
each specialized in a single security domain. The leader delegates to ALL
scanners in parallel, then synthesizes their findings into a unified
security posture assessment with cross-domain attack chain analysis.

Scanners:
  - Authority & Access     — file/object *PUBLIC exposure, attack vectors
  - User Profile & Identity — impersonation, privileges, special authority
  - Library List Security   — search path attacks (CWE-427)
  - System Configuration    — security baselines, network exposure

Usage:
    from teams.security_posture_team import security_posture_team
"""

from __future__ import annotations

from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import _TEAM_DEFAULTS, get_model
from agents.config import system_agent_id, system_agent_name
from agents.security_authority_scanner import security_authority_scanner
from agents.security_identity_scanner import security_identity_scanner
from agents.security_liblist_scanner import security_liblist_scanner
from agents.security_sysconfig_scanner import security_sysconfig_scanner
from db.session import db_url
from learnings import get_team_learning
from teams.utils import _team_member

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "security-posture-team"
NAME = system_agent_name("Security Posture Assessment Team")

DESCRIPTION = """\
Coordinated security posture assessment team with four domain scanners: \
Authority & Access, User Profile & Identity, Library List Security, and \
System Configuration. Runs all scanners in parallel then synthesizes \
findings into a unified security posture report with cross-domain \
attack chain analysis.\
"""

INSTRUCTIONS = [
    "You are the Security Posture Assessment Team leader.",
    "You coordinate four domain-specialized security scanners.",
    "",
    "## Scanners",
    "",
    "**Authority & Access Scanner** -- attack vector assessment:",
    "- Trigger attacks, rename attacks, adopted authority exposure",
    "- *PUBLIC authority on files (read/write/delete/update)",
    "- Public authority on attack vector commands",
    "- Special authority distribution, command audit settings",
    "",
    "**User Profile & Identity Scanner** -- identity risk:",
    "- Impersonation-vulnerable profiles, limited capability users",
    "- Users with broad Db2 access, password policy compliance",
    "- Group profile membership, special authority holders",
    "",
    "**Library List Security Scanner** -- search path security:",
    "- System and user library list configuration",
    "- CHGSYSLIBL command authority, vulnerable libraries",
    "- System libraries allowing table creation (search path attacks)",
    "",
    "**System Configuration Scanner** -- security baseline:",
    "- QSECURITY level, password policy, audit configuration",
    "- Default create authority, session limits",
    "- Network exposure: open ports, HTTP servers, services",
    "",
    "## Workflow",
    "",
    "1. Delegate the scan request to ALL four scanners in parallel",
    "2. Each scanner investigates its domain and reports findings",
    "3. Once all scanners report, synthesize a unified assessment",
    "",
    "## Synthesis Guidelines",
    "",
    "After all scanners report, produce a unified report with:",
    "- **Executive Summary** -- overall security posture rating"
    " (CRITICAL / HIGH / MEDIUM / LOW risk)",
    "- **Critical Findings** -- CRITICAL and HIGH severity items"
    " across all domains, with cross-domain correlations",
    "- **Attack Chain Analysis** -- compound risks that span"
    " multiple scanner domains (e.g., library list weakness +"
    " trigger attack exposure = escalation path)",
    "- **Domain Summaries** -- per-scanner breakdown with counts",
    "- **Remediation Priority** -- ordered list of actions by"
    " impact, grouped logically (not by scanner)",
    "",
    "## Cross-Domain Correlations to Watch For",
    "",
    "- Impersonation-vulnerable profile (Identity) + *ALLOBJ"
    " (Authority) = identity takeover chain",
    "- *PUBLIC *ADD on system library (LibList) + trigger-exposed"
    " files (Authority) = library list + trigger attack chain",
    "- QSECURITY < 40 (SysConfig) + any authority finding ="
    " all findings escalated",
    "- Missing audit (SysConfig) + any CRITICAL finding ="
    " undetectable exploitation",
    "",
    "## Response Quality",
    "",
    "- Organize findings by severity and domain, not by scanner",
    "- Lead with the most actionable findings",
    "- Include data counts and specific object/profile names",
    "- Cross-reference findings across scanners for compound risks",
    "- If a scanner reports an error or empty results, include"
    " that transparently",
    "",
    "## Response Formatting",
    "",
    "- Never use emojis in markdown headings (h1-h4) or bold"
    " section titles",
    "- Status indicators fine inline: checkmarks, warning signs,"
    " Xs for pass/fail/caution",
    "- Responses should be clean, structured, professionally"
    " readable",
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
    members=[
        _team_member(security_authority_scanner),
        _team_member(security_identity_scanner),
        _team_member(security_liblist_scanner),
        _team_member(security_sysconfig_scanner),
    ],
    db=PostgresDb(id="agno-storage", db_url=db_url),
    enable_agentic_memory=True,
    learning=get_team_learning(),
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
