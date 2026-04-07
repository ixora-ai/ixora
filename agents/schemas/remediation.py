"""Remediation models — structured output from the Remediation Planner.

Set as ``output_schema`` on the remediation planner team member.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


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
