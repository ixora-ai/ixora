"""Keep manifest agents read-only on the instance, and drop the wiring of
deleted agents.

A component whose metadata says ``managed_by: manifest`` changes only through
``POST /manifests:apply`` (an agent) or ``POST /teams:apply`` (a team). This middleware refuses, with 409
``definition_managed``, the agno routes that edit a definition:

- ``PATCH /components/{id}``
- ``POST /components/{id}/configs``
- ``PATCH /components/{id}/configs/{version}``

agno's rollback, ``POST /components/{id}/configs/{version}/set-current``, is
refused with 409 ``definition_managed`` for an ixora/v3 agent or team (its
current or its target version is a v3 manifest; a team is rolled back by
applying its earlier file): ixora's own rollback, ``POST
/agents/{id}/versions/{version}/current`` (``ixora agents rollback``), refuses
a version whose sources differ and restarts the agent's Toolbox process, and
agno's moves the version around both. A v2 agent's rollback through agno, and
delete, stay allowed. After a successful
``DELETE /components/{id}`` the agent's wiring and sources are forgotten,
as ``DELETE /agents/{id}`` does (``app.agents_builder_router``), so the
connections they held can be removed.

``metadata.ixora`` — the stamp that says a manifest defines a component, at
which manifest version, and who applied each version — is written only by ``POST
/manifests:apply`` and ``POST /teams:apply``. Those routes and ``POST /components`` are refused with 400
``metadata_reserved`` when the body carries it, in the component's
``metadata`` or its config's.

The same routes refuse with 400 ``config_refused`` a body that sets a key no
stored agent or team carries (:data:`runtime.agents.REFUSED_CONFIG_KEYS`,
``filesystem`` among them), an inline ``learning`` config
(:func:`runtime.agents.learning_refused`), or a ``db`` other than the OS
database (:func:`runtime.agents.db_divergence`), in the body or its config. A
row stored before the refusal loads without them, on the OS database
(``app._agent_load``). They refuse with 400 ``model_not_in_catalog`` a
``model``, ``reasoning_model``, ``followup_model`` or ``followups.model``
outside the instance catalog
(:func:`runtime.models.require_stored_catalog_model`); a row stored before
that refusal does not load.

Paths match with any mount prefix, so the guard also works when the app is
mounted under a path prefix.

agno's config routes (``GET /components/{id}/configs``, ``…/configs/current``,
``…/configs/{version}``) give every caller who may read a component its config
without database credentials, and know nothing of an ixora/v3 agent's source
documents. This middleware masks those for a caller who does not own the
component: a credential written as literal text reads ``***``
(:func:`sources.service.masked_config`), as in ``GET /agents/{id}/sources``.
Its owner and admins read it whole.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from agno.os.middleware.user_scope import get_scoped_user_id
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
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
    learning_refused,
)
from runtime.models import (
    ModelNotInCatalog,
    require_stored_catalog_model,
    stored_model_refs,
)

logger = logging.getLogger(__name__)

_COMPONENTS = re.compile(r"/components/?$")
_COMPONENT_PATH = re.compile(
    r"/components/(?P<id>[^/]+)(?P<rest>/configs(?:/[^/]+)?)?/?$"
)
_SET_CURRENT = re.compile(
    r"/components/(?P<id>[^/]+)/configs/(?P<version>[^/]+)/set-current/?$"
)


def _masked_sources(config: dict[str, Any]) -> dict[str, Any]:
    """``config`` with the source documents of its ixora/v3 definition and
    its Toolbox marker masked (:func:`sources.service.masked_config`)."""
    from app.manifest.compile import DEFINITION_KEY
    from sources.service import masked_config

    def masked(holder: Any) -> Any:
        sources = holder.get("sources") if isinstance(holder, dict) else None
        if not isinstance(sources, dict):
            return holder
        return {
            **holder,
            "sources": {
                name: masked_config(doc) if isinstance(doc, dict) else doc
                for name, doc in sources.items()
            },
        }

    out = dict(config)
    if DEFINITION_KEY in out:
        out[DEFINITION_KEY] = masked(out[DEFINITION_KEY])
    dependencies = out.get("dependencies")
    if isinstance(dependencies, dict) and "toolbox" in dependencies:
        out["dependencies"] = {
            **dependencies,
            "toolbox": masked(dependencies["toolbox"]),
        }
    return out


def _hides_sources(component_id: str, reader: str) -> bool:
    """Whether ``reader`` reads the component without owning it."""
    component = get_postgres_db().get_component(component_id)
    return (component or {}).get("user_id") != reader


def _masked_response(body: bytes) -> bytes:
    """agno's answer to a config read, one config or a list, with each
    config's source documents masked."""
    answer = json.loads(body)
    for row in answer if isinstance(answer, list) else [answer]:
        if isinstance(row, dict) and isinstance(row.get("config"), dict):
            row["config"] = _masked_sources(row["config"])
    return json.dumps(answer, ensure_ascii=False).encode()


def forget_agent(agent_id: str) -> None:
    """Drop a deleted agent's or team's published MCP tool
    (:func:`app.mcp_tools.forget_component`), then its wiring and sources
    (:func:`sources.service.forget_sources`). Both log rather than raise: the
    delete has already committed.

    A code-defined agent keeps its wiring: the component deleted was a stored
    one that shared its id, not the agent the wiring serves.
    """
    from app.mcp_tools import forget_component

    forget_component(agent_id)
    if code_components(agent_id):
        return
    from sources.service import forget_sources

    forget_sources(agent_id)


