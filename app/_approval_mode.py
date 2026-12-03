"""Run an agent's or a team leader's confirmation-required tools without
pausing when its approval mode is ``bypass`` (:mod:`runtime.approvals`).

agno decides to pause in the model loop by reading ``requires_confirmation``
on the run's own copies of its tools: ``parse_tools`` copies each
``Function`` per run (``Function._per_run_copy``), and
``agno.agent._tools.determine_tools_for_model`` returns those copies. This
patch wraps that function. Every agent run path in ``agno.agent._run`` (run
and arun, streamed or not, and each continue) imports it inside the function
that calls it, so one rebinding of the module attribute covers them all: REST
runs, the background queue, schedules, Company Routines and Tasks, team
members, workflow steps, child runs Ixora Assistant starts with ``run_agent``
or ``run_team``, MCP, and the chat TUI.

After the original returns, for an agent Ixora knows (a code-defined agent,
:func:`runtime.agents.code_components`, or a stored one, which
``app._agent_load`` stamps with :data:`runtime.agents.SURFACE_KEY`), the mode
is read with :func:`runtime.approvals.effective_mode` for the run's
``user_id``; a built-in agent's team-member copy reads the mode of the agent it
copies (:func:`runtime.agents.copied_agent`).

The team seam, ``agno.team._tools._determine_tools_for_model``, is wrapped the
same way: every team run path in ``agno.team._run`` imports it inside the
function that calls it, and ``Team._determine_tools_for_model`` looks it up on
the module. For a team Ixora knows (a code-defined team, or a stored one, which
``app._agent_load`` stamps with :data:`runtime.agents.STORED_TEAM_KEY`), the
leader's own tools follow the instance default
(:meth:`runtime.approvals.ApprovalWiring.default`, rule ``default``): a team
takes no setting of its own. A team agno builds itself (Ixora Assistant, the
``superagent`` team) is neither, so its tools, ``continue_paused_run`` among
them, keep pausing. agno's describe path (``app._describe_no_connect``) builds
the same tool list; the mode is not applied there.

Under ``bypass``, each returned ``Function`` with
``requires_confirmation`` and no ``approval_type`` gets
``requires_confirmation = False`` and a tool hook that logs one
``approval.bypass.call`` line per call: it is this run's copy, so the shared
toolkit, other agents that share it, and later runs are unchanged. A
``Function`` that is the shared one (agno stopped copying) is skipped and
logged as an error. The run records it in
``run_response.metadata["ixora_approval"]`` (``mode`` of the latest segment,
``rule``, and the ``tools`` cleared in any segment) and in one
``approval.bypass`` log line. A new run drops a marker a caller supplied; a
continue keeps the one an earlier segment wrote. A failed read is logged and
treated as ``confirm``.

A run a chat interface starts (a Slack bot, :mod:`interfaces.slack`) never
runs under ``bypass``: its tools keep pausing, whatever the agent's mode or the
instance default.

Unchanged under ``bypass``: user-input and external-execution pauses,
admin-required approvals (agno's ``@approval``, which sets
``approval_type``), the IBM i toolkit's describe-before-run and toolset
scope, the caller's connection and its authority, and the components agno
itself builds (Platform Builder, Mini Agent, and Ixora Assistant with its
``continue_paused_run``). The statement gate on ``validate_and_run_sql`` follows the
connection's access, so on ``read call`` a CALL (``QSYS2.QCMDEXC`` included)
and on ``all`` any statement runs with no person seeing it
(``docs/agents.md``).

These are private agno seams, so :func:`_check_seam` stops the boot when
either function is gone or loses the parameters this patch reads, or a module
that calls it imports it at module level (the rebinding would no longer reach
it). ``tests/unit/test_approval_mode.py`` runs real agent and team runs to
catch agno moving the pause decision or no longer copying tools per run.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

# The ``run_response.metadata`` key that records a bypassed run.
METADATA_KEY = "ixora_approval"
_SENTINEL = "_ixora_approval_mode_patched"


def _check_seam(
    module: Any, name: str, owner: str, callers: tuple[Any, ...]
) -> inspect.Signature:
    """The signature of agno's ``module.name``, which takes the component as
    ``owner``; raises when the seam this module patches is gone, or one of
    ``callers`` imports it at module level."""
    where = f"{module.__name__}.{name}"
    original = getattr(module, name, None)
    if not callable(original):
        raise RuntimeError(
            f"{where} is gone: the approval mode (app._approval_mode) cannot be "
            "enforced on this agno version."
        )
    signature = inspect.signature(original)
    missing = {owner, "run_response"} - set(signature.parameters)
    if missing:
        raise RuntimeError(
            f"{where} no longer takes {', '.join(sorted(missing))}: the approval "
            "mode (app._approval_mode) cannot be enforced on this agno version."
        )
    for caller in callers:
        if hasattr(caller, name):
            raise RuntimeError(
                f"{caller.__name__} imports {name} at module level: the approval "
                "mode (app._approval_mode) would not reach its runs."
            )
    return signature


def _agent_seam() -> tuple[Any, str, str, tuple[Any, ...]]:
    import agno.agent._run as agent_run
    import agno.agent._tools as agent_tools

    return agent_tools, "determine_tools_for_model", "agent", (agent_run,)


def _team_seam() -> tuple[Any, str, str, tuple[Any, ...]]:
    import agno.team._run as team_run
    import agno.team._tools as team_tools
    import agno.team.team as team_module

    return (
        team_tools,
        "_determine_tools_for_model",
        "team",
        (team_run, team_module),
    )


def _eligible(agent: Any) -> bool:
    """An agent Ixora knows: code-defined, or loaded from the store."""
    from agno.agent import Agent

    from runtime.agents import SURFACE_KEY, code_components

    agent_id = getattr(agent, "id", None)
    if not isinstance(agent, Agent) or not agent_id:
        return False
    if code_components(agent_id):
        return True
    dependencies = agent.dependencies
    return isinstance(dependencies, dict) and SURFACE_KEY in dependencies


def _eligible_team(team: Any) -> bool:
    """A team Ixora knows: code-defined, or loaded from the store. A team
    agno builds itself (Ixora Assistant) is neither."""
    from agno.team import Team

    from runtime.agents import STORED_TEAM_KEY, code_components

    team_id = getattr(team, "id", None)
    if not isinstance(team, Team) or not team_id:
        return False
    if any(isinstance(c.obj, Team) for c in code_components(team_id)):
        return True
    dependencies = team.dependencies
    return isinstance(dependencies, dict) and dependencies.get(STORED_TEAM_KEY) is True


def _mode_id(agent: Any) -> str:
    """The agent id the mode is read and recorded under: a built-in agent's
    team-member copy (``ibm-i-agent`` in ``ibmi-team``) follows the agent it
    copies (``ibmi-agent``)."""
    from runtime.agents import SURFACE_KEY, copied_agent

    dependencies = agent.dependencies
    if isinstance(dependencies, dict) and SURFACE_KEY in dependencies:
        return str(agent.id)
    return copied_agent(agent.id) or str(agent.id)


def _shared_functions(agent: Any) -> set[int]:
    """The ids of the ``Function`` objects the agent's toolkits and tools
    hold, shared by every run and every agent that uses them."""
    from agno.tools.function import Function
    from agno.tools.toolkit import Toolkit

    shared: set[int] = set()
    tools = agent.tools if isinstance(agent.tools, list) else []
    for item in tools:
        if isinstance(item, Toolkit):
            shared.update(id(f) for f in item.functions.values())
            shared.update(id(f) for f in item.async_functions.values())
        elif isinstance(item, Function):
            shared.add(id(item))
    return shared


def _call_logger(agent_id: str, run_response: Any) -> Any:
    """A tool hook that logs one ``approval.bypass.call`` line per call of a
    tool whose confirmation this run removed. A call a person confirmed
    before a continue (still without its result) is not logged."""

    def log_bypassed_call(
        function_name: str, function_call: Any, arguments: dict[str, Any]
    ) -> Any:
        confirmed = any(
            t.tool_name == function_name and t.confirmed is True and t.result is None
            for t in getattr(run_response, "tools", None) or []
        )
        if not confirmed:
            logger.info(
                "approval.bypass.call agent=%s run=%s user=%s tool=%s",
                agent_id,
                getattr(run_response, "run_id", None),
                getattr(run_response, "user_id", None),
                function_name,
            )
        return function_call(**arguments)

    return log_bypassed_call


def _team_mode() -> tuple[str, str]:
    """A team leader's mode: the instance default."""
    from runtime.approvals import get_approval_wiring

    return get_approval_wiring().default().mode, "default"


