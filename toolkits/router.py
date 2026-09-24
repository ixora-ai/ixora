"""``/toolkits`` routes: external MCP servers agents can call.

A toolkit lives in a scope (:mod:`toolkits.service`). A list shows the
built-in toolkits (``web``, and ``slack`` while ``SLACK_TOKEN`` is set), the
instance toolkits, and the caller's personal ones (an admin adds
``?all=true`` for everyone's); a name resolves for the caller, their personal
toolkit first, then the instance one, then the built-in one. ``?scope=``
picks a scope and ``?owner=`` (admin only) addresses another person's
personal toolkit; another person's personal toolkit is 404 to a member, never
403.

Anyone adds a personal toolkit (403 ``member_toolkits_disabled`` for a member
when ``IXORA_MEMBER_TOOLKITS`` is off); only admins add, change, or remove an
instance one (403 ``admin_required``). Only its owner changes a personal
toolkit, and the owner or an admin removes it (403 ``not_toolkit_owner``).
Header values go in and never come out. ``web`` and ``slack`` are built in:
adding either name is ``toolkit_name_reserved`` (409), changing or removing
one ``toolkit_builtin`` (409), and reading or testing ``slack`` without
``SLACK_TOKEN`` ``toolkit_not_configured`` (409).

Other refusals: a URL a toolkit may not reach is ``toolkit_url_refused`` (400);
a new URL without every header value ``toolkit_headers_required`` (400); a
toolkit a current agent config uses ``toolkit_in_use`` (409); a header value
that no longer decrypts ``credential_unreadable`` (409); testing a disabled
owner's personal toolkit ``toolkit_owner_disabled`` (409); a server that
cannot list its tools ``toolkit_unreachable`` (400, like a connection's
``signon_failed``: a 5xx would make clients retry and reveal the header values
again).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from toolkits.service import (
    BUILTIN_IDS,
    DEFAULT_TIMEOUT,
    AdminRequired,
    HeadersRequired,
    InvalidToolkit,
    MemberToolkitsDisabled,
    NotToolkitOwner,
    OwnerNeedsPersonal,
    TestResult,
    Toolkit,
    ToolkitBuiltin,
    ToolkitInUse,
    ToolkitNameReserved,
    ToolkitNameTaken,
    ToolkitNotConfigured,
    ToolkitNotFound,
    ToolkitOwnerDisabled,
    ToolkitUnreachable,
    get_toolkits_service,
)
from toolkits.ssrf import UrlRefused
from vault import VaultError, VaultUnavailable

_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    InvalidToolkit: (422, "invalid_toolkit"),
    OwnerNeedsPersonal: (422, "invalid_request"),
    ToolkitNotFound: (404, "toolkit_not_found"),
    ToolkitNameTaken: (409, "toolkit_name_taken"),
    ToolkitNameReserved: (409, "toolkit_name_reserved"),
    ToolkitBuiltin: (409, "toolkit_builtin"),
    ToolkitNotConfigured: (409, "toolkit_not_configured"),
    NotToolkitOwner: (403, "not_toolkit_owner"),
    AdminRequired: (403, "admin_required"),
    MemberToolkitsDisabled: (403, "member_toolkits_disabled"),
    HeadersRequired: (400, "toolkit_headers_required"),
    ToolkitInUse: (409, "toolkit_in_use"),
    ToolkitOwnerDisabled: (409, "toolkit_owner_disabled"),
    ToolkitUnreachable: (400, "toolkit_unreachable"),
    UrlRefused: (400, "toolkit_url_refused"),
    VaultUnavailable: (503, "vault_unavailable"),
    VaultError: (409, "credential_unreadable"),
}


def _refusal(exc: Exception) -> ApiError:
    # The most specific entry: VaultUnavailable is also a VaultError.
    status, error_id = next(
        _REFUSALS[cls] for cls in type(exc).__mro__ if cls in _REFUSALS
    )
    extra: dict[str, Any] = {}
    if isinstance(exc, ToolkitNameTaken):
        extra["owner"] = exc.owner
    elif isinstance(exc, ToolkitInUse):
        extra["agents"] = exc.agent_ids
    return ApiError(status, error_id, str(exc), **extra)


class _ToolkitsRoute(ApiRoute):
    """Also answers the service's refusals with their status and body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except tuple(_REFUSALS) as exc:
                return _refusal(exc).response()

        return route_handler


toolkits_router = APIRouter(
    prefix="/toolkits",
    tags=["toolkits"],
    route_class=_ToolkitsRoute,
    dependencies=[Depends(current_principal)],
)


Scope = Literal["personal", "instance", "builtin"]
_SCOPE = Query(
    default=None,
    description="Only this scope (a name otherwise resolves personal → instance → builtin).",
)
_OWNER = Query(
    default=None,
    description="Another person's personal toolkit (admin only; implies scope=personal).",
)


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    scope: Literal["personal", "instance"] = Field(
        default="personal",
        description="personal (yours) or instance (every agent may use it; admin only).",
    )
    transport: str = "streamable-http"
    include_tools: list[str] | None = Field(
        default=None, description="Only these tools; null = every tool."
    )
    exclude_tools: list[str] = []
    confirm: list[str] = Field(
        default=[], description="Tools that pause the run for approval."
    )
    tool_name_prefix: str | None = Field(
        default=None,
        description='Prefix of the tool names agents see; null = the name, "" = none.',
    )
    timeout_seconds: int = DEFAULT_TIMEOUT
    headers: dict[str, SecretStr] = Field(
        default={}, description="Header values, stored in the vault; never returned."
    )


