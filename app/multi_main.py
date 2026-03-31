"""Multi-instance AgentOS entry point.

Mounts multiple AgentOS FastAPI applications under one parent FastAPI app.
Each instance can have its own deployment selection while sharing storage.
"""

from __future__ import annotations

from os import getenv
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.factory import create_agent_os
from app.instances import InstancesConfigError, load_multi_instance_config
from auth.context import MCP_AUTH_MODE
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router

multi_config_path = getenv(
    "IAASSIST_INSTANCES_CONFIG", str(Path(__file__).parent / "config/instances.yaml")
)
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

# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.
app.add_middleware(APIKeyAuthMiddleware)

_cors_env = getenv("CORS_ORIGINS", "*")
_cors_origins = (
    [o.strip() for o in _cors_env.split(",") if o.strip()]
    if _cors_env != "*"
    else ["*"]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)

# Only expose connection management endpoints when multi-user auth is enabled
if MCP_AUTH_MODE == "ibmi":
    from auth.connections_router import connections_router

    app.include_router(connections_router)

instance_index: list[dict[str, object]] = []
_mounted_apps: list[object] = []
for spec in multi_config.instances:
    spec = spec
    agent_os, deployment = create_agent_os(
        name=spec.name,
        deployment_config_path=spec.deployment_config_path,
        app_config_path=spec.app_config_path,
        tracing=spec.tracing,
        enable_mcp_server=spec.enable_mcp_server,
        a2a_interface=spec.a2a_interface,
    )
    mounted_app = agent_os.get_app()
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
            "include_dependencies": deployment.include_dependencies,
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
        port=int(getenv("PORT", "8000")),
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