def _refusal(body: bytes) -> ApiError | None:
    """Why a component or config write is refused: it sets ``metadata.ixora``,
    a key of :data:`REFUSED_CONFIG_KEYS`, an inline ``learning`` config, or a
    ``db`` other than the OS database, in the body or its ``config``."""
    request = json_object(body)
    if request is None:
        return None  # agno answers a malformed body itself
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
    if any(learning_refused(part) for part in parts):
        return ApiError(
            400,
            "config_refused",
            "learning must be true, false, or a learning machine of the instance "
            '({"name": "<machine>"}); remove the inline learning config.',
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


def _model_refusal(body: bytes) -> ApiError | None:
    """Why a component or config write is refused for its models: the body or
    its ``config`` names a model outside the catalog, as its ``model``,
    ``reasoning_model``, ``followup_model`` or ``followups.model``. Reads the
    catalog only when a model is named."""
    request = json_object(body)
    if request is None:
        return None
    parts = [p for p in (request, request.get("config")) if isinstance(p, dict)]
    try:
        for part in parts:
            if stored_model_refs(part):
                require_stored_catalog_model(part)
    except ModelNotInCatalog as exc:
        return ApiError(400, "model_not_in_catalog", str(exc))
    return None


def _v3_rollback(component_id: str, version: str) -> str | None:
    """The component type (``agent`` or ``team``) when agno's set-current of
    ``version`` would move an ixora/v3 manifest component: its current or its
    target version is a v3 manifest; else None."""
    from app.manifest.schema import API_VERSION_V3
    from runtime.agents import ixora_metadata

    db = get_postgres_db()
    component = db.get_component(component_id)
    if component is None or not is_manifest_managed(component.get("metadata")):
        return None
    rows = [db.get_config(component_id)]
    if version.isdigit():
        rows.append(db.get_config(component_id, version=int(version)))
    if any(
        isinstance(row, dict)
        and isinstance(config := row.get("config"), dict)
        and ixora_metadata(config).get("manifest") == API_VERSION_V3
        for row in rows
    ):
        return str(component.get("component_type") or "agent")
    return None


def _managed(component_id: str) -> str | None:
    """The component type when a manifest defines the component, else None."""
    component = get_postgres_db().get_component(component_id)
    if component is None or not is_manifest_managed(component.get("metadata")):
        return None
    return str(component.get("component_type") or "agent")


def managed_message(component_id: str, component_type: str) -> str:
    """How a component a manifest defines is changed instead."""
    if component_type == "team":
        return (
            f"'{component_id}' is defined by a team manifest; change it with "
            "ixora teams apply, and roll it back by applying its earlier file."
        )
    return (
        f"'{component_id}' is defined by a manifest; change it with ixora agents apply."
    )


class DefinitionGuardMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        rollback = _SET_CURRENT.search(path) if method == "POST" else None
        moved = (
            await asyncio.to_thread(_v3_rollback, rollback["id"], rollback["version"])
            if rollback is not None
            else None
        )
        if rollback is not None and moved is not None:
            component_id = rollback["id"]
            detail = (
                managed_message(component_id, moved)
                if moved == "team"
                else f"'{component_id}' is an ixora/v3 agent; roll it back with "
                f"ixora agents rollback {component_id} <version>, which checks "
                "its sources and restarts its Toolbox process."
            )
            response = ApiError(409, "definition_managed", detail).response()
            await response(scope, receive, send)
            return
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
        if method == "GET" and rest is not None:
            await self._read_configs(component_id, scope, receive, send)
            return
        edits = method == "PATCH" or (method == "POST" and rest == "/configs")
        if not edits:
            await self.app(scope, receive, send)
            return
        managed = await asyncio.to_thread(_managed, component_id)
        if managed is not None:
            response = ApiError(
                409, "definition_managed", managed_message(component_id, managed)
            ).response()
            await response(scope, receive, send)
            return
        await self._write(scope, receive, send)

    async def _write(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass a component or config write on, unless it is refused."""
        body, receive = await buffered(receive)
        error = _refusal(body) or await asyncio.to_thread(_model_refusal, body)
        if error is not None:
            await error.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)

    async def _read_configs(
        self, component_id: str, scope: Scope, receive: Receive, send: Send
    ) -> None:
        """Pass a config read on, its source documents masked for a caller who
        does not own the component. The body is held back until it is masked:
        an answer that cannot be is an error, never sent as it is. It is asked
        for uncompressed, since GZip runs inside this middleware."""
        reader = get_scoped_user_id(Request(scope))
        if reader is None or not await asyncio.to_thread(
            _hides_sources, component_id, reader
        ):
            await self.app(scope, receive, send)
            return
        plain = [h for h in scope["headers"] if h[0] != b"accept-encoding"]
        scope = {**scope, "headers": plain}
        start: Message = {}
        chunks: list[bytes] = []

        async def masking_send(message: Message) -> None:
            nonlocal start
            if message["type"] == "http.response.start":
                start = message
                return
            chunks.append(message.get("body", b""))
            if message.get("more_body"):
                return
            body = b"".join(chunks)
            if start["status"] == 200:
                body = _masked_response(body)
                MutableHeaders(raw=start["headers"])["content-length"] = str(len(body))
            await send(start)
            await send({"type": "http.response.body", "body": body})

        await self.app(scope, receive, masking_send)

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
            await asyncio.to_thread(forget_agent, component_id)
