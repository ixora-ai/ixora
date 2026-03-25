"""A2A Gateway entry point.

Builds a local AgentOS that exposes fleet teams composed of RemoteAgent
members pointing to remote Ixora instances via A2A protocol.

Run:
    uvicorn app.gateway:app --host 0.0.0.0 --port 8200
"""

from __future__ import annotations

import logging
from os import getenv
from pathlib import Path

from agno.agent.remote import RemoteAgent
from agno.os import AgentOS
from agno.team import Team
from agno.team.mode import TeamMode
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
from app.gateway_config import (
    FleetTeamSpec,
    GatewayConfigError,
    RemoteInstanceSpec,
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
# Build RemoteAgent instances for each fleet team
# ---------------------------------------------------------------------------

_remotes_by_id: dict[str, RemoteInstanceSpec] = {
    r.id: r for r in gateway_config.remotes
}


def _build_remote_agents(spec: FleetTeamSpec) -> list[RemoteAgent]:
    """Create RemoteAgent instances for the given fleet team spec."""
    target_remotes = (
        [_remotes_by_id[rid] for rid in spec.remotes]
        if spec.remotes
        else gateway_config.remotes
    )
    agents: list[RemoteAgent] = []
    for remote in target_remotes:
        agent = RemoteAgent(
            base_url=remote.base_url,
            agent_id=spec.remote_agent_id,
            timeout=remote.timeout,
            protocol=remote.protocol,
        )
        agents.append(agent)
        logger.info(
            "Created RemoteAgent for %s -> %s/%s",
            remote.name,
            remote.base_url,
            spec.remote_agent_id,
        )
    return agents


# ---------------------------------------------------------------------------
# Build fleet teams
# ---------------------------------------------------------------------------

fleet_teams: list[Team] = []
for _team_spec in gateway_config.fleet_teams:
    _remote_members = _build_remote_agents(_team_spec)
    if not _remote_members:
        logger.warning("Fleet team '%s' has no remote members, skipping", _team_spec.id)
        continue

    _mode = TeamMode.coordinate if _team_spec.mode == "coordinate" else TeamMode.route
    _team = Team(
        id=_team_spec.id,
        name=_team_spec.name,
        mode=_mode,
        description=_team_spec.description,
        members=_remote_members,  # type: ignore[arg-type]  # RemoteAgent accepted at runtime
        markdown=True,
        show_members_responses=True,
    )
    fleet_teams.append(_team)
    logger.info(
        "Created fleet team '%s' with %d remote members",
        _team_spec.id,
        len(_remote_members),
    )

# ---------------------------------------------------------------------------
# Build gateway FastAPI app
# ---------------------------------------------------------------------------

base_app = FastAPI(
    title="Ixora A2A Gateway",
    version="1.0.0",
    description="A2A federation gateway for cross-instance coordination.",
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
# Create AgentOS with fleet teams only (no local agents)
# ---------------------------------------------------------------------------

agent_os = AgentOS(
    name="Ixora Gateway",
    db=get_postgres_db(),
    teams=fleet_teams,  # type: ignore[arg-type]  # list[Team] vs list[Team | RemoteTeam]
    base_app=base_app,
    tracing=getenv("AGNO_TRACING", "true").lower() in ("true", "1", "yes"),
)

app = agent_os.get_app()


@app.get("/healthz")
def healthz() -> dict[str, object]:
    return {
        "status": "ok",
        "fleet_teams": len(fleet_teams),
        "remotes": len(gateway_config.remotes),
    }


@app.get("/gateway")
def gateway_info() -> dict[str, object]:
    return {
        "config_path": str(gateway_config.source_path),
        "remotes": [
            {"id": r.id, "name": r.name, "base_url": r.base_url}
            for r in gateway_config.remotes
        ],
        "fleet_teams": [
            {
                "id": t.id,
                "name": t.name,
                "members": len(t.members) if isinstance(t.members, list) else 0,
            }
            for t in fleet_teams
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
