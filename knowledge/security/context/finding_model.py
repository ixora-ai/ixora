"""SecurityFinding and SecurityPostureReport models.

Two complementary models for the security posture assessment pipeline:

1. **SecurityFinding** — schema for individual findings persisted via
   ``save_finding``. Field names and types match the tool's parameters
   so validation stays in sync.

2. **SecurityPostureReport** — structured output schema for the Security
   Posture Assessment Team. Set as ``output_schema`` on the Team so the
   leader returns a validated Pydantic object after synthesizing scanner
   results.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Individual finding (mirrors save_finding tool interface)
# ---------------------------------------------------------------------------


class SecurityFinding(BaseModel):
    """A single validated security finding from a scanner agent."""

    domain: str = Field(
        default="",
        description="Scanner domain: authority, identity, library_list, "
        "system_config, network, audit_compliance",
    )
    attack_vector: str = Field(
        description="Attack vector or finding type ID "
        "(e.g., 'trigger_attack', 'system_config', 'network_exposure')"
    )
    title: str = Field(description="Short, searchable finding title")
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"] = Field(
        description="Severity classification"
    )
    verdict: Literal["confirmed", "likely", "inconclusive"] = Field(
        default="confirmed",
        description="Confidence: confirmed = tool evidence, "
        "likely = strong indicators, inconclusive = needs investigation",
    )
    description: str = Field(
        description="What was found — objects, counts, authority levels"
    )
    affected_objects: str = Field(
        default="",
        description="Comma-separated affected objects or profiles",
    )
    evidence: str = Field(
        default="",
        description="Tool name called, row counts, key object names",
    )
    cwe_id: str | None = Field(
        default=None,
        description="CWE classification (e.g., CWE-427)",
    )
    compliance_refs: str = Field(
        default="",
        description="Compliance references (e.g., 'CIS 5.4, NIST AC-6')",
    )
    remediation: str = Field(
        default="",
        description="Specific CL/SQL commands to remediate",
    )
    remediation_risk: str = Field(
        default="",
        description="Impact of applying the remediation",
    )


# ---------------------------------------------------------------------------
# Scanner structured output (each scanner returns this to the leader)
# ---------------------------------------------------------------------------


class ScannerReport(BaseModel):
    """Structured output from a domain scanner agent.

    Each scanner returns this to the team leader so the leader can
    aggregate findings programmatically instead of parsing prose.
    """

    domain: str = Field(
        description="Scanner domain: authority, identity, library_list, "
        "system_config, network, audit_compliance"
    )
    findings: list[SecurityFinding] = Field(
        default_factory=list,
        description="All findings discovered during the scan",
    )
    summary: str = Field(description="Brief narrative summary of scan results")
    checks_performed: int = Field(
        default=0, description="Number of checks/tools executed"
    )
    checks_failed: int = Field(
        default=0,
        description="Number of checks that errored or returned no data",
    )


# ---------------------------------------------------------------------------
# Remediation planner structured output
# ---------------------------------------------------------------------------


class RemediationCommand(BaseModel):
    """A single remediation action with rollback."""

    finding_title: str = Field(description="Finding this remediates")
    command: str = Field(description="CL or SQL command to execute")
    command_type: Literal["CL", "SQL"] = Field(description="Command language type")
    phase: int = Field(
        default=1,
        description="Execution phase (1 = no deps, 2 = depends on phase 1)",
    )
    prerequisite: str = Field(
        default="", description="Required authority or system state"
    )
    rollback: str = Field(default="", description="Command to reverse this change")
    impact: str = Field(
        default="",
        description="Applications or users affected by this change",
    )


class RemediationReport(BaseModel):
    """Structured output from the Remediation Planner agent."""

    commands: list[RemediationCommand] = Field(
        default_factory=list,
        description="Ordered remediation commands grouped by phase",
    )
    summary: str = Field(description="Overview of the remediation plan")
    disclaimer: str = Field(
        default="PREVIEW ONLY — requires administrator review and approval",
        description="Mandatory disclaimer for all remediation plans",
    )


# ---------------------------------------------------------------------------
# Team structured output (leader synthesizes scanners into this)
# ---------------------------------------------------------------------------


class SecurityPostureReport(BaseModel):
    """Structured output for the Security Posture Assessment Team.

    The leader aggregates ``ScannerReport`` objects from each scanner
    and optionally a ``RemediationReport`` from the planner into this
    unified posture assessment.
    """

    posture_rating: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"] = Field(
        description="Overall security posture risk level"
    )
    executive_summary: str = Field(
        description="One-paragraph overview of the security posture"
    )
    critical_findings: list[SecurityFinding] = Field(
        default_factory=list,
        description="CRITICAL severity findings across all domains",
    )
    high_findings: list[SecurityFinding] = Field(
        default_factory=list,
        description="HIGH severity findings across all domains",
    )
    medium_findings: list[SecurityFinding] = Field(
        default_factory=list,
        description="MEDIUM severity findings",
    )
    low_findings: list[SecurityFinding] = Field(
        default_factory=list,
        description="LOW/INFO findings",
    )
    attack_chains: list[str] = Field(
        default_factory=list,
        description="Cross-domain compound risk descriptions",
    )
    remediation_plan: RemediationReport | None = Field(
        default=None,
        description="Structured remediation plan "
        "(populated when CRITICAL/HIGH findings exist)",
    )
    scanner_reports: list[ScannerReport] = Field(
        default_factory=list,
        description="Raw reports from each scanner for traceability",
    )
    scanners_failed: list[str] = Field(
        default_factory=list,
        description="Names of scanners that failed or returned errors",
    )


# ---------------------------------------------------------------------------
# Validation sets (used by save_finding tool)
# ---------------------------------------------------------------------------

VALID_DOMAINS = {
    "authority",
    "identity",
    "library_list",
    "system_config",
    "network",
    "audit_compliance",
}

VALID_FINDING_VECTORS = {
    # Original 12 attack vectors
    "trigger_attack",
    "rename_attack",
    "library_list_attack",
    "adopted_authority",
    "impersonation",
    "public_read",
    "public_write",
    "public_delete",
    "public_update",
    "command_authority",
    "limited_capabilities",
    "sql_injection",
    # Scanner-specific finding types
    "system_config",
    "password_policy",
    "audit_config",
    "network_exposure",
    "exit_point",
    "audit_gap",
    "ptf_currency",
    "inactive_profile",
    "service_account",
    "group_profile",
}

VALID_VERDICTS = {"confirmed", "likely", "inconclusive"}
