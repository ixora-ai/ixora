"""Factory helpers for creating AgentOS instances from deployment config."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from config import settings

from agno.os import AgentOS
from agno.utils.log import (
    set_log_level_to_debug,
    set_log_level_to_error,
    set_log_level_to_info,
    set_log_level_to_warning,
)
from fastapi import FastAPI

from app.deployment import (
    DeploymentConfigError,
    DeploymentSelection,
    load_deployment_selection,
)
from db import get_postgres_db
from registry import create_registry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Context-provider lifespan — owns asetup/aclose for ContextBackend instances
# ---------------------------------------------------------------------------
#
# Driven by agents.utils.context.context_registry. Loading any agent module
# that calls `as_context_provider(...)` registers the underlying backend on
# that registry; this lifespan iterates it once at startup and once at
# shutdown. Keeping the calls on the lifespan task is required for MCP
# cancel-scope safety — the anyio scopes that MCPTools/_connect creates must
# exit on the same task that entered them.


@asynccontextmanager
async def _context_provider_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Bring up and tear down every backend in the context registry.

    Concurrent ``asetup``/``aclose`` with ``return_exceptions=True`` so a
    single stuck backend never blocks the others. Backends own their own
    error logging; this layer only enforces the gather semantics.
    """
    from agents.utils.context import context_registry

    backends = context_registry.backends()
    await context_registry.asetup_all()
    logger.info("MCP context providers ready: %d", len(backends))
    try:
        yield
    finally:
        await context_registry.aclose_all()


# ---------------------------------------------------------------------------
# Log-level configuration (from LOG_LEVEL env var, default INFO)
# ---------------------------------------------------------------------------


_AGNO_LEVEL_SETTERS: dict[str, Callable[..., Any]] = {
    "DEBUG": set_log_level_to_debug,
    "INFO": set_log_level_to_info,
    "WARNING": set_log_level_to_warning,
    "WARN": set_log_level_to_warning,
    "ERROR": set_log_level_to_error,
}


def configure_logging(level: str | None = None) -> None:
    """Set Agno and third-party log levels.

    Args:
        level: Log level name (DEBUG/INFO/WARNING/ERROR).
               Defaults to the LOG_LEVEL env var, then INFO.
    """
    lvl = (level if level is not None else settings.runtime.log_level).upper()
    set_agno_level = _AGNO_LEVEL_SETTERS.get(lvl, set_log_level_to_info)

    for source in (None, "team", "workflow"):
        set_agno_level(source_type=source)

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
    a2a_interface: bool = False,
    scheduler: bool = False,
    scheduler_base_url: str | None = None,
    base_app: FastAPI | None = None,
) -> tuple[AgentOS, DeploymentSelection]:
    """Create an AgentOS instance for one logical deployment group.

    Args:
        base_app: Optional pre-built FastAPI app. When provided, AgentOS merges
                  its routes and middleware into this app instead of creating a new one.
                  Used to inject auth middleware before AgentOS routes.
    """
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

    config_path = (
        str(Path(app_config_path))
        if app_config_path
        else str(Path(__file__).parent / "config/app.yaml")
    )

    kwargs: dict[str, object] = {
        "name": name,
        "tracing": tracing,
        "db": get_postgres_db(),
        "registry": create_registry(),
        "agents": deployment.agents,
        "teams": deployment.teams,
        "workflows": deployment.workflows,
        "knowledge": deployment.knowledge,
        "config": config_path,
        "enable_mcp_server": enable_mcp_server,
        "a2a_interface": a2a_interface,
        # Start the agno cron scheduler poller (off by default; only the
        # single-instance app.main entrypoint opts in). scheduler_base_url is
        # an internal loopback to this server's own API — see config/runtime.py.
        "scheduler": scheduler,
        "scheduler_base_url": scheduler_base_url,
        # Owns asetup/aclose for every IxoraToolsetProvider that any
        # loaded agent module registered via as_context_provider().
        # Combined with AgentOS's other lifespans by agno's
        # _combine_app_lifespans helper.
        "lifespan": _context_provider_lifespan,
    }
    if base_app is not None:
        kwargs["base_app"] = base_app

    agent_os = AgentOS(**kwargs)  # type: ignore[arg-type]
    return agent_os, deployment