class UpdateBody(BaseModel):
    """Only the fields sent change (``model_fields_set``)."""

    model_config = ConfigDict(extra="forbid")

    url: str | None = None
    transport: str | None = None
    include_tools: list[str] | None = None
    exclude_tools: list[str] | None = None
    confirm: list[str] | None = None
    tool_name_prefix: str | None = None
    timeout_seconds: int | None = None
    headers: dict[str, SecretStr] = Field(
        default={}, description="Header values to set or replace."
    )
    remove_headers: list[str] = []


class ToolkitResponse(BaseModel):
    id: str | None
    name: str
    scope: Scope
    owner: str | None = Field(
        description="The person whose personal toolkit it is; null in other scopes"
    )
    added_by: str | None = Field(
        description="Who added an instance toolkit; null in other scopes"
    )
    builtin: bool
    url: str
    host: str
    transport: str | None = Field(description="null for slack, not an MCP server")
    include_tools: list[str] | None
    exclude_tools: list[str]
    confirm: list[str]
    tool_name_prefix: str | None
    timeout_seconds: int | None
    header_names: list[str]
    created_at: datetime | None
    updated_at: datetime | None


class ToolkitDetail(ToolkitResponse):
    agents: list[str] = Field(
        description="Agents whose current config uses the toolkit."
    )


class TestedToolResponse(BaseModel):
    name: str
    agent_name: str = Field(description="The name agents call it by (prefixed).")
    description: str
    confirm: bool


class TestResponse(BaseModel):
    name: str
    host: str
    tools: list[TestedToolResponse]
    missing: list[str] = Field(
        description="Tools the filters name that the server does not offer."
    )


def _public(toolkit: Toolkit) -> dict[str, Any]:
    body = asdict(toolkit)
    body["id"] = None if toolkit.id is None else str(toolkit.id)
    return body


def _detail(toolkit: Toolkit) -> dict[str, Any]:
    toolkit_id = BUILTIN_IDS[toolkit.name] if toolkit.id is None else toolkit.id
    agents = get_toolkits_service().used_by(toolkit_id)
    return {**_public(toolkit), "agents": agents}


@toolkits_router.get("", response_model=list[ToolkitResponse])
def list_toolkits(
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
    all: bool = Query(  # noqa: A002 — the query parameter's name
        default=False, description="Every person's personal toolkits too (admin only)."
    ),
) -> list[dict[str, Any]]:
    """The built-in toolkits first, then the instance toolkits and the
    caller's personal ones, by name."""
    return [
        _public(t)
        for t in get_toolkits_service().list(
            principal, scope=scope, owner=owner, everyone=all
        )
    ]


@toolkits_router.post("", status_code=201, response_model=ToolkitResponse)
def add_toolkit(
    body: AddBody, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    """Store an MCP server in the caller's personal scope, or the instance
    scope (admin); header values go to the vault."""
    return _public(
        get_toolkits_service().add(
            principal,
            name=body.name,
            url=body.url,
            scope=body.scope,
            transport=body.transport,
            include_tools=body.include_tools,
            exclude_tools=body.exclude_tools,
            confirm=body.confirm,
            tool_name_prefix=body.tool_name_prefix,
            timeout_seconds=body.timeout_seconds,
            headers=body.headers,
        )
    )


@toolkits_router.post("/{name}/test", response_model=TestResponse)
async def test_toolkit(
    name: str,
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
) -> TestResult:
    """Connect, list the server's tools through the stored filters, and close."""
    return await get_toolkits_service().test(principal, name, scope=scope, owner=owner)


@toolkits_router.get("/{name}", response_model=ToolkitDetail)
def get_toolkit(
    name: str,
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
) -> dict[str, Any]:
    return _detail(
        get_toolkits_service().get(principal, name, scope=scope, owner=owner)
    )


@toolkits_router.patch("/{name}", response_model=ToolkitResponse)
def update_toolkit(
    name: str,
    body: UpdateBody,
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
) -> dict[str, Any]:
    """Change the fields sent; a new ``url`` needs every header value again."""
    changes = {
        key: getattr(body, key)
        for key in body.model_fields_set - {"headers", "remove_headers"}
    }
    return _public(
        get_toolkits_service().update(
            principal,
            name,
            scope=scope,
            owner=owner,
            changes=changes,
            headers=body.headers,
            remove_headers=body.remove_headers,
        )
    )


@toolkits_router.delete("/{name}", status_code=204)
def remove_toolkit(
    name: str,
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
) -> Response:
    """Delete the toolkit and its header values; 409 while an agent uses it."""
    get_toolkits_service().remove(principal, name, scope=scope, owner=owner)
    return Response(status_code=204)
