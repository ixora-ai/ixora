"""
Multi-System Security Team

Fans out security investigations across ALL connected IBM i systems in parallel.
Uses a callable member factory to dynamically create per-system security
assistant agents based on the user's registered connections.

Usage:
    from teams.multi_system_security import multi_system_security_team
"""

from __future__ import annotations

import logging
from uuid import UUID

from agno.agent import Agent
from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import (
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
    SQL_TOOLS,
    system_agent_id,
    system_agent_name,
)
from agents.security_assistant import security_assistant
from agents.utils.multi_system import (
    acquire_system_tokens,
    create_system_mcp_tools,
    get_active_connections,
)
from agents.utils.toolsets import collect_tools, exa_tools
from auth.context import current_api_key_id
from knowledge.security.knowledge_base import security_knowledge
from knowledge.security.tools import (
    create_introspect_security_tool,
    create_save_finding_tool,
)

logger = logging.getLogger(__name__)


async def _build_members(team: Team) -> list[Agent]:  # noqa: ARG001
    """Callable member factory: creates one security assistant per connected system.

    Runs at team invocation time (not import time), so the auth middleware
    has already set the current_api_key_id contextvar.
    """
    api_key_id = current_api_key_id.get()
    if api_key_id is None:
        logger.error("No API key ID in context — cannot discover connections")
        return []

    connections = get_active_connections(api_key_id)
    if not connections:
        logger.warning("No active connections found for API key %s", api_key_id)
        return []

    tokens = await acquire_system_tokens(connections, api_key_id)
    if not tokens:
        logger.error("Could not acquire MCP tokens for any connection")
        return []

    members: list[Agent] = []
    for conn in connections:
        conn_id = UUID(str(conn["id"]))
        token = tokens.get(conn_id)
        if token is None:
            continue

        system_name = conn.get("name", str(conn_id))
        host = conn.get("host", "unknown")

        system_tools = collect_tools(
            create_system_mcp_tools(
                token=token,
                toolsets=["security_all", "service_discovery"],
                include_tools=SQL_TOOLS,
                # requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
            ),
            exa_tools(),
            create_save_finding_tool(security_knowledge),
            create_introspect_security_tool(),
        )

        agent = security_assistant.deep_copy(
            update={
                "name": f"Security Assistant ({system_name})",
                "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
                "role": (
                    f"Security assistant targeting IBM i system '{system_name}' "
                    f"at host {host}. Investigate security data on THIS system "
                    "and report findings with correlations."
                ),
                "tools": system_tools,
                "id": None,
            }
        )
        members.append(agent)
        logger.info("Created per-system agent for %s (%s)", system_name, host)

    logger.info("Multi-system factory created %d agents", len(members))
    return members


TEAM_ID = "multi-system-security"

multi_system_security_team = Team(
    id=system_agent_id(TEAM_ID),
    name=system_agent_name("Multi-System Security Team"),
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Coordinated security team that fans out security scans across ALL "
        "connected IBM i systems in parallel, then synthesizes a cross-system "
        "comparison report."
    ),
    instructions=[
        "You coordinate security investigations across multiple IBM i systems simultaneously.",
        "",
        "## Workflow",
        "1. You have N security assistant agents — one per connected IBM i system",
        "2. Delegate the user's request to EACH assistant in parallel",
        "3. Each assistant investigates its assigned system and reports findings",
        "4. Once all assistants report back, synthesize a cross-system comparison",
        "",
        "## Cross-System Report",
        "After all investigations complete, produce a unified report that includes:",
        "- **Summary**: security posture across all systems",
        "- **Per-System Findings**: key findings organized by system",
        "- **Cross-System Comparison**: differences and commonalities across systems",
        "- **Correlations**: patterns that appear across multiple systems — note these",
        "  as observations, not conclusions",
        "",
        "## Guidelines",
        "- Task each assistant with the SAME scope for fair comparison",
        "- If an assistant fails, note the failure and continue with others",
        "- Always report which systems were investigated and which were skipped",
        "- Do not prescribe remediation — surface data and correlations",
        "",
        "## Response Formatting",
        "",
        "- Never use emojis in markdown headings (h1-h4) or bold section titles",
        "- Status indicators are fine inline: checkmarks, warning signs, Xs for pass/fail/caution",
        "- Do not scatter decorative emojis throughout the response",
        "- Responses should be clean, structured, and professionally readable",
    ],
    members=_build_members,  # type: ignore[arg-type]  # async callable resolved at runtime
    cache_callables=False,
    markdown=True,
    show_members_responses=True,
)
