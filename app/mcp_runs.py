"""The run tools of the MCP server: ``run_agent``, ``run_team``, ``get_run``.

agno's own ``run_agent`` and ``run_team`` hold the call open until the run
ends, which a client with a short tool timeout gives up on. Ixora serves tools
of the same names with one more argument, ``background``:

- ``background=true`` (the default): the run goes on the durable queue, or in
  this process when the queue is off. The call waits
  :data:`~app.queued_runs.WAIT_SECONDS` for it. A run that has stopped by then
  returns its result, as an ordinary call does; one that has not returns its
  ``run_id``, and ``get_run`` waits for it the same way. A client that
  supports MCP Tasks gets the run of an agent as a task instead.
- ``background=false``: the call waits until the run ends, as agno's tools do.

``continue_run`` stays agno's, held to the same wait (:class:`_BoundedContinue`).
``run_workflow`` and ``cancel_run`` are agno's, unchanged.

:func:`run_functions` returns the run function of each kind for an AgentOS,
which the two run tools call: a tool of another name that runs one agent or
team calls the same function with that component's id.

:func:`install` (:func:`app.factory.create_agent_os`) wraps ``agno.os.mcp.build_mcp_server``,
because ``MCPConfig(tools=...)`` refuses the name of a built-in tool and takes
no task support. The gates are agno's own helpers, against the REST route each
call stands for. They are private: the import below stops the boot when agno
renames one, and so does :func:`install` for what it patches.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Annotated, Any, Literal

from agno.agent import Agent
from agno.db.base import ComponentType, SessionType
from agno.os import mcp as agno_mcp
from agno.os import mcp_elicitation, mcp_results
from agno.os.job_queue import (
    _new_queued_run_id,
    aaccept_queued_run,
    component_is_queueable,
    get_active_queue_worker,
    payload_is_queueable,
    resolve_queue_scope,
)
from agno.os.mcp import (
    _answer_paused_run,
    _answers_for,
    _assert_session_writable_mcp,
    _detached_trace_context,
    _finish_run,
    _keep_until_done,
    _make_run_ownership_verifier,
    _report_progress,
    _request_state,
    _require_tool_scopes,
    _resolve_run_component,
    _resolve_user_id,
    _run_agentic_component,
    _run_is_stored,
    _RunMessage,
    _RunSessionId,
    _scoped_caller_user_id,
    _session_id_or_new,
    _started_as_task,
    _task_support,
    _tasks_enabled,
)
from agno.os.mcp_results import build_run_tool_result
from agno.team import Team
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import Tool, ToolResult
from pydantic import Field

from app import queued_runs
from app.queued_runs import RunNotFound, is_live, settled

if TYPE_CHECKING:
    from agno.os import AgentOS

Kind = Literal["agents", "teams"]
#: ``(component_id, message, ctx, background, session_id)`` to the tool result.
RunFunction = Callable[[str, str, Context, bool, str | None], Awaitable[Any]]

#: What a client reads about ``background``, on every tool that runs something.
BACKGROUND_DESCRIPTION = (
    "Leave this out unless the person asked for a synchronous run. By default "
    "(true) a run that ends within about 20 seconds still returns its result in "
    "this call; a longer one returns its run_id, and get_run returns the "
    "result. false: the call blocks until the run ends, however long that takes, "
    "and a client can time out first."
)
Background = Annotated[bool, Field(description=BACKGROUND_DESCRIPTION)]

_SESSIONS = {"agents": SessionType.AGENT, "teams": SessionType.TEAM}
_ID_KEYS = {"agents": "agent_id", "teams": "team_id"}

_RUNS = {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True}
_READS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_STILL_RUNNING = (
    "A result with status RUNNING is not an answer yet: call get_run with its "
    "ids until the run ends, and do not start the run again."
)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


def still_running(
    run_id: str, session_id: str | None, owner: dict[str, str]
) -> ToolResult:
    """The result of a call whose run has not stopped yet. ``owner`` is the
    ``agent_id`` or ``team_id`` that ``get_run`` takes."""
    ids = {"run_id": run_id, "session_id": session_id, **owner}
    text = (
        "The run is still going. Call get_run with "
        + ", ".join(f'{key} "{value}"' for key, value in ids.items())
        + " to wait for its result, or cancel_run to stop it. Do not start it again."
    )
    return ToolResult(
        content=text,
        structured_content={**ids, "status": "RUNNING", "content": text},
    )


def _or_still_running(result: Any, owner: dict[str, str]) -> Any:
    """``result``, or :func:`still_running` when it is of a run that a queue
    worker is still continuing (:func:`app.run_claims.claimed`)."""
    run = getattr(result, "structured_content", None) or {}
    if not is_live(run.get("status")):
        return result
    return still_running(run["run_id"], run.get("session_id"), owner)


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def run_functions(os: AgentOS) -> dict[Kind, RunFunction]:
    """The run function of agents and of teams, for ``os``: what ``run_agent``
    and ``run_team`` call. Each checks the caller's run scope on the component,
    and that the session is the caller's."""

    def bound(kind: Kind) -> RunFunction:
        async def run(
            component_id: str,
            message: str,
            ctx: Context,
            background: bool = True,
            session_id: str | None = None,
        ) -> Any:
            return await _run(
                os, kind, component_id, message, ctx, background, session_id
            )

        return run

    return {"agents": bound("agents"), "teams": bound("teams")}


