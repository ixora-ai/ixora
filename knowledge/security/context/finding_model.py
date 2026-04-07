"""SecurityFinding model — structured output schema for scanner agents.

Defines the canonical finding format used across all security posture
scanners. The model is used in two ways:

1. **Validation** — ``save_finding`` validates fields against this schema
2. **Prompt context** — ``FINDING_MODEL_STR`` is injected into scanner
   instructions so agents produce consistently structured output

The model intentionally avoids being set as ``response_model`` on agents,
since coordinate-mode teams require prose responses for leader synthesis.
Instead, agents reference the schema when calling ``save_finding``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SecurityFinding(BaseModel):
    """A single validated security finding from a scanner agent."""

    id: str = Field(
        description="Unique finding ID: {domain}_{vector}_{seq} "
        "(e.g., authority_trigger_attack_001)"
    )
    domain: str = Field(
        description="Scanner domain that produced this finding: "
        "authority, identity, library_list, system_config, "
        "network, audit_compliance"
    )
    attack_vector: str = Field(
        description="Attack vector ID from the 12 known vectors, "
        "or 'system_config', 'network_exposure', 'audit_gap' "
        "for non-vector findings"
    )
    title: str = Field(description="Short, searchable finding title")
    severity: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"] = Field(
        description="Severity classification per severity-classification skill"
    )
    verdict: Literal["confirmed", "likely", "inconclusive"] = Field(
        description="Confidence level: confirmed = tool returned evidence, "
        "likely = strong indicators but no direct tool, "
        "inconclusive = needs further investigation"
    )
    description: str = Field(
        description="What was found — specific objects, counts, authority levels"
    )
    evidence: str = Field(
        default="",
        description="Raw data supporting the finding: tool name called, "
        "row counts, key object names from results",
    )
    cwe_id: str | None = Field(
        default=None,
        description="CWE classification (e.g., CWE-427 for library list attacks)",
    )
    compliance: list[str] = Field(
        default_factory=list,
        description="Compliance framework references "
        "(e.g., 'CIS 5.4', 'NIST AC-6', 'PCI DSS 7.1')",
    )
    remediation: str = Field(
        default="",
        description="Specific CL/SQL commands to remediate",
    )
    remediation_risk: str = Field(
        default="",
        description="Impact and risk of applying the remediation "
        "(e.g., 'may break applications using *PUBLIC access')",
    )


# Valid domains for the domain field
VALID_DOMAINS = {
    "authority",
    "identity",
    "library_list",
    "system_config",
    "network",
    "audit_compliance",
}

# Extended attack vector IDs (original 12 + scanner-specific)
VALID_FINDING_VECTORS = {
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
    # Non-vector finding types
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


def format_finding_model() -> str:
    """Build a prompt-friendly representation of the SecurityFinding schema."""
    lines = [
        "## SecurityFinding Schema",
        "",
        "When saving findings via `save_finding`, structure each finding with:",
        "",
        "| Field | Required | Description |",
        "|-------|----------|-------------|",
    ]
    for name, field in SecurityFinding.model_fields.items():
        req = "Yes" if field.is_required() else "No"
        desc = field.description or ""
        lines.append(f"| `{name}` | {req} | {desc} |")

    lines.extend(
        [
            "",
            f"**Valid domains**: {', '.join(sorted(VALID_DOMAINS))}",
            "",
            "**Valid attack vectors**: " + ", ".join(sorted(VALID_FINDING_VECTORS)),
            "",
            "**Severity levels**: CRITICAL, HIGH, MEDIUM, LOW, INFO",
            "",
            "**Verdict levels**: confirmed (tool evidence), likely (strong "
            "indicators), inconclusive (needs investigation)",
        ]
    )
    return "\n".join(lines)


FINDING_MODEL_STR: str = format_finding_model()
