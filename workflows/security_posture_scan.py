"""
Security Posture Scan Workflow

Parallel scanner pipeline: 6 domain scanners run concurrently with
structured ``ScannerReport`` output, results aggregated into a unified
posture assessment, and conditional remediation planning for CRITICAL/HIGH
findings.

Architecture:
  Parallel(6 scanners → ScannerReport each)
    → Aggregate → SecurityPostureReport
    → Condition(CRITICAL/HIGH?) → Remediation Planner (prose)
    → Final Report (consolidated markdown)

Scanners use ``use_json_mode=True`` so the schema is injected into the
system prompt instead of Anthropic's native ``output_format``. This avoids
strict tool validation which caps tools at 20 and rejects ``minimum``/
``maximum`` in JSON Schema (present in some MCP tools).

For interactive follow-up questions, use the Security Posture Team instead.

Usage:
    from workflows.security_posture_scan import security_posture_scan
"""

from __future__ import annotations

from agno.agent import Agent
from agno.workflow import Condition, Parallel, Step, StepInput, Workflow

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID, system_agent_id, system_agent_name
from agents.schemas.posture_report import SecurityPostureReport
from agents.schemas.scanner_report import ScannerReport
from agents.security_audit_scanner import security_audit_scanner
from agents.security_authority_scanner import security_authority_scanner
from agents.security_identity_scanner import security_identity_scanner
from agents.security_liblist_scanner import security_liblist_scanner
from agents.security_network_scanner import security_network_scanner
from agents.security_remediation_planner import security_remediation_planner
from agents.security_sysconfig_scanner import security_sysconfig_scanner
from agents.utils.copy import derive_agent

WORKFLOW_ID = "security-posture-scan"


# =============================================================================
# Scanner step factory
# =============================================================================

_SCANNER_PROMPTS: dict[str, str] = {
    "authority": (
        "Run a full authority and access vulnerability scan. Check ALL vectors:\n"
        "1. *PUBLIC authority on database files (read, write, delete, update)\n"
        "2. Trigger attack surfaces (ADDPFTRG exposure)\n"
        "3. Rename attack surfaces\n"
        "4. Adopted authority programs with *PUBLIC access\n"
        "5. *PUBLIC authority on attack vector commands\n"
        "6. Command audit settings on security-sensitive commands\n"
        "Report all findings with severity, affected objects, and evidence."
    ),
    "identity": (
        "Run a full user profile and identity risk assessment. Check ALL areas:\n"
        "1. Profiles vulnerable to impersonation\n"
        "2. Users with limited capabilities and their allowed commands\n"
        "3. Users who can see all Db2 data (*ALLOBJ or broad grants)\n"
        "4. Default/unchanged passwords, inactive privileged accounts\n"
        "5. Group profile membership and service accounts\n"
        "Report all findings with severity, affected profiles, and evidence."
    ),
    "liblist": (
        "Run a full library list security analysis. Check ALL areas:\n"
        "1. System and user library list configuration\n"
        "2. CHGSYSLIBL command authority\n"
        "3. Vulnerable libraries with excessive *PUBLIC authority\n"
        "4. System libraries allowing table creation (search path attacks)\n"
        "Report all findings with severity, affected libraries, and evidence."
    ),
    "sysconfig": (
        "Run a full system security configuration baseline check. Check ALL areas:\n"
        "1. QSECURITY level\n"
        "2. Password policy (QPWDxxx values)\n"
        "3. Audit configuration (QAUDCTL, QAUDLVL)\n"
        "4. Default create authority (QCRTAUT)\n"
        "5. Object restore security (QVFYOBJRST, QFRCCVNRST)\n"
        "6. Session limits and SSL/TLS configuration\n"
        "Report all findings with severity, current values, and evidence."
    ),
    "network": (
        "Run a full network and exit point security assessment. Check ALL areas:\n"
        "1. Exit point coverage (FTP, ODBC, DDM, REXEC, SIGNON)\n"
        "2. Exit programs registered vs missing\n"
        "3. Active HTTP servers and their configurations\n"
        "4. TCP/IP services and open connections\n"
        "5. DDM/DRDA access controls and network attributes\n"
        "Report all findings with severity, affected services, and evidence."
    ),
    "audit": (
        "Run a full audit and compliance assessment. Check ALL areas:\n"
        "1. QAUDJRN status and journal receiver management\n"
        "2. Audit system values (QAUDCTL, QAUDLVL, QAUDENDACN)\n"
        "3. PTF currency for security-related PTF groups\n"
        "4. SQL obfuscation detection (wrapped procedures)\n"
        "5. CIS IBM i Benchmark, NIST SP 800-53, PCI DSS mapping\n"
        "Report all findings with severity, compliance gaps, and evidence."
    ),
}

_SCANNERS = [
    (security_authority_scanner, _SCANNER_PROMPTS["authority"]),
    (security_identity_scanner, _SCANNER_PROMPTS["identity"]),
    (security_liblist_scanner, _SCANNER_PROMPTS["liblist"]),
    (security_sysconfig_scanner, _SCANNER_PROMPTS["sysconfig"]),
    (security_network_scanner, _SCANNER_PROMPTS["network"]),
    (security_audit_scanner, _SCANNER_PROMPTS["audit"]),
]


