"""
IBM i Operations Team

Coordinates Performance, PTF, Job Management, and System Health agents
for operational tasks. Used as a sub-team in the triage router.

Usage:
    from teams.operations_team import operations_team
"""

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.job_agent import job_team_member
from agents.performance_agent import performance_team_member
from agents.ptf_agent import ptf_team_member
from agents.system_health_agent import system_health_team_member

operations_team = Team(
    name="IBM i Operations Team",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Coordinated operations team covering performance monitoring, job management, "
        "PTF maintenance, and system health assessment."
    ),
    instructions=[
        "You coordinate four operations specialists: Performance, Job Management, PTF, and System Health.",
        "For 'how is my system' questions, delegate to System Health AND Performance.",
        "For job-related questions (stuck jobs, CPU hogs, queues), delegate to Job Management.",
        "For PTF questions (currency, updates, patches), delegate to PTF Management.",
        "For performance analysis (CPU, memory, I/O), delegate to Performance.",
        "For broad system checks, coordinate multiple members and synthesize findings.",
    ],
    members=[
        performance_team_member,
        ptf_team_member,
        job_team_member,
        system_health_team_member,
    ],
    markdown=True,
    show_members_responses=True,
)
