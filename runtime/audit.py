"""Record which connection a tool call ran on, as whom, and for whom.

:func:`record_call` sets the attributes below on the current OpenTelemetry
span, which during a tool call is agno's tool span (stored in
``ai.agno_spans`` while tracing is on, ``AGNO_TRACING``), and writes one log
line ``tool.call`` with the same fields:

- ``ixora.source``: the agent's source the call ran on;
- ``ixora.connection`` and ``ixora.connection_id``: the connection's name
  and id;
- ``ixora.ran_as``: the login (``USER@SYSTEM`` on IBM i); never a secret;
- ``ixora.via``: ``agent`` (the agent's own connection), ``override`` (a
  connection the run's caller named) or ``explore``;
- ``ixora.caller``: the acting principal's name, ``sa:<name>`` for a service
  account, ``__scheduler__`` for a schedule;
- ``ixora.agent``: the id of the agent that made the call (empty for
  ``explore``);
- ``ixora.team``: for a member of a team, the id of the team it runs in
  (agno's ``team_id`` on the member), else empty.

agno's trace routes show only a few span attributes, so :func:`install`
adds every ``ixora.*`` attribute of a span to the ``extra_data`` of its
``TraceNode`` (``GET /traces/{id}``, ``ixora traces get <id> --json``).

The agno instrumentor opens a run's root span (with the run's id and user)
around agno's ``_run`` functions only, so the tool spans of a continued run
(after an approval) had no root and formed traces of their own, without a run
id or user. :func:`trace_continues` wraps agno's continue functions of agents
and teams with the instrumentor's run wrapper, so a continue opens a root
span as a run does; the boot stops if one of them is gone.
"""

from __future__ import annotations

import functools
import logging
from typing import Any
from uuid import UUID

logger = logging.getLogger(__name__)

PREFIX = "ixora."


def caller_name() -> str | None:
    """Who a tool call acts for (module docs); None when nobody does (a chat
    interface's run, or a queued run whose submitter is gone)."""
    from runtime.resolve import SubmitterInactive, _out_of_request

    from auth.context import current_principal

    principal = current_principal.get()
    if principal is None:
        try:
            unattended, principal = _out_of_request()
        except SubmitterInactive:
            return None
        if unattended:
            from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID

            return INTERNAL_SCHEDULER_USER_ID
    if principal is None:
        return None
    return principal.via or principal.name


def record_call(
    source: str | None,
    connection: str,
    connection_id: UUID | None,
    ran_as: str,
    via: str,
    caller: str | None,
    agent: Any = None,
) -> None:
    """Stamp the current span and log the call (module docs). ``agent`` is
    the agno agent that made the call, None for ``explore``."""
    from opentelemetry import trace

    team = getattr(agent, "team_id", None)
    fields: dict[str, str] = {
        "source": source or "",
        "connection": connection,
        "connection_id": "" if connection_id is None else str(connection_id),
        "ran_as": ran_as,
        "via": via,
        "caller": caller or "",
        "agent": str(getattr(agent, "id", None) or ""),
        "team": team if isinstance(team, str) else "",
    }
    span = trace.get_current_span()
    if span.is_recording():
        for key, value in fields.items():
            span.set_attribute(PREFIX + key, value)
    logger.info(
        "tool.call source=%s connection=%s connection_id=%s ran_as=%s via=%s "
        "caller=%s agent=%s team=%s",
        *fields.values(),
    )


def install() -> None:
    """Show a span's ``ixora.*`` attributes in its trace node's
    ``extra_data`` (module docs)."""
    from agno.os.routers.traces import schemas

    node = schemas.TraceNode
    if getattr(node, "_ixora_audit_patched", False):
        return
    original = node.from_span.__func__  # type: ignore[attr-defined]

    @functools.wraps(original)
    def from_span(cls: Any, span: Any, spans: Any = None) -> Any:
        built = original(cls, span, spans=spans)
        attributes = getattr(span, "attributes", None) or {}
        ixora = {k: v for k, v in attributes.items() if str(k).startswith(PREFIX)}
        if ixora:
            built.extra_data = {**(built.extra_data or {}), **ixora}
        return built

    node.from_span = classmethod(from_span)  # type: ignore[assignment,method-assign]
    node._ixora_audit_patched = True  # type: ignore[attr-defined]


install()


# agno's continue functions of agents and teams (agno.agent._run and
# agno.team._run), by the run wrapper method of the instrumentor that fits.
CONTINUES = {
    "_continue_run": "run",
    "_continue_run_stream": "run_stream",
    "_acontinue_run": "arun",
    "_acontinue_run_stream": "arun_stream",
}


def trace_continues() -> None:
    """Open a root span around each continue of a run (module docs), when
    agno's tracing has installed its instrumentor."""
    from agno.agent import _run as agent_run
    from agno.team import _run as team_run
    from openinference.instrumentation.agno import AgnoInstrumentor
    from openinference.instrumentation.agno._runs_wrapper import _RunWrapper
    from wrapt import FunctionWrapper, wrap_function_wrapper  # type: ignore[import-untyped]

    for module in (agent_run, team_run):
        for name in CONTINUES:
            if not callable(getattr(module, name, None)):
                raise RuntimeError(
                    f"agno's {module.__name__}.{name} is gone: a continued run "
                    "would have no root span (runtime.audit)"
                )
    instrumentor = AgnoInstrumentor()  # one instance per process
    if not instrumentor.is_instrumented_by_opentelemetry:
        return
    wrapper = _RunWrapper(tracer=instrumentor._tracer)
    for module in (agent_run, team_run):
        for name, kind in CONTINUES.items():
            if not isinstance(getattr(module, name), FunctionWrapper):
                wrap_function_wrapper(module, name, getattr(wrapper, kind))