async def _run(
    os: AgentOS,
    kind: Kind,
    component_id: str,
    message: str,
    ctx: Context,
    background: bool,
    session_id: str | None,
) -> Any:
    owner = {_ID_KEYS[kind]: component_id}
    mode = _result_mode(os)
    if (
        kind == "agents"
        and (answered := _answers_for(ctx, ComponentType.AGENT, component_id))
        is not None
    ):
        # The client calls again with its user's answers to the paused run.
        return _or_still_running(
            await _answer_paused_run(
                ctx, os, ComponentType.AGENT, component_id, answered, mode
            ),
            owner,
        )
    await _require_tool_scopes("POST", f"/{kind}/{component_id}/runs")
    user_id = _resolve_user_id(None)
    component = await _resolve_run_component(
        os, kind, component_id, user_id=user_id, session_id=session_id
    )
    session_id = _session_id_or_new(session_id)
    await _assert_session_writable_mcp(
        os, component, session_id, user_id, _SESSIONS[kind]
    )
    run: Any
    if background:
        if not isinstance(component, (Agent, Team)) or not _run_is_stored(component):
            raise ToolError(
                f"{component_id!r} cannot run in the background: its runs are not "
                "stored here. Call again with background=false."
            )
        if isinstance(component, Agent) and await _started_as_task(
            os,
            ComponentType.AGENT,
            component_id,
            component,
            message,
            user_id,
            session_id,
        ):
            return ToolResult(content="")  # the task takes the place of this result
        run_id = await _start(
            os, kind, component_id, component, message, user_id, session_id
        )
        await _report_progress(
            ctx, 0.0, f"Started: run_id {run_id}, session_id {session_id}"
        )
        run = await settled(component, run_id, session_id, user_id)
        if run is None:
            return still_running(run_id, session_id, owner)
    else:
        label = f"{'Agent' if kind == 'agents' else 'Team'} {component.name or component_id}"
        run = await _run_agentic_component(
            ctx, component, message, user_id, session_id, label=label
        )
    if kind == "agents":
        # Asks the client's user about a pause, when the client can.
        return _or_still_running(
            await _finish_run(
                ctx,
                os,
                ComponentType.AGENT,
                component_id,
                component,
                run,
                user_id,
                mode,
            ),
            owner,
        )
    return build_run_tool_result(run, mode)


