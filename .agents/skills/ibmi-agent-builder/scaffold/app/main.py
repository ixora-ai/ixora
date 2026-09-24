"""
IBM i Agent Workbench — AgentOS entrypoint
==========================================

Register agents in the ``agents=[...]`` list below. After adding (or
removing) one, restart the API container so AgentOS picks it up — uvicorn's
hot-reload does not reliably register newly imported modules:

    docker compose restart agentos-api    # or: podman compose restart agentos-api

Then talk to it with the agno-cli (configured by the init step):

    agno-cli agent list
    agno-cli agent run ibmi-explorer "What schemas are on this system?"
"""

from contextlib import asynccontextmanager
from os import getenv
from pathlib import Path

from agno.os import AgentOS
from agno.utils.log import log_info

from agents.ibmi_explorer import ibmi_explorer
from db import get_postgres_db

runtime_env = getenv("RUNTIME_ENV", "dev")


@asynccontextmanager
async def lifespan(app):  # noqa: ANN001, ANN201 — AgentOS lifespan hook
    log_info("Workbench lifespan: startup")
    try:
        yield
    finally:
        log_info("Workbench lifespan: shutdown")


agent_os = AgentOS(
    name="IBM i Agent Workbench",
    tracing=True,
    lifespan=lifespan,
    db=get_postgres_db(),
    # ── Register agents here ──────────────────────────────────────────────
    agents=[ibmi_explorer],
    # ──────────────────────────────────────────────────────────────────────
    config=str(Path(__file__).parent / "agentos.yaml"),
)
app = agent_os.get_app()

if __name__ == "__main__":
    agent_os.serve(app="app.main:app", reload=runtime_env == "dev")
