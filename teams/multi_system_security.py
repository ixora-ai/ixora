"""
Multi-System Security Team

Fans out security scans across ALL connected IBM i systems in parallel.
Uses a callable member factory to dynamically create per-system security
researcher agents based on the user's registered connections.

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
    SQL_CONFIRMATION_TOOLS,
    SQL_TOOLS,
)
from agents.security_researcher import security_researcher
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
    """Callable member factory: creates one security researcher per connected system.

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
                include_tools=[t for t in SQL_TOOLS if t != "execute_sql"],
                requires_confirmation_tools=SQL_CONFIRMATION_TOOLS,
            ),
            exa_tools(),
            create_save_finding_tool(security_knowledge),
            create_introspect_security_tool(),
        )

        agent = security_researcher.deep_copy(
            update={
                "name": f"Security Researcher ({system_name})",
                "model": get_model(model_id=DEFAULT_TEAM_MODEL_ID),
                "role": (
                    f"Security researcher targeting IBM i system '{system_name}' "
                    f"at host {host}. Scan all 10 attack vectors on THIS system "
                    "and report raw findings."
                ),
                "tools": system_tools,
                "id": None,
            }
        )
        members.append(agent)
        logger.info("Created per-system agent for %s (%s)", system_name, host)

    logger.info("Multi-system factory created %d agents", len(members))
    return members


multi_system_security_team = Team(
    name="Multi-System Security Team",
    mode=TeamMode.coordinate,
    model=get_model(model_id=DEFAULT_MODEL_ID),
    description=(
        "Coordinated security team that fans out security scans across ALL "
        "connected IBM i systems in parallel, then synthesizes a cross-system "
        "comparison report."
    ),
    instructions=[
        "You coordinate security scans across multiple IBM i systems simultaneously.",
        "",
        "## Workflow",
        "1. You have N security researcher agents — one per connected IBM i system",
        "2. Delegate a full security scan to EACH researcher in parallel",
        "3. Each researcher scans all 10 attack vectors on its assigned system",
        "4. Once all researchers report back, synthesize a cross-system comparison",
        "",
        "## Cross-System Report",
        "After all scans complete, produce a unified report that includes:",
        "- **Executive Summary**: overall security posture across all systems",
        "- **Per-System Findings**: key findings organized by system",
        "- **Cross-System Comparison**: which systems are stronger/weaker and why",
        "- **Common Vulnerabilities**: issues found on multiple systems",
        "- **System-Specific Risks**: unique risks per system",
        "- **Priority Recommendations**: ranked by cross-system impact",
        "",
        "## Guidelines",
        "- Task each researcher with the SAME scan scope for fair comparison",
        "- If a researcher fails, note the failure and continue with others",
        "- Always report which systems were scanned and which were skipped",
    ],
    members=_build_members,  # type: ignore[arg-type]  # async callable resolved at runtime
    cache_callables=False,
    markdown=True,
    show_members_responses=True,
)
