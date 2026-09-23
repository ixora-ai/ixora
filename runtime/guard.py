"""Refuse ``POST /agents/{id}/runs`` for an agent with unbound profile slots.

``apply`` succeeds for an unbound agent and prints the bind command; ``run``
refuses it with 409 ``{"detail", "error_id": "profile_unbound", "unbound",
"bind_command"}`` (D5), before
agno loads the agent. A slot whose binding no longer covers the agent's
current surface counts as unbound. The path may carry a mount prefix
(``multi_main`` mounts each AgentOS under its own path). Continuing a paused
run is not a new run and passes. Whatever passes here, each tool call still
checks its own binding (:mod:`runtime.resolve`).
"""

from __future__ import annotations

import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.errors import ApiError
from runtime.bindings import bind_command, get_bindings_service, unbound_slots

_AGENT_RUNS = re.compile(r"/agents/([^/]+)/runs/?$")


class RunGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST":
            match = _AGENT_RUNS.search(scope["path"])
            if match is not None:
                agent_id = match.group(1)
                bindings = await run_in_threadpool(
                    get_bindings_service().bindings, agent_id
                )
                unbound = unbound_slots(bindings)
                if unbound:
                    refusal = _refusal(agent_id, list(bindings), unbound)
                    await refusal(scope, receive, send)
                    return
        await self.app(scope, receive, send)


def _refusal(agent_id: str, slots: list[str], unbound: list[str]) -> JSONResponse:
    command = bind_command(agent_id, slots, unbound)
    profiles = "profile" if len(unbound) == 1 else "profiles"
    return ApiError(
        409,
        "profile_unbound",
        f"{agent_id} is not runnable: {len(unbound)} {profiles} unbound "
        f"({', '.join(unbound)}). Run: {command}",
        unbound=unbound,
        bind_command=command,
    ).response()
