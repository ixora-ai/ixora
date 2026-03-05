"""
IBM i Navigation Team

Coordinates Object Navigator, IFS Navigator, Message Queue Monitor, and
Journal Inspector agents for comprehensive object/filesystem exploration.
Used as a sub-team in the triage router.

Usage:
    from teams.navigation_team import navigation_team
"""

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.ifs_agent import ifs_team_member
from agents.journal_agent import journal_team_member
from agents.message_queue_agent import message_queue_team_member
from agents.object_agent import object_team_member

navigation_team = Team(
    name="IBM i Navigation Team",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Navigation team that coordinates object browsing, IFS exploration, "
        "message queue monitoring, and journal inspection for comprehensive "
        "system exploration."
    ),
    instructions=[
        "You coordinate four navigation specialists: Object Navigator, IFS Navigator, "
        "Message Queue Monitor, and Journal Inspector.",
        "For library/object exploration, authorities, or locks, delegate to Object Navigator.",
        "For IFS directory browsing, file metadata, or file search, delegate to IFS Navigator.",
        "For message queues, QSYSOPR, or history log, delegate to Message Queue Monitor.",
        "For journal management, receivers, or journaled objects, delegate to Journal Inspector.",
        "For cross-domain requests (e.g., 'find objects and check their journal status'), "
        "coordinate multiple members and synthesize findings.",
    ],
    members=[
        object_team_member,
        ifs_team_member,
        message_queue_team_member,
        journal_team_member,
    ],
    markdown=True,
    show_members_responses=True,
)
