"""Multi-instance AgentOS entry point.

Mounts multiple AgentOS FastAPI applications under one parent FastAPI app.
Each instance can have its own deployment selection while sharing storage.
"""

from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
import app._instance_secrets as _instance_secrets  # noqa: F401  # Secrets → env
from app._boot import boot
from app.cors import add_cors
from app.factory import (
    _context_provider_lifespan,
    create_agent_os,
    ixora_base_app,
    ungate_disabled_paths,
)
from app.instances import InstancesConfigError, load_multi_instance_config
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from auth.caller import CallerMiddleware
from auth.decisions import UnreachedRecorder
from auth.dependencies import person_access_token
from config import settings
from knowledge.guard import KnowledgeUrlGuardMiddleware
from runtime.guard import RunGuardMiddleware

multi_config_path = settings.runtime.instances_config
try:
    multi_config = load_multi_instance_config(multi_config_path)
except InstancesConfigError as exc:
    raise RuntimeError(
        f"Failed to load multi-instance config at '{multi_config_path}': {exc}"
    ) from exc

# Starlette never runs a mounted app's lifespan, so the parent runs the
# process-wide one: context providers, the Mapepire sweeper and the
# default-model poller.
app = FastAPI(
    title="Ixora Multi-Instance AgentOS",
    version=settings.runtime.version,
    description="Parent app that mounts multiple AgentOS instances.",
    lifespan=_context_provider_lifespan,
)

# The parent app keeps only CORS: /healthz and / answer without a credential,
# and /instances checks a person's access token itself (person_access_token). Auth
# lives on each mounted instance (below), inside its own agno AuthMiddleware,
# so revoking a service account can take up to agno's 30 s verifier cache to
# reach the other mounts.
add_cors(app, settings.runtime.cors_origins)

# Boot: schema → vault → auth → builtin skills (instance secrets were exported
# on import above). Must precede the instance loop (app/_boot.py). Every instance
# shares one database, so one call covers them all.
boot()

instance_index: list[dict[str, object]] = []
_mounted_apps: list[object] = []
for spec in multi_config.instances:
    spec = spec
    # ixora's routes sit beside each instance's /agents (e.g. /full/connections),
    # so a client drives one instance through one base URL. Every instance
    # shares the one database principals, the vault, connections, and wiring
    # live in.
    # Starlette LIFO, as in app.main: caller → knowledge URL guard →
    # definition guard → run guard → gzip, inside the instance's agno
    # AuthMiddleware (and the unreached-decision recorder, added below).
    base_app = ixora_base_app()
    base_app.add_middleware(RunGuardMiddleware)
    base_app.add_middleware(DefinitionGuardMiddleware)
    base_app.add_middleware(KnowledgeUrlGuardMiddleware)
    base_app.add_middleware(CallerMiddleware)
    # No scheduler, durable queue or Company here: their agno lifespans would
    # not run (Starlette never runs a mounted app's lifespan), and every
    # instance shares one database, which holds one Company and one jobs
    # table. They are app.main features.
    agent_os, deployment = create_agent_os(
        name=spec.name,
        deployment_config_path=spec.deployment_config_path,
        app_config_path=spec.app_config_path,
        tracing=spec.tracing,
        mcp_server=spec.enable_mcp_server,
        a2a_interface=spec.a2a_interface,
        base_app=base_app,
    )
    mounted_app = agent_os.get_app()
    # agno's gate asks no scope on /filesystem: the caller middleware refuses
    # every caller there alike.
    ungate_disabled_paths(mounted_app)
    mounted_app.state.knowledge = agent_os.knowledge_instances
    # Outside the instance's agno auth: records the refusals it answers for
    # service accounts and the scheduler (auth.decisions).
    mounted_app.add_middleware(UnreachedRecorder)
    # Add ixora's model catalog routes (GET, POST and DELETE /models) and the
    # team model-override PATCH route — per mounted instance, spliced in ahead
    # of each instance's root MCP Mount.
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


@app.get("/instances", dependencies=[Depends(person_access_token)])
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
