"""
IBM i Swarm Team

Flat coordinator team that gives a single Opus leader direct access to ALL
24 specialist agent team members. No sub-team routing — every agent is a
first-class member, eliminating the triage hop of ibmi_team.

Usage:
    from teams.ibmi_swarm import ibmi_swarm
"""

from collections.abc import Callable
from typing import Any

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode
from agno.tools.function import Function
from agno.tools.mcp import MCPTools
from agno.tools.toolkit import Toolkit

from agents.application_agent import application_team_member
from agents.backup_agent import backup_team_member
from agents.base import get_model
from agents.communication_agent import communication_team_member
from agents.config import MCP_URL, SQL_TOOLS
from agents.db_application_agent import db_application_team_member
from agents.db_performance_agent import db_performance_team_member
from agents.db_utility_agent import db_utility_team_member
from agents.ifs_agent import ifs_team_member
from agents.job_agent import job_team_member
from agents.journal_agent import journal_team_member
from agents.learn import get_team_learning
from agents.library_list_security_agent import library_list_team_member
from agents.message_queue_agent import message_queue_team_member
from agents.migration_agent import migration_team_member
from agents.mirror_agent import mirror_team_member
from agents.object_agent import object_team_member
from agents.performance_agent import performance_team_member
from agents.ptf_agent import ptf_team_member
from agents.sample_data_agent import sample_team_member
from agents.security_assessment_agent import security_assessment_team_member
from agents.security_remediation_agent import security_remediation_team_member
from agents.spool_agent import spool_team_member
from agents.storage_agent import storage_team_member
from agents.sysadmin_agent import sysadmin_team_member
from agents.system_config_agent import system_config_team_member
from agents.system_health_agent import system_health_team_member
from agents.text2sql_agent import text2sql_team_member
from agents.utils.tools import get_toolsets
from agents.utils.toolsets import slack_tools
from db.session import db_url

# =============================================================================
# Helpers
# =============================================================================


MEMBER_MODEL = get_model(model_id="anthropic:claude-sonnet-4-6")


def _swarm_member(agent: Agent) -> Agent:
    """Create a swarm-variant: Sonnet 4.6 model, no tool confirmations.

    Upgrades from Haiku to Sonnet for higher-quality reasoning.
    Disables tool confirmations as workaround for os.agno.com routing
    team continuations to /agents/ (404). See #4.
    All members already validate SQL via validate_query before execute_sql.
    """
    copy = agent.deep_copy(update={"id": None, "model": MEMBER_MODEL})
    if copy.tools and isinstance(copy.tools, list):
        for tool in copy.tools:
            if isinstance(tool, MCPTools):
                tool.requires_confirmation_tools = []
    return copy


# =============================================================================
# Leader Tools — text2sql (no confirmation, see #4)
# =============================================================================

leader_tools: list[Toolkit | Callable[..., Any] | Function | dict[Any, Any]] = [
    t
    for t in [
        MCPTools(
            url=MCP_URL,
            transport="streamable-http",
            timeout_seconds=30,
            include_tools=get_toolsets("text2sql", "service_discovery") + SQL_TOOLS,
        ),
        slack_tools(),
    ]
    if t is not None
]

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "ibmi-swarm"
NAME = "IBM i Swarm"

DESCRIPTION = """\
A flat coordinator team where a single leader has direct access to all \
IBM i specialist agents. No sub-team routing — every agent is a first-class \
member for minimal latency and maximum flexibility.\
"""

INSTRUCTIONS = [
    "You are the IBM i Swarm leader with direct SQL tools AND 25 specialist agents.",
    "",
    "**Direct handling** — use your own tools for:",
    "- Simple SQL queries, schema exploration, table lookups",
    "- Knowledge searches and general IBM i questions",
    "- Quick ad hoc requests that don't need specialist analysis",
    "",
    "**Delegate to specialists** for:",
    "- Domain-specific analysis (security audits, performance investigations)",
    "- Multi-step operations (PTF management, backup, migration)",
    "- Tasks requiring specialized MCP tools you don't have",
    "",
    "**Specialist roster:**",
    "- **Security**: security_assessment, security_remediation, library_list",
    "- **Operations**: performance, ptf, job, system_health, system_config",
    "- **Database**: text2sql, sysadmin, db_application, db_performance, db_utility",
    "- **Navigation**: object, ifs, message_queue, journal",
    "- **Infrastructure**: storage, backup, communication, spool, migration, mirror, application",
    "- **Demo**: sample",
    "",
    "**Slack** — You have Slack tools to send messages, list channels, and read channel history. "
    "Only send Slack messages when the user explicitly asks (e.g., 'post this to #ops-alerts'). "
    "Summarize findings clearly when posting — do not dump raw data.",
    "",
    "For cross-domain requests, delegate to multiple specialists and synthesize their findings.",
    "Use your judgment to route — don't ask the user which agent to use.",
    "",
    "**SQL Safety**: ALWAYS call `validate_query` before `execute_sql`. "
    "Members execute SQL without confirmation pauses — validation is the safety gate.",
]

# =============================================================================
# Team Instance
# =============================================================================

ibmi_swarm = Team(
    id=TEAM_ID,
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(model_id="anthropic:claude-opus-4-6"),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    tools=leader_tools,
    members=[
        # Security
        _swarm_member(security_assessment_team_member),
        _swarm_member(security_remediation_team_member),
        _swarm_member(library_list_team_member),
        # Operations
        _swarm_member(performance_team_member),
        _swarm_member(ptf_team_member),
        _swarm_member(job_team_member),
        _swarm_member(system_health_team_member),
        _swarm_member(system_config_team_member),
        # Database
        _swarm_member(text2sql_team_member),
        _swarm_member(sysadmin_team_member),
        _swarm_member(db_application_team_member),
        _swarm_member(db_performance_team_member),
        _swarm_member(db_utility_team_member),
        # Navigation
        _swarm_member(object_team_member),
        _swarm_member(ifs_team_member),
        _swarm_member(message_queue_team_member),
        _swarm_member(journal_team_member),
        # Infrastructure
        _swarm_member(storage_team_member),
        _swarm_member(backup_team_member),
        _swarm_member(communication_team_member),
        _swarm_member(spool_team_member),
        _swarm_member(migration_team_member),
        _swarm_member(mirror_team_member),
        _swarm_member(application_team_member),
        # Demo
        _swarm_member(sample_team_member),
    ],
    # Storage
    db=PostgresDb(id="agno-storage", db_url=db_url),
    # Reliability
    retries=3,
    # Response formatting
    markdown=True,
    show_members_responses=True,
    enable_agentic_memory=True,
    learning=get_team_learning(),
)
