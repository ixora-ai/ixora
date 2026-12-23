"""
AgentOS
=======

The main entry point for AgentOS.

Run:
    uvicorn app.main:app --host 0.0.0.0 --port 8000
"""

import gc
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import app._startup as _startup  # noqa: F401  # Early-boot patches and log config
import app._instance_secrets as _instance_secrets  # noqa: F401  # Secrets → env
from app._boot import boot, check_scheduler_account, warn_pinned_jobs
from app.body_limit import install_body_limit
from app.cors import add_cors, restore_cors
from app.factory import create_agent_os, ixora_base_app, ungate_filesystem_paths
from app.manifest.guard import DefinitionGuardMiddleware
from app.models_router import install_models_routes
from app.run_claims import ContinueClaimMiddleware, install_continue_claim
from auth.caller import CallerMiddleware
from auth.control_plane import install_control_plane
from auth.decisions import UnreachedRecorder
from config import settings
from connections.explore import ExploreResponseHold
from interfaces import slack as slack_bots
from knowledge.bases import attach as attach_knowledge_bases
from knowledge.guard import KnowledgeUrlGuardMiddleware
from learning.guard import LearningsGuardMiddleware
from runtime.guard import RunGuardMiddleware

# ============================================================================
# Boot: schema → vault → auth → builtin skills (instance secrets were exported
# on import above). Must precede create_agent_os (app/_boot.py).
# ============================================================================
boot()
if settings.features.durable_queue:
    warn_pinned_jobs(settings.system.system_id or None)

# ============================================================================
# Build base FastAPI app: ixora's routes (and error handlers), then middleware
# ============================================================================
base_app = ixora_base_app()

# Starlette LIFO: the last middleware added runs first. get_app() then adds
# agno's own outside these and moves CORS outside agno's, and the
# unreached-decision recorder and the explore response hold go outside those,
# so the order, outermost first (inside Starlette's ServerErrorMiddleware), is:
# explore response hold → unreached recorder → CORS → body limit → MCP routing
# → trailing slash → agno run authorization → control-plane exchange (token
# mode only) → agno auth (credential, agno's route scopes) → caller (principal, ixora's route scopes) → learnings
# guard → knowledge URL guard → definition guard → run guard → continue claim → gzip
# (ixora_base_app) → routes. With CORS_ORIGINS=* or IXORA_AUTH=none
# restore_cors moves CORS outermost, outside the explore response hold; the
# body limit stays just inside CORS.
base_app.add_middleware(ContinueClaimMiddleware)
install_continue_claim()  # MCP continue_run and A2A: claimed where they execute
base_app.add_middleware(RunGuardMiddleware)
base_app.add_middleware(DefinitionGuardMiddleware)
base_app.add_middleware(KnowledgeUrlGuardMiddleware)
base_app.add_middleware(LearningsGuardMiddleware)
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
    tracing=settings.features.agno_tracing,
    mcp_server=True,
    a2a_interface=a2a_interface,
    scheduler=scheduler,
    scheduler_base_url=settings.runtime.scheduler_base_url,
    company=settings.features.company,
    durable_queue=settings.features.durable_queue,
    base_app=base_app,
)

# One Slack interface per stored bot (interfaces.slack); get_app() mounts them.
slack_bots.mount(agent_os)
app = agent_os.get_app()
# After agno's startup, which creates the scheduler's service account: say
# when that account cannot send scheduled requests (app._boot).
_agno_lifespan = app.router.lifespan_context


def _settle_memory() -> None:
    """Take what the boot built, which stays until the process ends, out of
    garbage collection, and collect less often: a full collection stops every
    request while it walks all of it."""
    gc.collect()
    gc.freeze()
    gc.set_threshold(10_000, 20, 50)


@asynccontextmanager
async def _lifespan(started: Any) -> AsyncIterator[Any]:
    async with _agno_lifespan(started) as state:
        await check_scheduler_account(agent_os)
        _settle_memory()
        yield state


app.router.lifespan_context = _lifespan
# Knowledge bases created from now on join agent_os's knowledge list and
# registry (knowledge.bases).
attach_knowledge_bases(agent_os)
# agno's gate asks no scope on /filesystem: the caller middleware asks
# agents:read, and agno's router filters by agent, user and Company access.
ungate_filesystem_paths(app)
# The knowledge bases agno serves, for the knowledge URL guard.
app.state.knowledge = agent_os.knowledge_instances
# Outside agno's auth: records the refusals it answers for service accounts
# and the scheduler (auth.decisions).
app.add_middleware(UnreachedRecorder)
# Outside agno's middleware, which finishes the inner app before its last
# message is sent: an explore request keeps its place until its response has
# been read (connections.explore). Only Starlette's ServerErrorMiddleware and,
# after restore_cors, CORS sit outside it; both pass send straight through.
app.add_middleware(ExploreResponseHold)

# get_app() rebuilt the CORS middleware: put wildcard (dropped) or none mode's
# loopback origins (merged with agno's) back.
restore_cors(app, settings.runtime.cors_origins)
# Just inside CORS (its 413 carries CORS headers), so outside agno's auth: a
# body is limited before anything reads it, signed in or not (app.body_limit).
install_body_limit(app)
# Just outside agno's auth: swaps an os.agno.com token for an ixora access JWT
# of the user with its email, in token mode (auth.control_plane).
install_control_plane(app)

# Add ixora's model catalog routes (GET, POST and DELETE /models) and the team
# model-override PATCH route, spliced in ahead of the root MCP Mount.
install_models_routes(app, agent_os)
