"""Factory helpers for creating AgentOS instances from deployment config."""

from __future__ import annotations

import logging
from pathlib import Path

from agno.os import AgentOS

from app.deployment import DeploymentConfigError, DeploymentSelection, load_deployment_selection
from db import get_postgres_db

logger = logging.getLogger(__name__)


def create_agent_os(
    *,
    name: str,
    deployment_config_path: str | Path | None,
    app_config_path: str | Path | None = None,
    tracing: bool = True,
    enable_mcp_server: bool = True,
) -> tuple[AgentOS, DeploymentSelection]:
    """Create an AgentOS instance for one logical deployment group."""
    try:
        deployment = load_deployment_selection(deployment_config_path)
    except DeploymentConfigError as exc:
        raise RuntimeError(
            f"Failed to load iAssist deployment config at '{deployment_config_path}': {exc}"
        ) from exc

    logger.info(
        "Creating AgentOS instance '%s' | deployment=%s | agents=%d teams=%d workflows=%d knowledge=%d "
        "include_dependencies=%s",
        name,
        deployment.source_path or "legacy-defaults",
        len(deployment.agents),
        len(deployment.teams),
        len(deployment.workflows),
        len(deployment.knowledge),
        deployment.include_dependencies,
    )

    config_path = str(Path(app_config_path)) if app_config_path else str(Path(__file__).parent / "config.yaml")

    agent_os = AgentOS(
        name=name,
        tracing=tracing,
        db=get_postgres_db(),
        agents=deployment.agents,
        teams=deployment.teams,
        workflows=deployment.workflows,
        knowledge=deployment.knowledge,
        config=config_path,
        enable_mcp_server=enable_mcp_server,
    )
    return agent_os, deployment
