"""SecurityFinding — individual finding model and validation sets.

Field names and types mirror the ``save_finding`` tool interface so
validation stays in sync. Used by all scanner agents and the team
leader's ``SecurityPostureReport``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Validation sets — single source of truth for save_finding + models
# ---------------------------------------------------------------------------

VALID_SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}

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


# ---------------------------------------------------------------------------
# Model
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
