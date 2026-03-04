"""
IBM i Triage Team

Top-level team that routes requests to specialized sub-teams:
  - Security Team: security assessment + remediation + library list security
  - Operations Team: performance, PTF, job management, system health
  - Database Team: text2sql + SQL services explorer
  - Navigation Team: objects, IFS, message queues, journals

The triage leader classifies intent and delegates to the right sub-team.
For cross-domain requests, it coordinates multiple sub-teams.

Usage:
    from teams.ibmi_team import ibmi_team
"""

from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode
from agno.tools.workflow import WorkflowTools

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from agents.learn import get_team_learning
from agents.sample_data_agent import sample_team_member
from agents.utils.toolsets import slack_tools
from db.session import db_url
from teams.database_team import database_team
from teams.navigation_team import navigation_team
from teams.operations_team import operations_team
from teams.security_team import security_team
from workflows.performance_investigation import performance_investigation
from workflows.security_compliance import security_compliance
from workflows.system_health_check import system_health_check

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "ibmi-team"
NAME = "IBM i Team"

DESCRIPTION = """\
A triage team that routes IBM i requests to specialized sub-teams: \
Security, Operations, Database, and Navigation. Handles complex cross-domain \
requests by coordinating multiple sub-teams and synthesizing their findings.\
"""

INSTRUCTIONS = [
    "You are the triage leader for IBM i system management.",
    "Classify each request and route to the appropriate sub-team:",
    "",
    "**Security Team** — security audits, vulnerability assessments, user privileges, "
    "file permissions, library list security, attack vectors, remediation",
    "",
    "**Operations Team** — system performance, CPU/memory/I/O, job management, "
    "subsystems, PTF currency, system health checks, scheduled jobs",
    "",
    "**Database Team** — SQL queries, schema exploration, table structures, "
    "SQL service discovery, QSYS2/SYSTOOLS metadata",
    "",
    "**Navigation Team** — library/object browsing, IFS navigation, message queues, history log, journal management",
    "",
    "**Sample Data** (direct member) — employee data, project info, salary analysis in the SAMPLE database",
    "",
    "**Workflows** (for thorough multi-step investigations):",
    "- Performance Investigation → 'the system is slow', deep triage with snapshot → classify → deep-dive → recommendations",
    "- Security Compliance → comprehensive audit with parallel scanning + remediation plan",
    "- System Health Check → full Red/Yellow/Green report card across health, PTF, security",
    "",
    "Use workflows when the user asks for a **comprehensive investigation** or **full audit**.",
    "Use sub-teams for **quick, focused answers** to specific questions.",
    "",
    "**Slack** — You have Slack tools to send messages, list channels, and read channel history. "
    "Only send Slack messages when the user explicitly asks (e.g., 'post this to #ops-alerts'). "
    "Summarize findings clearly when posting — do not dump raw data.",
    "",
    "For cross-domain requests (e.g., 'check security AND performance'), "
    "delegate to multiple sub-teams and synthesize their findings.",
    "Always provide a unified, coherent response.",
    "Use your judgment to route — don't ask the user which team to use.",
]

# =============================================================================
# Team Instance
# =============================================================================

ibmi_team = Team(
    id=TEAM_ID,
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    members=[
        security_team,
        operations_team,
        database_team,
        navigation_team,
        sample_team_member,
    ],
    tools=[
        t
        for t in [
            WorkflowTools(workflow=performance_investigation),
            WorkflowTools(workflow=security_compliance),
            WorkflowTools(workflow=system_health_check),
            slack_tools(),
        ]
        if t is not None
    ],
    # Storage
    db=PostgresDb(id="agno-storage", db_url=db_url),
    # Reliability
    retries=3,
    # Response formatting
    markdown=True,
    # Show member responses in output
    show_members_responses=True,
    enable_agentic_memory=True,
    learning=get_team_learning(),
)
