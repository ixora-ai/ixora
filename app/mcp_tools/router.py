"""Routes for the agents and teams published as MCP tools
(:mod:`app.mcp_tools.service`).

``GET /mcp-tools`` answers any caller with the tools it may run. The writes
need ``components:write`` and the agent's or team's owner, or an admin; the
built-in switch needs ``config:write``. Every change applies to the next MCP
request, without a restart, and leaves a row on the auth audit trail.

Refusals: ``agent_not_found``, ``team_not_found``, ``mcp_tool_not_found``
(404), ``not_agent_owner`` (403), ``mcp_tool_exists``, ``mcp_tool_name_taken``
(409), ``mcp_tool_name_invalid``, ``description_required`` (422).
"""

from __future__ import annotations

from datetime import datetime

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.errors import ApiError, ApiRoute
from app.mcp_tools.server import builtin_names
from app.mcp_tools.service import (
    NAME_PATTERN,
    RUN_TOOLS,
    PublishedTool,
    ToolKind,
    get_mcp_tools,
)
from auth.context import caller_scopes
from auth.dependencies import current_principal
from auth.principals import Principal

# The ``app.state`` key of the instance's AgentOS (``app.factory.create_agent_os``
# sets it), which builds its MCP app after the routes are added.
AGENT_OS = "ixora_agent_os"

mcp_tools_router = APIRouter(
    tags=["mcp"], route_class=ApiRoute, dependencies=[Depends(current_principal)]
)

_DESCRIPTION_MAX = 2000


class AddTool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ToolKind
    component_id: str = Field(min_length=1, description="The agent's or team's id.")
    name: str | None = Field(
        default=None, description="The tool's name; the component's id when left out."
    )
    description: str | None = Field(
        default=None,
        max_length=_DESCRIPTION_MAX,
        description="What clients are shown; the component's own when left out.",
    )


class UpdateTool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(default="", pattern=NAME_PATTERN)
    description: str | None = Field(
        default=None,
        max_length=_DESCRIPTION_MAX,
        description="null: show the component's own again.",
    )


class ToolInfo(BaseModel):
    name: str
    kind: ToolKind
    component_id: str
    description: str
    # False: the description is the component's own, and follows it.
    description_set: bool
    added_by: str | None
    created_at: datetime
    updated_at: datetime


class BuiltinTool(BaseModel):
    name: str
    served: bool


class McpTools(BaseModel):
    builtin_enabled: bool
    builtin: list[BuiltinTool]
    tools: list[ToolInfo]


class BuiltinSwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def _info(tool: PublishedTool) -> ToolInfo:
    return ToolInfo(
        name=tool.name,
        kind=tool.kind,
        component_id=tool.component_id,
        description=tool.description,
        description_set=bool(tool.custom_description),
        added_by=tool.added_by,
        created_at=tool.created_at,
        updated_at=tool.updated_at,
    )


async def _builtin(request: Request) -> frozenset[str]:
    """The names of the server's built-in tools."""
    mcp_app = getattr(request.app.state, AGENT_OS)._mcp_app
    if mcp_app is None:
        raise ApiError(409, "mcp_disabled", "This instance serves no MCP server.")
    return await builtin_names(mcp_app.state.fastmcp_server)


@mcp_tools_router.get("/mcp-tools", response_model=McpTools)
async def list_mcp_tools(
    request: Request, builtin: frozenset[str] = Depends(_builtin)
) -> McpTools:
    """The published tools the caller may run, and the built-in ones."""
    service = get_mcp_tools()
    enabled = await run_in_threadpool(service.builtin_enabled)
    tools = await run_in_threadpool(service.visible, caller_scopes(request.state))
    return McpTools(
        builtin_enabled=enabled,
        builtin=[
            BuiltinTool(name=name, served=enabled or name in RUN_TOOLS)
            for name in sorted(builtin)
        ],
        tools=[_info(tool) for tool in tools],
    )


@mcp_tools_router.post("/mcp-tools", response_model=ToolInfo, status_code=201)
def add_mcp_tool(
    body: AddTool,
    request: Request,
    principal: Principal = Depends(current_principal),
    builtin: frozenset[str] = Depends(_builtin),
) -> ToolInfo:
    """Publish an agent or team as a named tool."""
    tool = get_mcp_tools().add(
        principal,
        get_scoped_user_id(request),
        kind=body.kind,
        component_id=body.component_id,
        name=body.name,
        description=(body.description or "").strip() or None,
        reserved=builtin,
    )
    return _info(tool)


@mcp_tools_router.put("/mcp-tools:builtin", status_code=204)
def set_builtin_tools(
    body: BuiltinSwitchBody, principal: Principal = Depends(current_principal)
) -> Response:
    """Serve the built-in tools, or only the published ones."""
    get_mcp_tools().set_builtin(principal, body.enabled)
    return Response(status_code=204)


@mcp_tools_router.patch("/mcp-tools/{name}", response_model=ToolInfo)
def update_mcp_tool(
    name: str,
    body: UpdateTool,
    request: Request,
    builtin: frozenset[str] = Depends(_builtin),
) -> ToolInfo:
    """Rename a tool or change its description."""
    changes: dict[str, str | None] = {}
    if "name" in body.model_fields_set:
        changes["name"] = body.name
    if "description" in body.model_fields_set:
        changes["description"] = (body.description or "").strip() or None
    if not changes:
        raise ApiError(422, "nothing_to_change", "Give a name or a description.")
    return _info(
        get_mcp_tools().update(name, get_scoped_user_id(request), changes, builtin)
    )


@mcp_tools_router.delete("/mcp-tools/{name}", status_code=204)
def remove_mcp_tool(name: str, request: Request) -> Response:
    """Withdraw the tool. Its agent or team stays."""
    get_mcp_tools().remove(name, get_scoped_user_id(request))
    return Response(status_code=204)
