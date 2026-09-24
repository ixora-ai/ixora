"""``/toolkits`` routes: external MCP servers agents can call.

Every caller sees every definition (never a header value). Anyone adds a
toolkit and owns it (403 ``member_toolkits_disabled`` for a member when
``IXORA_MEMBER_TOOLKITS`` is off); the owner or an admin changes or removes it
(403 ``not_toolkit_owner``); only an admin shares one (403 ``admin_required``).
Header values go in and never come out. ``web`` is built in: adding that name
is ``toolkit_name_reserved`` (409), changing or removing it ``toolkit_builtin``
(409).

Other refusals: a URL a toolkit may not reach is ``toolkit_url_refused`` (400);
a new URL without every header value ``toolkit_headers_required`` (400); a
toolkit a current agent config uses ``toolkit_in_use`` (409); a header value
that no longer decrypts ``credential_unreadable`` (409); testing a disabled
owner's toolkit ``toolkit_owner_disabled`` (409); a server that cannot list its
tools ``toolkit_unreachable`` (400, like a connection's ``signon_failed``: a 5xx
would make clients retry and reveal the header values again).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import asdict
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from toolkits.service import (
    DEFAULT_TIMEOUT,
    WEB_ID,
    AdminRequired,
    HeadersRequired,
    InvalidToolkit,
    MemberToolkitsDisabled,
    NotToolkitOwner,
    TestResult,
    Toolkit,
    ToolkitBuiltin,
    ToolkitInUse,
    ToolkitNameReserved,
    ToolkitNameTaken,
    ToolkitNotFound,
    ToolkitOwnerDisabled,
    ToolkitUnreachable,
    get_toolkits_service,
)
from toolkits.ssrf import UrlRefused
from vault import VaultError, VaultUnavailable

_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    InvalidToolkit: (422, "invalid_toolkit"),
    ToolkitNotFound: (404, "toolkit_not_found"),
    ToolkitNameTaken: (409, "toolkit_name_taken"),
    ToolkitNameReserved: (409, "toolkit_name_reserved"),
    ToolkitBuiltin: (409, "toolkit_builtin"),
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


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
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
    shared: bool = Field(default=False, description="Every agent may use it (admin).")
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
    shared: bool | None = None
    headers: dict[str, SecretStr] = Field(
        default={}, description="Header values to set or replace."
    )
    remove_headers: list[str] = []


class ToolkitResponse(BaseModel):
    id: str | None
    name: str
    owner: str | None = Field(description="null for a built-in toolkit")
    builtin: bool
    url: str
    host: str
    transport: str
    include_tools: list[str] | None
    exclude_tools: list[str]
    confirm: list[str]
    tool_name_prefix: str | None
    timeout_seconds: int | None
    shared: bool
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
    toolkit_id = WEB_ID if toolkit.id is None else toolkit.id
    agents = get_toolkits_service().used_by(toolkit_id)
    return {**_public(toolkit), "agents": agents}


@toolkits_router.get("", response_model=list[ToolkitResponse])
def list_toolkits() -> list[dict[str, Any]]:
    """Every toolkit on the instance: ``web`` first, then by name."""
    return [_public(t) for t in get_toolkits_service().list()]


@toolkits_router.post("", status_code=201, response_model=ToolkitResponse)
def add_toolkit(
    body: AddBody, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    """Store an MCP server the caller owns; header values go to the vault."""
    return _public(
        get_toolkits_service().add(
            principal,
            name=body.name,
            url=body.url,
            transport=body.transport,
            include_tools=body.include_tools,
            exclude_tools=body.exclude_tools,
            confirm=body.confirm,
            tool_name_prefix=body.tool_name_prefix,
            timeout_seconds=body.timeout_seconds,
            shared=body.shared,
            headers=body.headers,
        )
    )


@toolkits_router.post("/{name}/test", response_model=TestResponse)
async def test_toolkit(
    name: str, principal: Principal = Depends(current_principal)
) -> TestResult:
    """Connect, list the server's tools through the stored filters, and close."""
    return await get_toolkits_service().test(principal, name)


@toolkits_router.get("/{name}", response_model=ToolkitDetail)
def get_toolkit(name: str) -> dict[str, Any]:
    return _detail(get_toolkits_service().get(name))


@toolkits_router.patch("/{name}", response_model=ToolkitResponse)
def update_toolkit(
    name: str, body: UpdateBody, principal: Principal = Depends(current_principal)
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
            changes=changes,
            headers=body.headers,
            remove_headers=body.remove_headers,
        )
    )


@toolkits_router.delete("/{name}", status_code=204)
def remove_toolkit(
    name: str, principal: Principal = Depends(current_principal)
) -> Response:
    """Delete the toolkit and its header values; 409 while an agent uses it."""
    get_toolkits_service().remove(principal, name)
    return Response(status_code=204)
