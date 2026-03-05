"""
IBM i Security Team v2

Coordinated 3-agent security team: Researcher → Analyst → Devil's Advocate.
Uses coordinate mode for sequential pipeline with optional re-scan loop.

Usage:
    from teams.security_team import security_team
"""

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.learn import get_team_learning
from agents.security_analyst import security_analyst_team_member
from agents.security_devils_advocate import security_devils_advocate_team_member
from agents.security_researcher import security_researcher_team_member

security_team = Team(
    name="IBM i Security Team v2",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Coordinated security team that performs comprehensive IBM i security "
        "assessments through a researcher → analyst → devil's advocate pipeline "
        "with adversarial review and optional re-scan."
    ),
    instructions=[
        "You coordinate three security specialists in a sequential pipeline.",
        "",
        "## Pipeline",
        "1. **Researcher** scans all 10 attack vectors and saves raw findings",
        "2. **Analyst** interprets findings into severity-rated insights with attack chains",
        "3. **Devil's Advocate** reviews for false positives, coverage gaps, and assumptions",
        "",
        "## Re-scan Protocol",
        "If the Devil's Advocate verdict is RE-SCAN (coverage gaps found):",
        "- Send the Researcher back to scan ONLY the missing vectors",
        "- Then have the Analyst update the assessment",
        "- Maximum 1 re-scan loop to prevent infinite cycles",
        "",
        "## Final Report",
        "After the pipeline completes (including any re-scan), synthesize all outputs",
        "into a final security assessment report that includes:",
        "- Executive summary with security posture rating",
        "- All findings by severity with compliance mapping",
        "- Attack chains detected",
        "- DA review notes and any adjustments made",
        "- Coverage confirmation (all 10 vectors scanned)",
    ],
    members=[
        security_researcher_team_member,
        security_analyst_team_member,
        security_devils_advocate_team_member,
    ],
    learning=get_team_learning(),
    markdown=True,
    show_members_responses=True,
)
