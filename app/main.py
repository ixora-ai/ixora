"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    python -m app.main
"""

from pathlib import Path

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
import app._instance_secrets as _instance_secrets  # noqa: F401  # Secrets → env
from app.cors import add_cors, restore_wildcard_cors
from app.factory import create_agent_os, ixora_base_app
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from auth.bootstrap import bootstrap_auth
from auth.caller import CallerMiddleware
from config import settings
from db import migrate_databases
from runtime.guard import RunGuardMiddleware
from skills import get_skills_store
from vault import check_vault_on_boot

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
# Build base FastAPI app: ixora's routes (and error handlers), then middleware
# ============================================================================
base_app = ixora_base_app()

# Starlette LIFO: the last middleware added runs first. get_app() then adds
# agno's own outside these, so the order, outermost first, is: MCP routing →
# trailing slash → agno auth (credential, agno's route scopes) → CORS → caller
# (principal, ixora's route scopes) → definition guard → run guard → routes.
# With CORS_ORIGINS=* restore_wildcard_cors moves CORS outermost.
base_app.add_middleware(RunGuardMiddleware)
base_app.add_middleware(DefinitionGuardMiddleware)
base_app.add_middleware(CallerMiddleware)
add_cors(base_app, settings.runtime.cors_origins)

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
