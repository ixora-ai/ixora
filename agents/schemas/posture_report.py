"""SecurityPostureReport — team-level structured output.

Set as ``output_schema`` on the Security Posture Assessment Team. The
leader aggregates ``ScannerReport`` objects from scanners and optionally
a ``RemediationReport`` from the planner into this unified assessment.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agents.schemas.remediation import RemediationReport
from agents.schemas.scanner_report import ScannerReport
from agents.schemas.security_finding import SecurityFinding


class SecurityPostureReport(BaseModel):
    """Structured output for the Security Posture Assessment Team."""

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
    domain_summaries: dict[str, str] = Field(
        default_factory=dict,
        description="Per-scanner domain summary keyed by domain name "
        "(e.g., {'authority': '15 findings, 3 CRITICAL', ...})",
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