def _make_scanner_step(agent: Agent, default_prompt: str) -> Step:
    """Build a workflow Step that runs a scanner with ScannerReport output.

    Sets ``output_schema`` and ``use_json_mode`` on the deep-copied agent
    so ``Step`` (which calls ``agent.run()``) picks them up automatically.
    The default prompt is baked into the agent's instructions so the
    scanner knows what to do even if the workflow input is generic.
    """
    scan_agent = derive_agent(agent, update={"use_json_mode": True})
    scan_agent.output_schema = ScannerReport
    # Prepend the scan directive to the agent's existing instructions
    scan_agent.instructions = [default_prompt] + (
        scan_agent.instructions if isinstance(scan_agent.instructions, list) else []
    )
    return Step(name=agent.name or "Scanner", agent=scan_agent)


scanner_steps = [_make_scanner_step(a, p) for a, p in _SCANNERS]


# =============================================================================
# Aggregation step — synthesize 6 ScannerReports into a posture assessment
# =============================================================================

CORRELATION_RULES = """\
## Cross-Domain Correlations to Detect

- Impersonation-vulnerable profile (Identity) + *ALLOBJ (Authority) = identity takeover chain
- *PUBLIC *ADD on system library (LibList) + trigger-exposed files (Authority) = library list + trigger attack chain
- QSECURITY < 40 (SysConfig) + any authority finding = all findings escalated
- Missing audit (Audit) + any CRITICAL finding = undetectable exploitation
- Unprotected FTP/DDM exit points (Network) + impersonation (Identity) = remote compromise chain
- Outdated security PTFs (Audit) + known attack vectors (Authority) = unpatched vulnerability exposure\
"""

aggregator_agent = Agent(
    name="Posture Report Aggregator",
    description="Synthesizes parallel scanner results into a unified security posture assessment.",
    instructions=(
        "You are a security posture aggregator. You receive structured scan "
        "results from 6 domain-specialized scanners and produce a unified "
        "security posture assessment.\n\n"
        "## Your Task\n\n"
        "1. Parse each scanner's findings\n"
        "2. Categorize all findings by severity (CRITICAL → LOW)\n"
        "3. Detect cross-domain attack chains\n"
        "4. Rate the overall security posture\n"
        "5. Produce a clear executive summary\n\n"
        f"{CORRELATION_RULES}\n\n"
        "## Quality Standards\n\n"
        "- Organize by severity, not by scanner domain\n"
        "- Lead with the most actionable findings\n"
        "- Include specific object names, counts, and authority levels\n"
        "- Flag compound risks that span multiple domains\n"
        "- If a scanner errored or returned empty, note it transparently"
    ),
    model=get_model(model_id=DEFAULT_MODEL_ID),
    use_json_mode=True,
    output_schema=SecurityPostureReport,
    markdown=True,
)


# =============================================================================
# Condition — check if remediation is needed
# =============================================================================


def has_critical_or_high(step_input: StepInput) -> bool:
    """Check if the aggregated report contains CRITICAL or HIGH findings."""
    content = step_input.previous_step_content or ""
    if isinstance(content, str):
        upper = content.upper()
        return '"CRITICAL"' in upper or '"HIGH"' in upper
    return False


# =============================================================================
# Remediation step — prose output (CL/SQL commands for human review)
# =============================================================================

remediation_agent = derive_agent(security_remediation_planner)

# =============================================================================
# Final report synthesis
# =============================================================================

report_agent = Agent(
    name="Security Report Synthesizer",
    description="Produces the final consolidated security posture report.",
    instructions=(
        "You produce the final security posture report by consolidating all "
        "previous workflow outputs: scanner findings, posture assessment, and "
        "remediation commands (if generated).\n\n"
        "## Report Structure\n\n"
        "1. **Executive Summary** -- overall posture rating (CRITICAL/HIGH/"
        "MEDIUM/LOW), one-paragraph overview\n"
        "2. **Critical & High Findings** -- most urgent items with specific "
        "objects, authority levels, and compliance references\n"
        "3. **Attack Chain Analysis** -- compound risks spanning multiple "
        "domains\n"
        "4. **Domain Summaries** -- per-scanner breakdown with counts\n"
        "5. **Remediation Plan** -- if remediation was generated, include "
        "the specific CL/SQL commands with execution order, prerequisites, "
        "and rollback steps\n"
        "6. **Coverage Summary** -- which checks passed, which failed or "
        "returned errors\n\n"
        "## Quality Standards\n\n"
        "- Lead with the most actionable findings\n"
        "- Include specific object names, counts, authority levels\n"
        "- Never use emojis in headings\n"
        "- Clean, structured, professionally readable markdown"
    ),
    model=get_model(model_id=DEFAULT_MODEL_ID),
    markdown=True,
)

# =============================================================================
# Workflow
# =============================================================================

security_posture_scan = Workflow(
    id=system_agent_id(WORKFLOW_ID),
    name=system_agent_name("Security Posture Scan"),
    description=(
        "Parallel security posture scan: 6 domain scanners run concurrently, "
        "results aggregated into a unified posture assessment with severity "
        "ratings, attack chain detection, and conditional remediation planning."
    ),
    steps=[
        Parallel(*scanner_steps, name="Parallel Security Scan"),
        Step(name="Aggregate Posture Report", agent=aggregator_agent),
        Condition(
            name="Remediation Check",
            evaluator=has_critical_or_high,
            steps=[Step(name="Remediation Planning", agent=remediation_agent)],
        ),
        Step(name="Final Report", agent=report_agent),
    ],
)
