"""Multi-instance AgentOS entry point.

Mounts multiple AgentOS FastAPI applications under one parent FastAPI app.
Each instance can have its own deployment selection while sharing storage.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
import app._instance_secrets as _instance_secrets  # noqa: F401  # Secrets → env
from app.cors import add_cors
from app.factory import create_agent_os
from app.instances import InstancesConfigError, load_multi_instance_config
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
from vault import check_vault_on_boot
from vault.router import vault_router

multi_config_path = settings.runtime.instances_config
try:
    multi_config = load_multi_instance_config(multi_config_path)
except InstancesConfigError as exc:
    raise RuntimeError(
        f"Failed to load multi-instance config at '{multi_config_path}': {exc}"
    ) from exc

app = FastAPI(
    title="iAssist Multi-Instance AgentOS",
    version="1.0.0",
    description="Parent app that mounts multiple AgentOS instances.",
)

# Starlette LIFO: the last middleware added runs first. Outermost first:
# CORS (so 401/403/409 answers carry CORS headers) → auth → definition guard
# → run guard → routes and mounted instances.
app.add_middleware(RunGuardMiddleware)
app.add_middleware(DefinitionGuardMiddleware)
app.add_middleware(IxoraAuthMiddleware)
add_cors(app, settings.runtime.cors_origins)

# Instance-wide routes on the parent: every mounted instance shares the one
# database that principals, the vault, connections, and wiring live in.
for router in (
    auth_router,
    vault_router,
    connections_router,
    runtime_router,
    manifest_router,
):
    app.include_router(router)

# Boot: schema → vault → auth (instance secrets were exported on import above).
# Must precede the instance loop: AgentOS creates its tables on construction and
# a 3.0 PostgresDb refuses to open a table still in the 2.x shape. Every instance
# shares one database, so one call covers them all.
migrate_databases()
check_vault_on_boot()
bootstrap_auth()

instance_index: list[dict[str, object]] = []
_mounted_apps: list[object] = []
for spec in multi_config.instances:
    spec = spec
    agent_os, deployment = create_agent_os(
        name=spec.name,
        deployment_config_path=spec.deployment_config_path,
        app_config_path=spec.app_config_path,
        tracing=spec.tracing,
        mcp_server=spec.enable_mcp_server,
        a2a_interface=spec.a2a_interface,
    )
    mounted_app = agent_os.get_app()
    # Add ixora's GET /models (agents + team members + IXORA_MODELS catalog)
    # and the runtime model-override PATCH routes — per mounted instance,
    # spliced in ahead of each instance's root MCP Mount.
    install_models_routes(mounted_app, agent_os)
    _mounted_apps.append(mounted_app)
    app.mount(spec.mount_path, mounted_app)
    instance_index.append(
        {
            "id": spec.instance_id,
            "name": spec.name,
            "mount_path": spec.mount_path,
            "deployment_config": str(
                deployment.source_path or spec.deployment_config_path
            ),
            "selected_keys": deployment.selected_keys,
            "selected_packs": deployment.selected_packs,
        }
    )


@app.get("/healthz")
def healthz() -> dict[str, object]:
    return {
        "status": "ok",
        "instances_count": len(instance_index),
    }


@app.get("/instances")
def list_instances() -> dict[str, object]:
    return {
        "config_path": str(multi_config.source_path),
        "instances": instance_index,
    }


if multi_config.default_instance_id and multi_config.redirect_root_to_default:
    _default = next(
        (
            item
            for item in instance_index
            if item["id"] == multi_config.default_instance_id
        ),
        None,
    )
    _default_mount_path = _default["mount_path"] if _default else None

    @app.get("/", include_in_schema=False)
    def root_redirect() -> RedirectResponse:
        target = str(_default_mount_path or "/instances")
        return RedirectResponse(url=target)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.multi_main:app",
        host="0.0.0.0",
        port=settings.runtime.port,
        reload=settings.runtime.reload,
    )
