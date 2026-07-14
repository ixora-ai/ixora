"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.agents_builder_router import agents_builder_router
from app.cors import restore_wildcard_cors
from app.factory import create_agent_os
from app.mcp_async import register_async_tools
from app.models_router import install_models_routes
from auth.connections_router import connections_router
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router
from config import settings


def _cors_settings() -> tuple[list[str], bool]:
    """Parse CORS_ORIGINS into (origins, allow_credentials)."""
    origins = settings.runtime.cors_origins
    allow_credentials = origins != ["*"]
    return origins, allow_credentials


# ============================================================================
# Build base FastAPI app with auth middleware
# ============================================================================
base_app = FastAPI()

# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.
base_app.add_middleware(APIKeyAuthMiddleware)

_cors_origins, _allow_credentials = _cors_settings()
base_app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)
base_app.include_router(auth_router)

base_app.include_router(connections_router)

# First-class agent create/apply/update/delete surface (ixora agents ...).
# Mounted before AgentOS so its routes win on exact match; inherits the
# app-wide APIKeyAuthMiddleware like every other route.
base_app.include_router(agents_builder_router)

# ============================================================================
# Create AgentOS (merges its routes into our base_app)
# ============================================================================
deployment_config_path = settings.runtime.deployment_config
a2a_interface = settings.features.a2a_interface
scheduler = settings.features.scheduler
agent_os, _deployment = create_agent_os(
    name="AgentOS",
    deployment_config_path=deployment_config_path,
    app_config_path=str(Path(__file__).parent / "config/app.yaml"),
    tracing=True,
    enable_mcp_server=True,
    a2a_interface=a2a_interface,
    scheduler=scheduler,
    scheduler_base_url=settings.runtime.scheduler_base_url,
    base_app=base_app,
)

app = agent_os.get_app()

# get_app() rebuilt the CORS middleware and dropped "*" — put wildcard back.
restore_wildcard_cors(app, settings.runtime.cors_origins)

# Replace Agno's GET /models (drops agent + team-member models) and add the
# runtime model-override PATCH routes.
install_models_routes(app, agent_os)

# Extend Agno's MCP server with async kickoff + poll + cancel tools so MCP
# clients with short per-call timeouts (e.g. Langflow, 30s) can still drive
# long-running IBM i agents to completion. `_mcp_app` is populated inside
# get_app(); registering after get_app() but before uvicorn starts serving
# guarantees the new tools are visible to the first tools/list request.
assert agent_os._mcp_app is not None, (
    "MCP app must be initialised before registering async tools"
)
register_async_tools(agent_os._mcp_app.state.fastmcp_server, agent_os)

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=settings.runtime.reload,
    )
