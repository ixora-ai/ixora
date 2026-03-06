"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

from os import getenv
from pathlib import Path

from fastapi import FastAPI

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.factory import create_agent_os
from auth.context import MCP_AUTH_MODE
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router

# ============================================================================
# Build base FastAPI app with auth middleware
# ============================================================================
base_app = FastAPI()
base_app.add_middleware(APIKeyAuthMiddleware)
base_app.include_router(auth_router)

# Only expose connection management endpoints when multi-user auth is enabled
if MCP_AUTH_MODE == "ibmi":
    from auth.connections_router import connections_router

    base_app.include_router(connections_router)

# ============================================================================
# Create AgentOS (merges its routes into our base_app)
# ============================================================================
deployment_config_path = getenv(
    "IAASSIST_DEPLOYMENT_CONFIG",
    str(Path(__file__).parent / "config/deployments/full.yaml"),
)
agent_os, _deployment = create_agent_os(
    name="AgentOS",
    deployment_config_path=deployment_config_path,
    app_config_path=str(Path(__file__).parent / "config/app.yaml"),
    tracing=True,
    enable_mcp_server=True,
    base_app=base_app,
)

app = agent_os.get_app()

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
