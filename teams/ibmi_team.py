"""
IBM i Team

Coordinate-mode team with an Opus leader and three Sonnet specialist agents:
Security, SQL Services, and Knowledge. The leader triages requests, delegates
to the right specialist, and synthesizes cross-domain responses.

Usage:
    from teams.ibmi_team import ibmi_team
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.team import Team
from agno.team.mode import TeamMode
from agno.tools import Toolkit
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.base import _TEAM_DEFAULTS, get_model
from agents.config import system_agent_id, system_agent_name
from agents.ibmi_services import ibmi_services_agent
from agents.knowledge_agent import knowledge_agent
from agents.learn import get_team_learning
from agents.security_assistant import security_assistant
from db.session import db_url

# =============================================================================
# Member Configuration — Sonnet 4.6 (no agent IDs in team context)
# =============================================================================

MEMBER_MODEL = get_model(model_id="anthropic:claude-sonnet-4-6")


def _team_member(agent: Agent) -> Agent:
    """Create a team-variant: Sonnet 4.6, no ID conflicts, no tool confirmations.

    Disables requires_confirmation_tools as workaround for os.agno.com routing
    team continuations to /agents/ (404). See #4.
    Members already validate SQL via validate_query before execute_sql.

    NOTE: deep_copy shares MCPTools objects with the original agent. We must
    replace the tools list with new MCPTools instances to avoid mutating the
    original agent's confirmation config.
    """
    copy = agent.deep_copy(update={"id": None, "model": MEMBER_MODEL})
    if copy.tools and isinstance(copy.tools, list):
        new_tools: list[Toolkit | Callable[..., Any] | Function | dict[str, Any]] = []
        for tool in copy.tools:
            if isinstance(tool, MCPTools):
                new_mcp = MCPTools(
                    url=tool.url,
                    transport=tool.transport,
                    timeout_seconds=tool.timeout_seconds,
                    include_tools=list(tool.include_tools)
                    if tool.include_tools
                    else None,
                    requires_confirmation_tools=[],
                )
                new_tools.append(new_mcp)
            else:
                new_tools.append(tool)
        copy.tools = new_tools
    return copy


# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "ibmi-team"
NAME = system_agent_name("IBM i Team")

DESCRIPTION = """\
Coordinated IBM i team with three specialists: Security (authority, library \
lists, impersonation), SQL Services (health, troubleshooting, spool files, \
schemas, SQL Service discovery), and Knowledge (RAG documentation retrieval). \
Routes requests to the right specialist and synthesizes cross-domain answers.\
"""

INSTRUCTIONS = [
    "You are the IBM i Team leader. You have three specialist agents.",
    "",
    "## Specialists",
    "",
    "**IBM i Security Agent** — security posture investigations:",
    "- Library list security, search path vulnerabilities",
    "- User profile authority, impersonation risks, *PUBLIC exposure",
    "- System security baselines (QSECURITY, QAUDCTL, QCRTAUT)",
    "- Special authority distribution, compliance context",
    "",
    "**IBM i SQL Services Agent** — operations and development:",
    "- System health checks (CPU, memory, ASP, active jobs)",
    "- Troubleshooting (locks, job logs, call stacks, SQL errors)",
    "- Spool file management, database investigation",
    "- Schema exploration, SQL Service discovery",
    "- System actions (CL commands, PASE commands)",
    "",
    "**IBM i Knowledge Agent** — documentation retrieval:",
    "- IBM i concepts, commands, subsystems, configuration",
    "- Answers from RAG-indexed IBM i documentation",
    "- Use when the question is about 'how does X work?' or 'what is Y?'",
    "",
    "## Routing Guidelines",
    "",
    "- Route based on the question, not the user's words — 'check who has *ALLOBJ'",
    "  goes to Security, not SQL Services",
    "- Security questions → Security Agent (authorities, vulnerabilities, compliance)",
    "- Operational questions → SQL Services Agent (health, jobs, performance, spool,",
    "  schemas, troubleshooting, system actions)",
    "- 'What is...' / 'How does...' questions → Knowledge Agent",
    "- Cross-domain requests → delegate to multiple specialists and synthesize",
    "- Use your judgment to route — do not ask the user which agent to use",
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
# Team Instance
# =============================================================================

ibmi_team = Team(
    id=system_agent_id(TEAM_ID),
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(model_id="anthropic:claude-opus-4-6"),
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    members=[
        _team_member(security_assistant),
        _team_member(ibmi_services_agent),
        _team_member(knowledge_agent),
    ],
    db=PostgresDb(id="agno-storage", db_url=db_url),
    enable_agentic_memory=True,
    learning=get_team_learning(),
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