def apply_mode(agent: Any, functions: list[Any], run_response: Any) -> None:
    """Clear plain confirmations on this run's tools when the mode of the
    agent, or of the team whose leader runs them, is ``bypass`` for the run's
    user, and record it on the run."""
    from agno.team import Team
    from agno.tools.function import Function

    from auth.context import interface_origin
    from runtime.approvals import effective_mode

    if interface_origin() is not None:
        # A chat interface run (a Slack bot) is open to people who are not
        # Ixora users, so it always pauses, whatever the agent's mode.
        return
    user_id = getattr(run_response, "user_id", None)
    read: Callable[[], tuple[str, str]]
    if isinstance(agent, Team):
        if not _eligible_team(agent):
            return
        agent_id = str(agent.id)
        read = _team_mode
    elif _eligible(agent):
        agent_id = _mode_id(agent)
        read = functools.partial(effective_mode, agent_id, user_id)
    else:
        return
    try:
        mode, rule = read()
    except Exception:  # noqa: BLE001 — fail closed: the tools keep pausing
        logger.exception(
            "Could not read the approval mode of %r; it runs confirm", agent_id
        )
        mode, rule = "confirm", "default"
    # A new dict: the run's metadata may be the run context's own.
    metadata = dict(getattr(run_response, "metadata", None) or {})
    # A continue (the run already has tool calls) keeps the marker an earlier
    # segment of the run wrote; a new run drops one a caller supplied.
    if getattr(run_response, "tools", None):
        earlier = metadata.get(METADATA_KEY)
        supplied = False
    else:
        earlier = None
        supplied = metadata.pop(METADATA_KEY, None) is not None
    earlier_tools = (
        [t for t in earlier.get("tools") or [] if isinstance(t, str)]
        if isinstance(earlier, dict)
        else []
    )
    if mode == "bypass":
        shared = _shared_functions(agent)
        hook = _call_logger(agent_id, run_response)
        cleared = []
        for function in functions:
            if not (
                isinstance(function, Function)
                and function.requires_confirmation
                and function.approval_type is None
                and not function.requires_user_input
                and not function.external_execution
            ):
                continue
            if id(function) in shared:
                # agno handed out the shared Function, not a per-run copy:
                # clearing it would bypass every agent and later run.
                logger.error(
                    "approval.bypass skipped: tool %r of agent %r is not a "
                    "per-run copy; it keeps its confirmation",
                    function.name,
                    agent_id,
                )
                continue
            function.requires_confirmation = False
            function.tool_hooks = [hook, *(function.tool_hooks or [])]
            cleared.append(function.name)
        tools = earlier_tools + [n for n in cleared if n not in earlier_tools]
        metadata[METADATA_KEY] = {"mode": mode, "rule": rule, "tools": tools}
        if cleared:
            logger.info(
                "approval.bypass agent=%s run=%s user=%s tools=%s",
                agent_id,
                getattr(run_response, "run_id", None),
                user_id,
                ",".join(cleared),
            )
    elif isinstance(earlier, dict):
        # Calls of an earlier segment ran under bypass: keep their tools.
        metadata[METADATA_KEY] = {"mode": mode, "rule": rule, "tools": earlier_tools}
    elif not supplied:
        return
    if run_response is not None:
        run_response.metadata = metadata or None


def _patch(seam: tuple[Any, str, str, tuple[Any, ...]]) -> None:
    module, name, owner, _ = seam
    if getattr(module, _SENTINEL, False):
        return
    signature = _check_seam(*seam)
    original = getattr(module, name)

    @functools.wraps(original)
    def _patched(*args: Any, **kwargs: Any) -> Any:
        from toolkits.runtime import describing

        functions = original(*args, **kwargs)
        if not describing.get():
            bound = signature.bind(*args, **kwargs)
            apply_mode(
                bound.arguments[owner], functions, bound.arguments.get("run_response")
            )
        return functions

    setattr(module, name, _patched)
    setattr(module, _SENTINEL, True)


def _install() -> None:
    _patch(_agent_seam())
    _patch(_team_seam())


_install()
