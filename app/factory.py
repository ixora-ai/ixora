"""Factory helpers for creating AgentOS instances from deployment config."""

from __future__ import annotations

import logging
from os import getenv
from pathlib import Path

from agno.os import AgentOS
from agno.utils.log import (
    set_log_level_to_debug,
    set_log_level_to_error,
    set_log_level_to_info,
    set_log_level_to_warning,
)

from app.deployment import DeploymentConfigError, DeploymentSelection, load_deployment_selection
from app.registry import build_ibmi_registry
from db import get_postgres_db

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Log-level configuration (from LOG_LEVEL env var, default INFO)
# ---------------------------------------------------------------------------


def configure_logging(level: str | None = None) -> None:
    """Set Agno and third-party log levels.

    Args:
        level: Log level name (DEBUG/INFO/WARNING/ERROR).
               Defaults to the LOG_LEVEL env var, then INFO.
    """
    lvl = (level if level is not None else getenv("LOG_LEVEL", "INFO")).upper()

    for source in (None, "team", "workflow"):
        if lvl == "DEBUG":
            set_log_level_to_debug(source_type=source)
        elif lvl in ("WARNING", "WARN"):
            set_log_level_to_warning(source_type=source)
        elif lvl == "ERROR":
            set_log_level_to_error(source_type=source)
        else:
            set_log_level_to_info(source_type=source)

    py_level = getattr(logging, lvl if lvl != "WARN" else "WARNING", logging.INFO)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(py_level)


# Apply on import so logging is configured before agents load
configure_logging()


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
        raise RuntimeError(f"Failed to load iAssist deployment config at '{deployment_config_path}': {exc}") from exc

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

    registry, registry_mcp_tools = build_ibmi_registry()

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
        registry=registry,
    )

    # Add registry MCPTools to the AgentOS lifecycle so the FastAPI lifespan
    # connects them at startup — without this, toolkit.functions stays empty
    # and the /registry endpoint returns no tool metadata.
    for mcp_tool in registry_mcp_tools:
        if mcp_tool not in agent_os.mcp_tools:
            agent_os.mcp_tools.append(mcp_tool)

    return agent_os, deployment
