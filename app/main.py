"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

from pathlib import Path

from fastapi import FastAPI

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.agents_builder_router import agents_builder_router
from app.cors import add_cors, restore_wildcard_cors
from app.errors import install_error_handlers
from app.factory import create_agent_os
from app.manifest import manifest_router
from app.models_router import install_models_routes
from auth.connections_router import connections_router
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router
from config import settings
from db import migrate_databases
from skills import get_skills_store, skills_router


# ============================================================================
# Bring the schema up to the agno version we run
# ============================================================================
# Must precede create_agent_os: AgentOS creates its tables on construction and
# a 3.0 PostgresDb refuses to open a table still in the 2.x shape.
migrate_databases()

# Register the baked-in .skills/ tree as builtin shared platform skills
# (idempotent by content hash) so manifests can reference them by name.
from agents.config import SKILLS_DIR  # noqa: E402

get_skills_store().seed_builtin(SKILLS_DIR)

# ============================================================================
# Build base FastAPI app with auth middleware
# ============================================================================
base_app = FastAPI()

# AgentOS installs its error-body handlers only on an app it built itself;
# with base_app= they are ours to register (agno error_id/error_type, JSON 500s).
install_error_handlers(base_app)

# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.
base_app.add_middleware(APIKeyAuthMiddleware)

add_cors(base_app, settings.runtime.cors_origins)
base_app.include_router(auth_router)

base_app.include_router(connections_router)

# First-class agent create/apply/update/delete surface (ixora agents ...).
# Mounted before AgentOS so its routes win on exact match; inherits the
# app-wide APIKeyAuthMiddleware like every other route.
base_app.include_router(agents_builder_router)

# Manifest v1: read-only compile + JSON Schema (ixora#275). Writes go through
# agno's native /components routes.
base_app.include_router(manifest_router)

# Platform skills store: upload/list/delete SKILL.md bundles (ixora#275).
base_app.include_router(skills_router)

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
    mcp_server=True,
    a2a_interface=a2a_interface,
    scheduler=scheduler,
    scheduler_base_url=settings.runtime.scheduler_base_url,
    base_app=base_app,
)

app = agent_os.get_app()

# get_app() rebuilt the CORS middleware and dropped "*" — put wildcard back.
restore_wildcard_cors(app, settings.runtime.cors_origins)

# Add ixora's GET /models (agents + team members + IXORA_MODELS catalog) and the
# runtime model-override PATCH routes, spliced in ahead of the root MCP Mount.
install_models_routes(app, agent_os)

if __name__ == "__main__":
    agent_os.serve(
        app="main:app",
        reload=settings.runtime.reload,
    )
