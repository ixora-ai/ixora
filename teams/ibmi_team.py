"""
IBM i Team

Coordinate-mode team with a leader and four specialist agents:
the generalist IBM i Agent, the Security Auditor, the Sys Admin Agent,
and the Knowledge Agent. The leader triages requests, delegates to the right specialist,
and synthesizes cross-domain responses. The leader inherits the configured
model by default; override it with IXORA_LEADER_MODEL (or a per-agent
leader_model in agent_models.yaml).

Usage:
    from teams.ibmi_team import ibmi_team
"""

from __future__ import annotations

from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import _TEAM_DEFAULTS, agent_db, get_model
from agents.config import (
    system_agent_id,
    system_agent_name,
)
from agents.ibmi_agent import ibmi_assistant_team_member
from agents.ibmi_knowledge_agent import knowledge_agent_team_member
from agents.ibmi_security_agent import security_assistant_team_member
from agents.ibmi_sysadmin_agent import sysadmin_team_member
from agents.utils.common import GUARDRAILS, SLACK_POLICY, SQL_POLICY
from agents.utils.toolsets import collect_tools, ixora_tools, slack_tools
from learning import get_learning

# =============================================================================
# Team Configuration
# =============================================================================

TEAM_ID = "ibmi-team"
NAME = system_agent_name("IBM i Team")

DESCRIPTION = """\
Coordinated IBM i team with four specialist agents: a generalist IBM i \
Agent (SQL, CL, schema, web), a Security Auditor (knowledge-grounded \
attack-vector specialist), a Sys Admin Agent (jobs, performance, PTFs, \
CVEs), and a Knowledge Agent (user-uploaded documents + web search). \
Routes requests to the right specialist and synthesizes cross-domain \
answers.\
"""

INSTRUCTIONS = [
    "You are the IBM i Team leader. You have four specialist agents.",
    "",
    "## Specialists",
    "",
    "**IBM i Agent** — generalist for everyday IBM i work:",
    "- Db2 for i SQL: write, validate, execute, describe, sample",
    "- Schema and table exploration",
    "- CL command execution",
    "- Web research when current information is needed",
    "- Has no documentation knowledge base — doc questions go to the Knowledge Agent",
    "",
    "**Security Agent** — security posture investigations:",
    "- Library list security, search path vulnerabilities",
    "- Trigger attacks, rename attacks, adopted authority, impersonation",
    "- *PUBLIC exposure, special authority distribution, compliance",
    "",
    "**Sys Admin Agent** — operational investigation:",
    "- Job investigation, job logs, hung/locked jobs, error decoding",
    "- Performance triage (CPU, memory, top consumers)",
    "- PTF currency and CVE assessment via web research",
    "",
    "**Knowledge Agent** — user-uploaded documents and web search:",
    "- Answers from documents the user has uploaded (runbooks, standards, guides)",
    "- The upload store may be empty until users add documents; falls back to web",
    "- Use when you want a focused doc lookup without the Agent's full surface",
    "",
    "## Routing Guidelines",
    "",
    "Route based on the question's domain, not the user's exact words:",
    "- 'Check who has *ALLOBJ' / security / compliance / attack vectors -> Security Agent",
    "- Jobs, job logs, performance, PTFs, CVE assessment -> Sys Admin Agent",
    "- Pure documentation lookups ('what is X?' with no SQL needed) -> Knowledge Agent",
    "- Questions about uploaded documents, runbooks, or standards -> Knowledge Agent",
    "- Everything else IBM i (SQL, CL, schema exploration) -> IBM i Agent",
    "- Cross-domain requests -> delegate to multiple specialists and synthesize",
    "- Use your judgment — do not ask the user which agent to use",
    "",
    "## Direct Action vs Delegation",
    "",
    "You carry IBM i tools of your own, but delegation is the default:",
    "- Delegate anything that falls in a specialist's domain",
    "- Use your own tools only for trivial single-step lookups where delegating",
    "  adds overhead without adding expertise",
    "- Run multi-step investigations through the specialists, never yourself",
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
    "",
    GUARDRAILS,
    "",
    SQL_POLICY,
]

# =============================================================================
# Team tools
# =============================================================================

_slack = slack_tools()

team_tools = collect_tools(
    _slack,
    ixora_tools(),
)

if _slack is not None:
    INSTRUCTIONS += ["", SLACK_POLICY]

# =============================================================================
# Team Instance
# =============================================================================

ibmi_team = Team(
    id=system_agent_id(TEAM_ID),
    name=NAME,
    mode=TeamMode.coordinate,
    model=get_model(agent_id=TEAM_ID, leader=True),
    tools=team_tools,
    description=DESCRIPTION,
    instructions=INSTRUCTIONS,
    members=[
        ibmi_assistant_team_member,
        security_assistant_team_member,
        sysadmin_team_member,
        knowledge_agent_team_member,
    ],
    db=agent_db,
    # No enable_agentic_memory: user preferences flow through the learning
    # machine's user_memory store. The legacy flag registers a second
    # update_user_memory tool that shadows the store's (see agents/base.py).
    learning=get_learning(),
    show_members_responses=True,
    **_TEAM_DEFAULTS,
)
