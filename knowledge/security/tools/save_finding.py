"""Save Finding Tool — persists validated security findings to the knowledge base.

Factory function creates a closure-based tool with access to the shared
Knowledge instance. Uses the Knowledge.insert() API to ensure findings are
written to both the vector DB and contents DB, scoped to the calling user so
one user's findings stay out of another user's security searches.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from agno.tools.function import Function

if TYPE_CHECKING:
    from agno.knowledge import Knowledge

logger = logging.getLogger(__name__)

VALID_SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW"}

VALID_ATTACK_VECTOR_IDS = {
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
    # Domains assessed by the security agent beyond the core attack vectors:
    # system baselines, special-authority distribution, audit config, and
    # profile lifecycle. Without these, validated findings in those domains
    # have no truthful vector to persist under.
    "special_authority",
    "system_baseline",
    "password_policy",
    "audit_config",
    "audit_gap",
    "exit_point",
    "network_exposure",
    "inactive_profile",
}


def create_save_finding_tool(knowledge: "Knowledge") -> Function:
    """Create a save_finding tool bound to the given Knowledge instance."""

    def save_finding(
        title: str,
        attack_vector_id: str,
        severity: str,
        description: str,
        affected_objects: str = "",
        remediation: str = "",
        compliance_refs: str = "",
        run_context: Any = None,
    ) -> str:
        """Save a validated security finding to the knowledge base.

        Only use for VALIDATED findings that have been confirmed by actual
        query results from vulnerability tools -- do not save hypothetical
        risks, speculative concerns, or duplicate findings. Call this after
        a vulnerability tool (e.g., list_db_files_exposed_to_trigger_attack)
        has returned concrete evidence, not before or speculatively.

        Args:
            title: Short, searchable title for the finding.
            attack_vector_id: One of the known vector/domain IDs (e.g., 'trigger_attack').
            severity: CRITICAL, HIGH, MEDIUM, or LOW.
            description: Detailed description of the finding.
            affected_objects: Comma-separated list of affected objects/profiles.
            remediation: Suggested remediation steps.
            compliance_refs: Relevant compliance references (CIS, NIST, PCI DSS).

        Returns:
            Confirmation message or error.
        """
        severity = severity.upper().strip()
        if severity not in VALID_SEVERITIES:
            return f"Invalid severity '{severity}'. Must be one of: {', '.join(sorted(VALID_SEVERITIES))}"

        attack_vector_id = attack_vector_id.strip().lower()
        if attack_vector_id not in VALID_ATTACK_VECTOR_IDS:
            return (
                f"Invalid attack_vector_id '{attack_vector_id}'. "
                f"Must be one of: {', '.join(sorted(VALID_ATTACK_VECTOR_IDS))}"
            )

        finding = {
            "type": "security_finding",
            "title": title.strip(),
            "attack_vector_id": attack_vector_id,
            "severity": severity,
            "description": description.strip(),
            "affected_objects": [
                o.strip() for o in affected_objects.split(",") if o.strip()
            ],
            "remediation": remediation.strip(),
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
                user_id=getattr(run_context, "user_id", None),
            )
            logger.info("Saved finding: %s [%s]", title, severity)
            return f"Finding saved: [{severity}] {title}"
        except Exception as e:
            logger.error("Failed to save finding: %s", e)
            return f"Error saving finding: {e}"

    return Function.from_callable(save_finding)
