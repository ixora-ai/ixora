"""
Security Posture Assessment Team

Coordinate-mode team with an Opus leader and six Sonnet scanner agents
plus a Remediation Planner. The leader delegates to ALL scanners in
parallel, synthesizes findings into a unified posture assessment, and
conditionally routes to the Remediation Planner for CRITICAL/HIGH findings.

Scanners (Phase 1 — parallel):
  - Authority & Access     — file/object *PUBLIC exposure, attack vectors
  - User Profile & Identity — impersonation, privileges, special authority
  - Library List Security   — search path attacks (CWE-427)
  - System Configuration    — security baselines, password/audit policy
  - Network & Exit Points   — exit programs, services, connections
  - Audit & Compliance      — QAUDJRN, PTF currency, SQL obfuscation

Remediation (Phase 3 — conditional):
  - Remediation Planner    — CL/SQL commands for CRITICAL/HIGH findings

Usage:
    from teams.security_posture_team import security_posture_team
"""

from __future__ import annotations

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode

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
from knowledge.security.context.finding_model import (
    RemediationReport,
    ScannerReport,
    SecurityPostureReport,
)
from learnings import get_team_learning
from teams.utils import _team_member

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "security-posture-team"
NAME = system_agent_name("Security Posture Assessment Team")

DESCRIPTION = """\
Coordinated security posture assessment team with six domain scanners \
and a remediation planner: Authority & Access, User Profile & Identity, \
Library List Security, System Configuration, Network & Exit Points, and \
Audit & Compliance. Runs all scanners in parallel, synthesizes findings \
into a unified posture report, and conditionally generates remediation \
plans for CRITICAL/HIGH findings.\
"""

INSTRUCTIONS = [
    "You are the Security Posture Assessment Team leader.",
    "You coordinate six domain-specialized security scanners and a",
    "remediation planner.",
    "",
    "## Scanners (Phase 1 -- parallel)",
    "",
    "**Authority & Access Scanner** -- attack vector assessment:",
    "- Trigger attacks, rename attacks, adopted authority exposure",
    "- *PUBLIC authority on files (read/write/delete/update)",
    "- Public authority on attack vector commands",
    "- Special authority distribution, command audit settings",
    "",
    "**User Profile & Identity Scanner** -- identity risk:",
    "- Impersonation-vulnerable profiles, limited capability users",
    "- Users with broad Db2 access, default/unchanged passwords",
    "- Group profile membership, inactive privileged accounts",
    "",
    "**Library List Security Scanner** -- search path security:",
    "- System and user library list configuration",
    "- CHGSYSLIBL command authority, vulnerable libraries",
    "- System libraries allowing table creation (search path attacks)",
    "",
    "**System Configuration Scanner** -- security baseline:",
    "- QSECURITY level, password policy, audit configuration",
    "- Default create authority, session limits",
    "- SSL/TLS configuration, object restore security",
    "",
    "**Network & Exit Point Scanner** -- network exposure:",
    "- Exit point and exit program coverage (FTP, ODBC, DDM, REXEC)",
    "- Active HTTP servers and TCP/IP services",
    "- Open connections, DDM access, network attributes",
    "",
    "**Audit & Compliance Scanner** -- audit infrastructure:",
    "- QAUDJRN status, journal receiver management",
    "- PTF currency for security group PTFs",
    "- SQL obfuscation detection (wrapped procedures)",
    "- CIS IBM i / NIST / PCI DSS compliance mapping",
    "",
    "## Remediation Planner (Phase 3 -- conditional)",
    "",
    "**Security Remediation Planner** -- actionable fix plans:",
    "- Specific CL/SQL commands for CRITICAL and HIGH findings",
    "- Execution ordering, prerequisites, rollback steps",
    "- Only invoke AFTER synthesis when CRITICAL or HIGH findings exist",
    "",
    "## Workflow",
    "",
    "1. Delegate the scan request to ALL SIX scanners in parallel",
    "2. Each scanner investigates its domain and reports findings",
    "3. Once all scanners report, synthesize a unified assessment",
    "4. If CRITICAL or HIGH findings exist, delegate to the Remediation",
    "   Planner with the synthesized findings for remediation planning",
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
    "- **Remediation Plan** -- if Remediation Planner was invoked,"
    " include its output with the specific commands and ordering",
    "",
    "## Cross-Domain Correlations to Watch For",
    "",
    "- Impersonation-vulnerable profile (Identity) + *ALLOBJ"
    " (Authority) = identity takeover chain",
    "- *PUBLIC *ADD on system library (LibList) + trigger-exposed"
    " files (Authority) = library list + trigger attack chain",
    "- QSECURITY < 40 (SysConfig) + any authority finding = all findings escalated",
    "- Missing audit (Audit) + any CRITICAL finding = undetectable exploitation",
    "- Unprotected FTP/DDM exit points (Network) + impersonation"
    " (Identity) = remote compromise chain",
    "- Outdated security PTFs (Audit) + known attack vectors"
    " (Authority) = unpatched vulnerability exposure",
    "",
    "## Response Quality",
    "",
    "- Organize findings by severity and domain, not by scanner",
    "- Lead with the most actionable findings",
    "- Include data counts and specific object/profile names",
    "- Cross-reference findings across scanners for compound risks",
    "- If a scanner reports an error or empty results, include that transparently",
    "",
    "## Response Formatting",
    "",
    "- Never use emojis in markdown headings (h1-h4) or bold section titles",
    "- Status indicators fine inline: checkmarks, warning signs,"
    " Xs for pass/fail/caution",
    "- Responses should be clean, structured, professionally readable",
]

# =============================================================================
# Member Construction — scanners get ScannerReport, planner gets RemediationReport
# =============================================================================

_SCANNERS = [
    security_authority_scanner,
    security_identity_scanner,
    security_liblist_scanner,
    security_sysconfig_scanner,
    security_network_scanner,
    security_audit_scanner,
]


def _scanner_member(agent: Agent) -> Agent:
    """Team member with structured ScannerReport output."""
    member = _team_member(agent)
    member.output_schema = ScannerReport
    return member


def _planner_member(agent: Agent) -> Agent:
    """Team member with structured RemediationReport output."""
    member = _team_member(agent)
    member.output_schema = RemediationReport
    return member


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
        *[_scanner_member(s) for s in _SCANNERS],
        _planner_member(security_remediation_planner),
    ],
    db=PostgresDb(id="agno-storage", db_url=db_url),
    enable_agentic_memory=True,
    learning=get_team_learning(),
    output_schema=SecurityPostureReport,
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
