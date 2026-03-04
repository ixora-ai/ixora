"""
IBM i Security Team

Coordinates Security Assessment, Security Remediation, and Library List Security
agents for comprehensive security analysis. Used as a sub-team in the triage router.

Usage:
    from teams.security_team import security_team
"""

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.library_list_security_agent import library_list_team_member
from agents.security_assessment_agent import security_assessment_team_member
from agents.security_remediation_agent import security_remediation_team_member
from agents.utils.toolsets import slack_tools

security_team = Team(
    name="IBM i Security Team",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    delegate_to_all_members=True,
    description=(
        "Coordinated security team that combines vulnerability assessment, "
        "remediation, and library list security analysis for comprehensive "
        "security evaluations."
    ),
    instructions=[
        "You coordinate three security specialists: Assessment, Remediation, and Library List Security.",
        "For vulnerability scanning and discovery, delegate to the Security Assessment specialist.",
        "For remediation actions (lockdown, audit refresh), delegate to the Security Remediation specialist.",
        "For library list configuration and search path attack questions, "
        "delegate to the Library List Security specialist.",
        "For comprehensive security reviews, delegate to ALL members.",
        "Synthesize findings from all into a unified security assessment.",
        "You have Slack tools to send messages and read channel history. "
        "Only send Slack messages when the user explicitly asks (e.g., 'post findings to #security-alerts'). "
        "Summarize findings by severity when posting — do not dump raw scan results.",
    ],
    tools=[t for t in [slack_tools()] if t is not None],
    members=[
        security_assessment_team_member,
        security_remediation_team_member,
        library_list_team_member,
    ],
    markdown=True,
    show_members_responses=True,
)
