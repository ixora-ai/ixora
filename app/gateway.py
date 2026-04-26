"""Gateway entry point.

Builds a local AgentOS that proxies agents from remote Ixora instances
using RemoteAgent with the agentos protocol (Agno's documented gateway
pattern).

Run:
    uvicorn app.gateway:app --host 0.0.0.0 --port 8200
"""

from __future__ import annotations

import logging
from os import getenv
from pathlib import Path

from agno.agent import Agent
from agno.agent.remote import RemoteAgent
from agno.os import AgentOS
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.gateway_config import (
    GatewayConfig,
    GatewayConfigError,
    load_gateway_config,
)
from auth.middleware import APIKeyAuthMiddleware
from auth.router import auth_router
from db import get_postgres_db

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Load gateway configuration
# ---------------------------------------------------------------------------

gateway_config_path = getenv(
    "IXORA_GATEWAY_CONFIG",
    str(Path(__file__).parent / "config/gateway.yaml"),
)
try:
    gateway_config = load_gateway_config(gateway_config_path)
except GatewayConfigError as exc:
    raise RuntimeError(
        f"Failed to load gateway config at '{gateway_config_path}': {exc}"
    ) from exc

# ---------------------------------------------------------------------------
# Build RemoteAgent instances for each remote × agent_id pair
# ---------------------------------------------------------------------------


def _build_remote_agents(config: GatewayConfig) -> list[Agent | RemoteAgent]:
    """Create one RemoteAgent per (remote, agent_id) pair."""
    agents: list[Agent | RemoteAgent] = []
    for remote in config.remotes:
        for agent_id in remote.agent_ids:
            agent = RemoteAgent(
                base_url=remote.base_url,
                agent_id=agent_id,
                timeout=remote.timeout,
            )
            agents.append(agent)
            logger.info(
                "Proxying %s -> %s/%s",
                agent_id,
                remote.name,
                remote.base_url,
            )
    return agents


remote_agents = _build_remote_agents(gateway_config)
if not remote_agents:
    raise RuntimeError(
        "Gateway has no agents to proxy. Check gateway config remotes and agent_ids."
    )

# ---------------------------------------------------------------------------
# Build gateway FastAPI app
# ---------------------------------------------------------------------------

base_app = FastAPI(
    title="Ixora Gateway",
    version="1.0.0",
    description="Gateway proxy for remote Ixora instances.",
)

# Starlette LIFO: last added runs first. CORS must wrap auth so 401s get headers.
base_app.add_middleware(APIKeyAuthMiddleware)

_cors_env = getenv("CORS_ORIGINS", "*")
_cors_origins = (
    [o.strip() for o in _cors_env.split(",") if o.strip()]
    if _cors_env != "*"
    else ["*"]
)
base_app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
base_app.include_router(auth_router)

# ---------------------------------------------------------------------------
# Create AgentOS with proxied remote agents
# ---------------------------------------------------------------------------

agent_os = AgentOS(
    name="Ixora Gateway",
    db=get_postgres_db(),
    agents=remote_agents,  # type: ignore[arg-type]
    base_app=base_app,
    tracing=getenv("AGNO_TRACING", "true").lower() in ("true", "1", "yes"),
)

app = agent_os.get_app()


@app.get("/healthz")
def healthz() -> dict[str, object]:
    return {
        "status": "ok",
        "agents": len(remote_agents),
        "remotes": len(gateway_config.remotes),
    }


@app.get("/gateway")
def gateway_info() -> dict[str, object]:
    return {
        "config_path": str(gateway_config.source_path),
        "remotes": [
            {
                "id": r.id,
                "name": r.name,
                "base_url": r.base_url,
                "agent_ids": r.agent_ids,
            }
            for r in gateway_config.remotes
        ],
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.gateway:app",
        host="0.0.0.0",
        port=int(getenv("PORT", "8200")),
        reload=getenv("RUNTIME_ENV", "prd") == "dev",
    )
