"""Save Finding Tool — persists validated security findings to the knowledge base.

Factory function creates a closure-based tool with access to the shared
Knowledge instance. Uses the Knowledge.insert() API to ensure findings are
written to both the vector DB and contents DB.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from agno.tools.function import Function

from knowledge.security.context.finding_model import (
    VALID_DOMAINS,
    VALID_FINDING_VECTORS,
    VALID_VERDICTS,
)

if TYPE_CHECKING:
    from agno.knowledge import Knowledge

logger = logging.getLogger(__name__)

VALID_SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"}


def create_save_finding_tool(knowledge: "Knowledge") -> Function:
    """Create a save_finding tool bound to the given Knowledge instance."""

    def save_finding(
        title: str,
        attack_vector_id: str,
        severity: str,
        description: str,
        domain: str = "",
        verdict: str = "confirmed",
        affected_objects: str = "",
        evidence: str = "",
        cwe_id: str = "",
        remediation: str = "",
        remediation_risk: str = "",
        compliance_refs: str = "",
    ) -> str:
        """Save a validated security finding to the knowledge base.

        Only use for VALIDATED findings that have been confirmed by actual
        query results from vulnerability tools -- do not save hypothetical
        risks, speculative concerns, or duplicate findings. Call this after
        a vulnerability tool (e.g., list_db_files_exposed_to_trigger_attack)
        has returned concrete evidence, not before or speculatively.

        Args:
            title: Short, searchable title for the finding.
            attack_vector_id: Attack vector or finding type ID
                (e.g., 'trigger_attack', 'system_config', 'network_exposure').
            severity: CRITICAL, HIGH, MEDIUM, LOW, or INFO.
            description: Detailed description of the finding.
            domain: Scanner domain (authority, identity, library_list,
                system_config, network, audit_compliance).
            verdict: Confidence level — confirmed, likely, or inconclusive.
            affected_objects: Comma-separated list of affected objects/profiles.
            evidence: Raw data supporting the finding (tool name, row counts).
            cwe_id: CWE classification (e.g., 'CWE-427').
            remediation: Suggested remediation steps.
            remediation_risk: Impact of applying the remediation.
            compliance_refs: Relevant compliance references (CIS, NIST, PCI DSS).

        Returns:
            Confirmation message or error.
        """
        severity = severity.upper().strip()
        if severity not in VALID_SEVERITIES:
            return (
                f"Invalid severity '{severity}'. "
                f"Must be one of: {', '.join(sorted(VALID_SEVERITIES))}"
            )

        attack_vector_id = attack_vector_id.strip().lower()
        if attack_vector_id not in VALID_FINDING_VECTORS:
            return (
                f"Invalid attack_vector_id '{attack_vector_id}'. "
                f"Must be one of: {', '.join(sorted(VALID_FINDING_VECTORS))}"
            )

        domain = domain.strip().lower()
        if domain and domain not in VALID_DOMAINS:
            return (
                f"Invalid domain '{domain}'. "
                f"Must be one of: {', '.join(sorted(VALID_DOMAINS))}"
            )

        verdict = verdict.strip().lower()
        if verdict not in VALID_VERDICTS:
            return (
                f"Invalid verdict '{verdict}'. "
                f"Must be one of: {', '.join(sorted(VALID_VERDICTS))}"
            )

        finding = {
            "type": "security_finding",
            "title": title.strip(),
            "attack_vector_id": attack_vector_id,
            "severity": severity,
            "domain": domain,
            "verdict": verdict.strip().lower(),
            "description": description.strip(),
            "affected_objects": [
                o.strip() for o in affected_objects.split(",") if o.strip()
            ],
            "evidence": evidence.strip(),
            "cwe_id": cwe_id.strip() or None,
            "remediation": remediation.strip(),
            "remediation_risk": remediation_risk.strip(),
            "compliance_refs": compliance_refs.strip(),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        text = (
            f"[{severity}] {title}\n"
            f"Vector: {attack_vector_id}\n"
            f"Description: {description}\n"
            f"Affected: {affected_objects}\n"
            f"Remediation: {remediation}\n"
            f"Compliance: {compliance_refs}"
        )

        try:
            knowledge.insert(
                name=f"finding:{attack_vector_id}:{title[:50]}",
                text_content=text,
                metadata=finding,
            )
            logger.info("Saved finding: %s [%s]", title, severity)
            return f"Finding saved: [{severity}] {title}"
        except Exception as e:
            logger.error("Failed to save finding: %s", e)
            return f"Error saving finding: {e}"

    return Function.from_callable(save_finding)