async def _start(
    os: AgentOS,
    kind: Kind,
    component_id: str,
    component: Agent | Team,
    message: str,
    user_id: str | None,
    session_id: str,
) -> str:
    """Start the run in the background, as ``POST .../runs`` with
    ``background=true`` does, and return its id."""
    roster: Any = os.agents if kind == "agents" else os.teams
    worker = get_active_queue_worker()
    payload: dict[str, Any] = {"input": message, "kwargs": {}}
    if (
        worker is None
        or not component_is_queueable(component, component_id, roster, os.db)
        or not payload_is_queueable(payload)
    ):
        with _detached_trace_context():
            run = await component.arun(  # type: ignore[misc]
                message, user_id=user_id, session_id=session_id, background=True
            )
        return str(run.run_id)
    run_id = _new_queued_run_id()
    payload["scope"] = resolve_queue_scope(
        component_id,
        roster,
        os.db,
        _scoped_caller_user_id(),
        None,
        state=_request_state(),
        context_user_id=user_id,
        session_id=session_id,
    )
    accepted = await aaccept_queued_run(
        worker,
        component,
        "agent" if kind == "agents" else "team",
        str(component.id or component_id),
        run_id=run_id,
        session_id=session_id,
        user_id=user_id,
        payload=payload,
    )
    if not accepted["accepted"]:
        reason = accepted["reason"]
        if reason == "queue_full":
            reason = "the job queue is full"
        raise ToolError(f"The run was not started: {reason}. Try again later.")
    return run_id


async def _get_run(
    os: AgentOS,
    run_id: str,
    session_id: str,
    agent_id: str | None,
    team_id: str | None,
) -> ToolResult:
    if bool(agent_id) == bool(team_id):
        raise ToolError("Provide exactly one of agent_id and team_id.")
    kind: Kind = "agents" if agent_id else "teams"
    component_id = str(agent_id or team_id)
    # The REST read of a run asks both: the read scope of its route, and the
    # run scope.
    await _require_tool_scopes("GET", f"/{kind}/{component_id}/runs/{run_id}")
    await _require_tool_scopes("POST", f"/{kind}/{component_id}/runs")
    component = await _resolve_run_component(
        os,
        kind,
        component_id,
        user_id=None,
        session_id=session_id,
        strict=False,
        published_only=False,
    )
    await _make_run_ownership_verifier(os)(
        component, kind, component_id, session_id, run_id
    )
    try:
        run = await settled(component, run_id, session_id, _scoped_caller_user_id())
    except RunNotFound as exc:
        raise ToolError(f"{exc} of {_ID_KEYS[kind]} {component_id!r}.") from None
    if run is None:
        return still_running(run_id, session_id, {_ID_KEYS[kind]: component_id})
    return build_run_tool_result(run, _result_mode(os))


def _result_mode(os: AgentOS) -> str:
    config = os.mcp_config
    return config.result_mode if config is not None else "trimmed"


class _BoundedContinue(Middleware):
    """Holds agno's ``continue_run`` to the wait of the run tools: a continue
    that takes longer returns the run's ids for ``get_run``, and goes on."""

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        if context.message.name != "continue_run":
            return await call_next(context)
        arguments = context.message.arguments or {}
        owner = {k: arguments[k] for k in _ID_KEYS.values() if arguments.get(k)}
        if not owner:  # a workflow run, which get_run does not read
            return await call_next(context)
        call = asyncio.ensure_future(call_next(context))
        try:
            await asyncio.wait({call}, timeout=queued_runs.WAIT_SECONDS)
        except asyncio.CancelledError:
            # agno decides what the end of the call means for the run.
            call.cancel()
            raise
        if call.done():
            return _or_still_running(call.result(), owner)
        _keep_until_done(call)
        return still_running(arguments["run_id"], arguments.get("session_id"), owner)


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------


