"""Keep manifest agents read-only on the instance, and drop the wiring of
deleted agents.

A component whose metadata says ``managed_by: manifest`` changes only through
``POST /manifests:apply``. This middleware refuses, with 409
``definition_managed``, the agno routes that edit a definition:

- ``PATCH /components/{id}``
- ``POST /components/{id}/configs``
- ``PATCH /components/{id}/configs/{version}``

Rollback (``…/set-current``) and delete stay allowed. After a successful
``DELETE /components/{id}`` the agent's bindings are forgotten, as
``DELETE /agents/{id}`` does (``app.agents_builder_router``), so the
connections they held can be removed.

``metadata.ixora`` — the stamp that says a manifest defines a component and
who applied each version, which decides whose default connection may run it
(:func:`runtime.agents.covered`) — is written only by ``POST
/manifests:apply``. Those routes and ``POST /components`` are refused with 400
``metadata_reserved`` when the body carries it, in the component's
``metadata`` or its config's.

``POST /components`` is refused with 400 ``component_id_reserved`` when its
``component_id`` is one agno reserves for its built-in managers
(``RESERVED_MANAGER_IDS``): agno would store it, then refuse to load, run or
list it.

The same routes refuse with 400 ``config_refused`` a body that sets a key no
stored agent or team carries (:data:`runtime.agents.REFUSED_CONFIG_KEYS`,
``filesystem`` among them), or a ``db`` other than the OS database
(:func:`runtime.agents.db_divergence`), in the body or its config. A row
stored before the refusal loads without them, on the OS database
(``app._agent_load``).

Paths match with any mount prefix (``app.multi_main`` mounts AgentOS
instances under their own paths).
"""

from __future__ import annotations

import asyncio
import logging
import re

from agno.registry._reserved import RESERVED_MANAGER_IDS
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.asgi import buffered, json_object
from app.errors import ApiError
from db import get_postgres_db
from db.session import DB_ID
from runtime.agents import (
    REFUSED_CONFIG_KEYS,
    code_components,
    db_divergence,
    is_manifest_managed,
)
from runtime.bindings import get_bindings_service

logger = logging.getLogger(__name__)

_COMPONENTS = re.compile(r"/components/?$")
_COMPONENT_PATH = re.compile(
    r"/components/(?P<id>[^/]+)(?P<rest>/configs(?:/[^/]+)?)?/?$"
)


def forget_bindings(agent_id: str) -> None:
    """Drop a deleted agent's bindings. The delete has already committed, so a
    failure here is logged rather than raised.

    A code-defined agent keeps its wiring: the component deleted was a stored
    one that shared its id, not the agent the bindings serve.
    """
    if code_components(agent_id):
        return
    try:
        get_bindings_service().forget_agent(agent_id)
    except Exception:
        logger.exception("Could not forget the bindings of deleted agent %r", agent_id)


def _refusal(body: bytes) -> ApiError | None:
    """Why a component or config write is refused: it names a reserved
    ``component_id``, or sets ``metadata.ixora``, a key of
    :data:`REFUSED_CONFIG_KEYS`, or a ``db`` other than the OS database, in
    the body or its ``config``."""
    request = json_object(body)
    if request is None:
        return None  # agno answers a malformed body itself
    component_id = request.get("component_id")
    if isinstance(component_id, str) and component_id in RESERVED_MANAGER_IDS:
        return ApiError(
            400,
            "component_id_reserved",
            f"'{component_id}' is reserved by agno for its built-in managers; "
            "choose another component_id.",
        )
    parts = [p for p in (request, request.get("config")) if isinstance(p, dict)]
    if any(
        isinstance(metadata := part.get("metadata"), dict) and "ixora" in metadata
        for part in parts
    ):
        return ApiError(
            400,
            "metadata_reserved",
            "metadata.ixora is written only by ixora agents apply; "
            "remove it from the request.",
        )
    refused = [key for key in REFUSED_CONFIG_KEYS if any(key in p for p in parts)]
    if refused:
        return ApiError(
            400,
            "config_refused",
            f"Stored agents and teams cannot set {', '.join(refused)}; "
            f"remove {'it' if len(refused) == 1 else 'them'} from the request.",
        )
    differing = sorted(
        {
            key
            for part in parts
            if isinstance(db := part.get("db"), dict)
            for key in db_divergence(db)
        }
    )
    if differing:
        return ApiError(
            400,
            "config_refused",
            "Stored agents, teams and workflows run on the instance database; "
            f"db cannot set {', '.join(differing)}. "
            f'Send {{"id": "{DB_ID}"}} or leave db out.',
        )
    return None


def _managed(component_id: str) -> bool:
    component = get_postgres_db().get_component(component_id)
    return component is not None and is_manifest_managed(component.get("metadata"))


class DefinitionGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        match = _COMPONENT_PATH.search(path)
        if match is None:
            if method == "POST" and _COMPONENTS.search(path):
                await self._write(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return
        component_id, rest = match["id"], match["rest"]
        if method == "DELETE" and rest is None:
            await self._delete(component_id, scope, receive, send)
            return
        edits = method == "PATCH" or (method == "POST" and rest == "/configs")
        if not edits:
            await self.app(scope, receive, send)
            return
        if await asyncio.to_thread(_managed, component_id):
            response = ApiError(
                409,
                "definition_managed",
                f"'{component_id}' is defined by a manifest; "
                "change it with ixora agents apply.",
            ).response()
            await response(scope, receive, send)
            return
        await self._write(scope, receive, send)

    async def _write(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a component or config write on, unless it is refused."""
        body, receive = await buffered(receive)
        error = _refusal(body)
        if error is not None:
            await error.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)

    async def _delete(
        self, component_id: str, scope: Scope, receive: Receive, send: Send
    ) -> None:
        status = 0

        async def send_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, send_status)
        if 200 <= status < 300:
            await asyncio.to_thread(forget_bindings, component_id)
