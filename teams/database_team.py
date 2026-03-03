"""
IBM i Database Team

Coordinates Text2SQL and SQL Services Explorer agents for database queries
and service discovery. Used as a sub-team in the triage router.

Usage:
    from teams.database_team import database_team
"""

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.sysadmin_agent import sysadmin_team_member
from agents.text2sql_agent import text2sql_team_member

database_team = Team(
    name="IBM i Database Team",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Database team that combines SQL translation with SQL service discovery "
        "for comprehensive data access and metadata exploration."
    ),
    instructions=[
        "You coordinate two database specialists: Text2SQL and SQL Services Explorer.",
        "For SQL queries, schema exploration, or data retrieval, delegate to Text2SQL.",
        "For discovering available SQL services, browsing service categories, "
        "finding service examples, or exploring QSYS2/SYSTOOLS metadata, "
        "delegate to the SQL Services Explorer.",
        "For questions that span both (e.g., 'find a service for X and run it'), coordinate both members.",
    ],
    members=[
        text2sql_team_member,
        sysadmin_team_member,
    ],
    markdown=True,
    show_members_responses=True,
)
