"""Fleet Security Team — A2A federation variant of multi-system security.

Coordinates security investigations across remote Ixora instances via
A2A protocol. Each member is a RemoteAgent pointing to a remote instance's
security assistant.

Unlike multi_system_security.py (which deep_copies local agents with per-connection
MCP tokens), this team uses RemoteAgent for cross-instance federation.

Usage:
    from teams.fleet_security import build_fleet_security_team

    config = load_gateway_config("app/config/gateway.yaml")
    team = build_fleet_security_team(config)
"""

from __future__ import annotations

import logging

from agno.agent.remote import RemoteAgent
from agno.team import Team
from agno.team.mode import TeamMode

from agents.base import get_model
from agents.config import DEFAULT_MODEL_ID
from app.gateway_config import GatewayConfig

logger = logging.getLogger(__name__)

TEAM_ID = "fleet-security"


def build_fleet_security_team(config: GatewayConfig) -> Team:
    """Build a fleet security team from gateway configuration."""
    members: list[RemoteAgent] = []
    for remote in config.remotes:
        agent = RemoteAgent(
            base_url=remote.base_url,
            agent_id="ibmi-security-assistant",
            timeout=remote.timeout,
            protocol=remote.protocol,
        )
        members.append(agent)
        logger.info(
            "Fleet security: added remote %s (%s)", remote.name, remote.base_url
        )

    return Team(
        id=TEAM_ID,
        name="Fleet Security Team",
        mode=TeamMode.coordinate,
        model=get_model(model_id=DEFAULT_MODEL_ID),
        description=(
            "Cross-site security team that fans out security investigations "
            "across multiple Ixora instances via A2A federation, then "
            "synthesizes a unified cross-site comparison report."
        ),
        instructions=[
            "You coordinate security investigations across multiple remote IBM i sites.",
            "",
            "## Workflow",
            "1. You have N remote security agents — one per remote Ixora instance",
            "2. Delegate the user's request to EACH agent in parallel",
            "3. Each agent investigates its site and reports findings via A2A",
            "4. Once all agents report back, synthesize a cross-site comparison",
            "",
            "## Cross-Site Report",
            "After all investigations complete, produce a unified report:",
            "- **Summary**: security posture across all sites",
            "- **Per-Site Findings**: key findings organized by site",
            "- **Cross-Site Comparison**: differences and commonalities",
            "- **Correlations**: patterns across multiple sites",
            "",
            "## Guidelines",
            "- Task each agent with the SAME scope for fair comparison",
            "- If a remote agent fails or times out, note the failure and continue",
            "- Always report which sites were investigated and which were unreachable",
            "- Do not prescribe remediation — surface data and correlations",
            "",
            "## Response Formatting",
            "- Never use emojis in markdown headings (h1-h4) or bold section titles",
            "- Status indicators are fine inline: checkmarks, warning signs, Xs for pass/fail/caution",
            "- Responses should be clean, structured, and professionally readable",
        ],
        members=members,  # type: ignore[arg-type]  # RemoteAgent accepted at runtime
        markdown=True,
        show_members_responses=True,
    )
