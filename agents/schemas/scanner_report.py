"""ScannerReport — structured output from each domain scanner.

Set as ``output_schema`` on scanner team members so the team leader
receives structured data instead of prose.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.schemas.security_finding import SecurityFinding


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
