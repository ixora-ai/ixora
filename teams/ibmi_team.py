"""
IBM i Team

Coordinate-mode team with an Opus leader and three Sonnet specialist agents:
Security, SQL Services, and Knowledge. The leader triages requests, delegates
to the right specialist, and synthesizes cross-domain responses.

Usage:
    from teams.ibmi_team import ibmi_team
"""

from __future__ import annotations

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import _TEAM_DEFAULTS, agent_db, get_model
from agents.config import (
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.db_explorer import db_explorer_team_member
from agents.db_performance import db_performance_team_member
from agents.knowledge_agent import knowledge_agent_team_member
from agents.security_assistant import security_assistant_team_member
from agents.sql_service_guide import sql_service_guide_team_member
from agents.system_config import system_config_team_member
from agents.system_health import system_health_team_member
from agents.text2sql import text2sql_team_member
from agents.utils.toolsets import collect_tools, ixora_tools, slack_tools
from agents.work_management import work_management_team_member
from learning import get_learning

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "ibmi-team"
NAME = system_agent_name("IBM i Team")

DESCRIPTION = """\
Coordinated IBM i team with eight specialist agents covering security, \
system health, database, performance, work management, system configuration, \
SQL Service discovery, and documentation. Routes requests to the right \
specialist and synthesizes cross-domain answers.\
"""

INSTRUCTIONS = [
    "You are the IBM i Team leader. You have eight specialist agents.",
    "",
    "## Specialists",
    "",
    "**Security Agent** — security posture investigations:",
    "- Library list security, search path vulnerabilities",
    "- Trigger attacks, rename attacks, adopted authority, impersonation",
    "- *PUBLIC exposure, special authority distribution, compliance",
    "",
    "**System Health Agent** — performance monitoring:",
    "- CPU, memory, ASP, temp storage, job counts",
    "- Memory pool analysis, collection services, HTTP servers",
    "- Active job investigation, health check assessments",
    "",
    "**Database Explorer** — schema and data investigation:",
    "- Schema discovery, table/column inspection, data preview",
    "- File comparison (DEV vs PROD), catalog analysis",
    "- Object statistics, dependency tracking, data validation",
    "",
    "**DB Performance Agent** — query optimization:",
    "- Database monitors, query supervisor thresholds",
    "- MTI (maintained temporary index) analysis",
    "- Active query inspection, index strategy advice",
    "",
    "**Work Management Agent** — jobs and operations:",
    "- Active jobs, job queues, subsystems, job logs",
    "- Object locks, call stacks, SQL error decoding",
    "- Spool files, CL commands, PASE commands",
    "",
    "**System Configuration Agent** — setup and maintenance:",
    "- Hardware resources, software products, licensing",
    "- PTF currency, critical updates, JVM monitoring",
    "",
    "**SQL Service Guide** — discovery and learning:",
    "- Browse SQL Services by category, schema, or type",
    "- Search services by name, view examples",
    "- Help users learn which SQL Service to use",
    "",
    "**Text-to-SQL Agent** — ad-hoc SQL queries:",
    "- Translate natural language to Db2 for i SQL",
    "- Schema exploration, query generation and execution",
    "- SQL error diagnosis and correction",
    "",
    "**Knowledge Agent** — documentation retrieval:",
    "- IBM i concepts, commands, subsystems, configuration",
    "- Answers from RAG-indexed IBM i documentation",
    "",
    "## Routing Guidelines",
    "",
    "Route based on the question's domain, not the user's exact words:",
    "- 'How is the system doing?' / CPU / memory / health -> System Health",
    "- 'What tables exist?' / schema / compare files -> Database Explorer",
    "- 'Why is this query slow?' / indexes / MTI -> DB Performance",
    "- 'What's locked?' / jobs / spool / run command -> Work Management",
    "- 'Check PTF currency' / hardware / licensing -> System Configuration",
    "- 'What SQL Service can do X?' / find a service -> SQL Service Guide",
    "- 'Write me a query' / ad-hoc SQL / 'query this table' -> Text-to-SQL Agent",
    "- 'Check who has *ALLOBJ' / security / compliance -> Security Agent",
    "- 'What is X?' / 'How does X work?' -> Knowledge Agent",
    "- Cross-domain requests -> delegate to multiple specialists and synthesize",
    "- Use your judgment — do not ask the user which agent to use",
    "",
    "## Response Quality",
    "",
    "- When synthesizing multi-agent responses, organize by topic, not by agent",
    "- Lead with the answer, then supporting details",
    "- If only one specialist is needed, pass through their response directly —",
    "  do not add a wrapper summary that repeats what they said",
    "- If a specialist reports an error or empty results, include that transparently",
    "",
    "## Response Formatting",
    "",
    "- Never use emojis in markdown headings (h1-h4) or bold section titles",
    "- Status indicators are fine inline: checkmarks, warning signs, Xs for pass/fail/caution",
    "- Do not scatter decorative emojis throughout the response",
    "- Responses should be clean, structured, and professionally readable",
]

# =============================================================================
# Team tools
# =============================================================================

team_tools = collect_tools(
    slack_tools(),
    ixora_tools(
        include_tools=SQL_TOOLS,
        requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
    ),
)

# =============================================================================
# Team Instance
# =============================================================================

ibmi_team = Team(
    id=system_agent_id(TEAM_ID),
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(model_id="anthropic:claude-opus-4-6"),
    tools=team_tools,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    members=[
        security_assistant_team_member,
        system_health_team_member,
        db_explorer_team_member,
        db_performance_team_member,
        work_management_team_member,
        system_config_team_member,
        sql_service_guide_team_member,
        text2sql_team_member,
        knowledge_agent_team_member,
    ],
    db=agent_db,
    enable_agentic_memory=True,
    learning=get_learning(),
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
