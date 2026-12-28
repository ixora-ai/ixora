"""The published tools on the live MCP server.

agno fixes its tools when the server is built. FastMCP asks a provider for
tools on every request, so :func:`attach` adds one that reads
``ixora.mcp_tools`` each time, and a middleware that hides and refuses the
built-in tools while the switch is off, on the MCP transport and on agno's
HTTP tool runner (``/mcp/server/tools/{name}/run``) alike.

The server card (``GET /mcp/server-card``) is public and lists the server's
tools: a request without a signed-in caller gets no published tool, so the
card never names an agent.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from agno.os.mcp import _RunMessage, _RunSessionId, _task_support, _tasks_enabled
from fastmcp import Context, FastMCP
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.dependencies import get_http_request
from fastmcp.server.middleware import Middleware
from fastmcp.server.providers import Provider
from fastmcp.tools import Tool
from fastmcp.tools.base import ToolResult
from mcp_types import ToolAnnotations

from app.mcp_runs import Background, run_functions
from app.mcp_tools.service import RUN_TOOLS, PublishedTool, get_mcp_tools
from auth.context import caller_scopes

if TYPE_CHECKING:
    from agno.os import AgentOS

# Sent in place of ``app.factory.MCP_INSTRUCTIONS`` while the built-in tools
# are off.
PUBLISHED_INSTRUCTIONS = (
    "Each tool runs one Ixora agent or team on your message and returns its answer. "
    "A run that is still going returns its run_id and session_id: call get_run with "
    "them to wait for the answer; do not start it again. "
    "A run that returns PAUSED waits for a decision on a tool call: resolve its "
    "requirements and call continue_run. cancel_run stops a run. "
    "Pass a result's session_id to a tool to continue that conversation."
)

# The argument of a run tool that names each kind.
_TARGETS = {"agent_id": "agent", "team_id": "team", "workflow_id": "workflow"}


def _scopes() -> list[str]:
    """The scopes the request's caller acts with; none for a public request."""
    try:
        return caller_scopes(get_http_request().state)
    except RuntimeError:
        return []


async def builtin_names(server: FastMCP) -> frozenset[str]:
    """The tools the server was built with: agno's and ixora's own."""
    return frozenset(t.name for t in await server.local_provider.list_tools())


class PublishedTools(Provider):
    """The caller's published tools, read on each request."""

    def __init__(self, build: Callable[[PublishedTool], Tool]) -> None:
        super().__init__()
        self._build = build

    async def _visible(self, name: str | None = None) -> list[Tool]:
        if not (scopes := _scopes()):
            return []
        tools = await asyncio.to_thread(get_mcp_tools().visible, scopes, name)
        return [self._build(tool) for tool in tools]

    async def _list_tools(self) -> Sequence[Tool]:
        return await self._visible()

    async def _get_tool(self, name: str, version: Any = None) -> Tool | None:
        return next(iter(await self._visible(name)), None)


class BuiltinSwitch(Middleware):
    """While the switch is off, only the published tools and
    :data:`RUN_TOOLS`, these for runs of published agents and teams only."""

    def __init__(self, server: FastMCP) -> None:
        self._server = server

    @staticmethod
    async def _off() -> bool:
        return not await asyncio.to_thread(get_mcp_tools().builtin_enabled)

    async def on_initialize(self, context: Any, call_next: Any) -> Any:
        return await self._instructed(await call_next(context))

    async def on_discover(self, context: Any, call_next: Any) -> Any:
        return await self._instructed(await call_next(context))

    async def _instructed(self, result: Any) -> Any:
        if result is not None and await self._off():
            return result.model_copy(update={"instructions": PUBLISHED_INSTRUCTIONS})
        return result

    async def on_list_tools(self, context: Any, call_next: Any) -> Sequence[Tool]:
        tools: Sequence[Tool] = await call_next(context)
        if not await self._off():
            return tools
        hidden = await builtin_names(self._server) - RUN_TOOLS
        return [tool for tool in tools if tool.name not in hidden]

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        name = context.message.name
        if name in await builtin_names(self._server) and await self._off():
            if name not in RUN_TOOLS:
                raise NotFoundError(f"Unknown tool: {name!r}")
            arguments = context.message.arguments or {}
            targets = [
                (kind, arguments[key])
                for key, kind in _TARGETS.items()
                if arguments.get(key)
            ]
            if len(targets) != 1 or not await asyncio.to_thread(
                get_mcp_tools().is_published, *targets[0]
            ):
                raise ToolError(
                    f"{name} works only on runs of the agents and teams served here "
                    "as tools."
                )
        return await call_next(context)


def attach(server: FastMCP, os: AgentOS) -> None:
    """Serve the published tools of ``os`` on ``server``. Each runs what
    ``run_agent`` or ``run_team`` runs."""
    runners = run_functions(os)

    def build(tool: PublishedTool) -> Tool:
        agent = tool.kind == "agent"
        runner = runners["agents" if agent else "teams"]
        component_id = tool.component_id

        async def run(
            message: _RunMessage,
            ctx: Context,
            background: Background = True,
            session_id: _RunSessionId = None,
        ) -> ToolResult:
            return await runner(component_id, message, ctx, background, session_id)

        # Only an agent's run is an MCP task, as in app.mcp_runs.
        options: dict[str, Any] = _task_support(_tasks_enabled(os)) if agent else {}
        return Tool.from_function(
            run,
            name=tool.name,
            description=tool.description,
            output_schema=None,
            annotations=ToolAnnotations(
                readOnlyHint=False, destructiveHint=True, openWorldHint=True
            ),
            **options,
        )

    server.add_provider(PublishedTools(build))
    server.add_middleware(BuiltinSwitch(server))
