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
from fastapi.middleware.cors import CORSMiddleware

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.factory import create_agent_os
from auth.connections_router import connections_router
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router

# ============================================================================
# Build base FastAPI app with auth middleware
# ============================================================================
base_app = FastAPI()

# Starlette LIFO: last-added middleware runs first in the request chain.
# We add auth FIRST, then CORS, so CORS wraps auth and 401 responses
# still carry the correct Access-Control-* headers.
_cors_env = getenv("CORS_ORIGINS", "*")
_cors_origins = (
    [o.strip() for o in _cors_env.split(",") if o.strip()]
    if _cors_env != "*"
    else ["*"]
)
_allow_credentials = _cors_origins != ["*"]

base_app.add_middleware(APIKeyAuthMiddleware)
base_app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=_allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)
base_app.include_router(auth_router)

base_app.include_router(connections_router)

# ============================================================================
# Create AgentOS (merges its routes into our base_app)
# ============================================================================
deployment_config_path = getenv(
    "IAASSIST_DEPLOYMENT_CONFIG",
    str(Path(__file__).parent / "config/deployments/full.yaml"),
)
a2a_interface = getenv("A2A_INTERFACE", "false").lower() in ("true", "1", "yes")
agent_os, _deployment = create_agent_os(
    name="AgentOS",
    deployment_config_path=deployment_config_path,
    app_config_path=str(Path(__file__).parent / "config/app.yaml"),
    tracing=True,
    enable_mcp_server=True,
    a2a_interface=a2a_interface,
    base_app=base_app,
)

app = agent_os.get_app()

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
