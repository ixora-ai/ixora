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
import app._instance_secrets as _instance_secrets  # noqa: F401  # Secrets → env
from app.agents_builder_router import agents_builder_router
from app.cors import add_cors, restore_wildcard_cors
from app.errors import install_error_handlers
from app.factory import create_agent_os
from app.manifest import manifest_router
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from auth.bootstrap import bootstrap_auth
from auth.middleware import IxoraAuthMiddleware
from auth.router import auth_router
from config import settings
from connections.router import connections_router
from db import migrate_databases
from runtime.guard import RunGuardMiddleware
from runtime.router import runtime_router
from skills import get_skills_store, skills_router
from vault import check_vault_on_boot
from vault.router import vault_router

# ============================================================================
# Boot: schema → vault → auth (instance secrets were exported on import above)
# ============================================================================
# Must precede create_agent_os: AgentOS creates its tables on construction and
# a 3.0 PostgresDb refuses to open a table still in the 2.x shape. Also creates
# the ``ixora`` schema the vault and auth read next.
migrate_databases()
check_vault_on_boot()
bootstrap_auth()

# Register the baked-in .skills/ tree as builtin shared platform skills
# (idempotent by content hash) so manifests can reference them by name.
from agents.config import SKILLS_DIR  # noqa: E402

get_skills_store().seed_builtin(SKILLS_DIR)

# ============================================================================
# Build base FastAPI app: middleware and ixora's routes
# ============================================================================
base_app = FastAPI()

# AgentOS installs its error-body handlers only on an app it built itself;
# with base_app= they are ours to register (agno error_id/error_type, JSON 500s).
install_error_handlers(base_app)

# Starlette LIFO: the last middleware added runs first. Outermost first:
# CORS (so 401/403/409 answers carry CORS headers) → auth → definition guard
# → run guard → routes. The guards run after auth has resolved the caller.
base_app.add_middleware(RunGuardMiddleware)
base_app.add_middleware(DefinitionGuardMiddleware)
base_app.add_middleware(IxoraAuthMiddleware)
add_cors(base_app, settings.runtime.cors_origins)

# Mounted before AgentOS so these routes win on exact match.
for router in (
    auth_router,
    vault_router,
    connections_router,
    runtime_router,
    manifest_router,
    skills_router,
    agents_builder_router,
):
    base_app.include_router(router)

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