def _add_tools(mcp: FastMCP, os: AgentOS) -> None:
    """Add the three tools to the server."""
    run = run_functions(os)

    async def run_agent(
        agent_id: Annotated[
            str,
            Field(
                description="ID of the agent to run, returned by get_agentos_config."
            ),
        ],
        message: _RunMessage,
        ctx: Context,
        background: Background = True,
        session_id: _RunSessionId = None,
    ) -> ToolResult:
        return await run["agents"](agent_id, message, ctx, background, session_id)

    async def run_team(
        team_id: Annotated[
            str,
            Field(description="ID of the team to run, returned by get_agentos_config."),
        ],
        message: _RunMessage,
        ctx: Context,
        background: Background = True,
        session_id: _RunSessionId = None,
    ) -> ToolResult:
        return await run["teams"](team_id, message, ctx, background, session_id)

    async def get_run(
        run_id: Annotated[str, Field(description="ID of the run.")],
        session_id: Annotated[str, Field(description="ID of the run's session.")],
        agent_id: Annotated[
            str | None, Field(description="ID of the agent, for a run of an agent.")
        ] = None,
        team_id: Annotated[
            str | None, Field(description="ID of the team, for a run of a team.")
        ] = None,
    ) -> ToolResult:
        return await _get_run(os, run_id, session_id, agent_id, team_id)

    paused = agno_mcp._PAUSED_SENTENCE
    tools: list[tuple[Any, str, str, dict[str, bool], dict[str, Any]]] = [
        (
            run_agent,
            "Run Agent",
            f"Run an agent with a message and get its answer. {_STILL_RUNNING} {paused}",
            _RUNS,
            _task_support(_tasks_enabled(os)),
        ),
        (
            run_team,
            "Run Team",
            f"Run a team of agents with a message and get its answer. {_STILL_RUNNING} {paused}",
            _RUNS,
            {},
        ),
        (
            get_run,
            "Get Run",
            "Get the result of a run that run_agent, run_team or continue_run "
            "started. Waits about 20 seconds for a run that is still going, "
            f"then says so: call again. {paused}",
            _READS,
            {},
        ),
    ]
    for function, title, description, hints, options in tools:
        mcp.add_tool(
            Tool.from_function(
                function,
                title=title,
                description=description,
                annotations=hints,  # type: ignore[arg-type]
                tags={"core"},
                output_schema=None,
                **options,
            )
        )


# What agno shows a person of a call that waits for approval, cut at 300
# characters by default: the end of a statement decides what it does.
_ARGUMENT_LIMITS = (
    (mcp_elicitation, "_ARGS_LIMIT"),
    (mcp_results, "_WAITING_ARGS_LIMIT"),
)


def install() -> None:
    """Serve the run tools on every MCP server agno builds, and show the whole
    of a call that waits for approval. Stops the boot when agno no longer has
    what this replaces."""
    for module, name in _ARGUMENT_LIMITS:
        if not isinstance(getattr(module, name, None), int):
            raise RuntimeError(
                f"agno's {module.__name__}.{name} is gone: an approval prompt "
                "could hide part of the call it asks about (app.mcp_runs)"
            )
        setattr(module, name, sys.maxsize)
    build = agno_mcp.build_mcp_server
    if getattr(build, "__ixora_run_tools__", False):
        return
    if "build_mcp_server" not in inspect.unwrap(
        agno_mcp.get_mcp_server
    ).__code__.co_names or not {
        "run_agent",
        "run_team",
        "continue_run",
    } <= set(agno_mcp._BUILTIN_TOOL_NAMES):
        raise RuntimeError(
            "agno's MCP server is built another way: its run tools would not be "
            "Ixora's (app.mcp_runs)"
        )

    # Imported here: app.mcp_tools takes its run functions from this module.
    from app.mcp_tools.server import attach

    def build_mcp_server(os: AgentOS) -> FastMCP:
        mcp = build(os)
        config = os.mcp_config
        if config is not None and config.default_tools:
            for name in ("run_agent", "run_team"):
                mcp.local_provider.remove_tool(name)
            _add_tools(mcp, os)
            mcp.add_middleware(_BoundedContinue())
            attach(mcp, os)
        return mcp

    build_mcp_server.__ixora_run_tools__ = True  # type: ignore[attr-defined]
    setattr(agno_mcp, "build_mcp_server", build_mcp_server)  # noqa: B010
