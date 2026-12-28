"""Toolbox tools on a loaded agent: one agno ``MCPTools`` per agent and run.

:func:`attach` (called by the load hook in ``app._agent_load``) appends a
:class:`ToolboxMCPTools` to a manifest agent whose ``dependencies.toolbox``
names a Toolbox source. Ixora loads a stored agent for each run, so one
toolkit instance serves exactly one run.

**The process.** A run holds a lease on one Toolbox process
(:mod:`toolbox.supervisor`), keyed by the agent version and the connections
its sources run on (:meth:`sources.service.SourcesService.agent_key`): an
``override`` key when the run names other connections
(:mod:`runtime.override`), so people who override with the same connections
share a process and nobody else does. The
run guard takes the lease for a REST run (:func:`run_refusal`) and publishes
it in :data:`guard_leases`; the agent's pre-hook (:func:`lease_for_run`)
adopts it, or takes its own (a background run, Slack, a run started inside
the process), and stores it on the toolkit; when no process serves yet it
leaves the start to :data:`start_hook`, a second pre-hook that agno awaits
on the async paths (a sync run defers no start and gets no Toolbox tools,
because agno connects MCP tools only on the async paths),
which starts it off the event loop. ``connect`` lists the tools on the
stored lease: agno swallows an exception from ``connect`` and runs on
without the toolkit, so every refusal comes from a pre-hook as an
``InputCheckError``. agno normalises an agent's hooks once, for the mode of
its first run, so an agent run sync first keeps the start hook's sync check
on its later async runs: ``connect`` then takes the deferred start itself,
and a start that fails there leaves that run without the toolkit, with a
warning. A continue runs no pre-hook: ``connect`` adopts the
guard's lease, or takes its own. ``close`` (agno calls it in the run's
``finally``) releases the lease; a failed ``connect`` releases it at once.

**Each call.** agno's MCP entry point asks the toolkit for a session on every
call (:meth:`ToolboxMCPTools.get_temporary_session_for_run`). The toolkit
refuses the call when an owner of one of the process's connections is
disabled, or is not an admin while the connection signs in as the instance's
own cloud identity (read at most every :data:`OWNER_SECONDS` per connection), or when
the process disagrees with the run's override pin (:mod:`runtime.override`),
counts the call in flight (waiting on the event loop, up to the call timeout,
while every call slot of the process is taken), stamps the audit fields (:mod:`runtime.audit`) and
hands out the process's pooled MCP client. A transport failure stops the
process; the call is not retried, because its statement may have run.
:func:`check_per_call_session` stops the boot when agno's entry point no
longer asks for that session.

Only the manifest decides what pauses for approval: a tool with
``confirm: true`` and every name in a prebuilt entry's ``confirm`` list go to
agno's ``requires_confirmation_tools``. A paused call opens no session.

``connect`` is a no-op while an agent is described for a listing
(:data:`toolkits.runtime.describing`, set by ``app._describe_no_connect``).

The children listen on 127.0.0.1, which a proxy cannot reach, so every agno
MCP client for a loopback URL is built to ignore ``HTTP_PROXY`` and the other
proxy variables (:func:`_install_loopback_no_proxy`).

:func:`run_refusal` is the run guard's Toolbox check (``runtime.guard``),
before agno loads anything, for a new run and for a continued one, of an agent
or of a stored team or workflow with a Toolbox agent: 503
``toolbox_at_capacity`` (``Retry-After: 5``) when no process can be had, 502
``toolbox_unavailable`` when one cannot start (501 ``toolbox_not_installed``
without the binary), and 409 ``sources_changed`` when the run would load an
agent at a version whose Toolbox sources or tools differ from the current
version's. That version is the one the run pins (``version``, read as agno
reads it: :func:`pinned_version`), the one a continued run is stamped with
(:func:`stamped_version`), or the one a team's or workflow's link pins for its
member or step. A link's pin is also refused when the pinned version's
surface (its tools of any kind, IBM i ones included,
:func:`runtime.agents.definition_surface`) differs from the current
version's (:func:`pin_blocked`); a change of instructions alone is not.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import threading
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextvars import ContextVar
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from agno.guardrails.base import BaseGuardrail
from agno.tools.mcp import MCPTools

from toolbox.render import IBMI, cloud_identity, resolve_prebuilt
from toolbox.service import (
    Lease,
    ProcessKey,
    ToolboxAtCapacity,
    ToolboxBusy,
    ToolboxError,
    ToolboxNotInstalled,
    ToolboxUnavailable,
    get_supervisor,
)
from toolbox.supervisor import CALL_SECONDS

logger = logging.getLogger(__name__)

# MCPTools wants a URL up front; connect() sets the process's real one.
_UNSET_URL = "http://127.0.0.1:0/mcp"
# How long a call trusts what it read about a connection's owner.
OWNER_SECONDS = 5.0

# The leases the run guard took for this request, by agent id (one each).
guard_leases: ContextVar[Mapping[str, Lease] | None] = ContextVar(
    "toolbox_guard_leases", default=None
)


class ToolboxMCPTools(MCPTools):
    """The Toolbox tools of one agent for one run, served by the run's
    leased process (module docs)."""

    def __init__(
        self,
        agent_id: str,
        *,
        confirm: list[str],
        config: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            name="toolbox",
            url=_UNSET_URL,
            transport="streamable-http",
            requires_confirmation_tools=confirm,
            timeout_seconds=60,
        )
        # agno's finalizer refers to the toolkit, so none would ever be freed
        # (#391). It does nothing else: agno sets no task for it to cancel.
        self._cleanup_finalizer.detach()
        self.agent_id = agent_id
        # The stored config this agent was loaded from (dependencies only).
        self.config: dict[str, Any] = {
            "dependencies": (config or {}).get("dependencies") or {},
        }
        self.tool_sources = _tool_sources(
            (self.config["dependencies"] or {}).get("toolbox") or {}
        )
        self.lease: Lease | None = None
        self.run_id: str | None = None
        # The key whose process start_hook leases (and starts, off the event
        # loop) when the pre-hook found none serving, and for whom.
        self.pending: tuple[ProcessKey, Any] | None = None

    def hold(self, lease: Lease, run_id: str) -> None:
        """Keep the run's lease until :meth:`close`."""
        self.lease, self.run_id = lease, run_id

    def defer(self, key: ProcessKey, actor: Any, run_id: str) -> None:
        """Lease ``key``'s process in :meth:`start_deferred`: none serves
        yet, and a start may not run on the event loop the pre-hook runs on."""
        self.pending, self.run_id = (key, actor), run_id

    def serving(self) -> bool:
        """True while the toolkit serves a run (a lease, or one to take)."""
        return self.lease is not None or self.pending is not None

    async def connect(self, force: bool = False) -> bool:  # type: ignore[override]
        from toolkits.runtime import describing

        if describing.get():
            return False
        if self.pending is not None:
            # start_hook ran as its sync check: agno normalised this agent's
            # hooks for a sync run first and keeps them for its async runs.
            try:
                await self.start_deferred()
            except Exception as exc:  # noqa: BLE001 — agno would swallow it
                logger.warning(
                    "toolbox: no process for a run of %s: %s", self.agent_id, exc
                )
                return False
        if self.lease is None:
            try:
                self.lease = await _shielded(
                    asyncio.to_thread(self._lease_for_continue),
                    lambda lease: lease.release(),
                )
            except Exception as exc:  # noqa: BLE001 — agno would swallow it
                logger.warning(
                    "toolbox: no process for a run of %s: %s", self.agent_id, exc
                )
                self._release()
                return False
        url = self.lease.process.url
        if url != self.url:
            self.url = url
            force = force or self.initialized
        ok = False
        try:
            ok = await super().connect(force)
        finally:
            if not ok:
                # agno calls close() only for a toolkit that connected.
                self._release()
        return ok

    async def start_deferred(self) -> None:
        """Take the lease the pre-hook deferred (:meth:`defer`), starting the
        process in a thread. Raises ``InputCheckError`` with the refusal when
        it cannot, so the run ends instead of running without these tools."""
        if self.pending is None:
            return
        key, actor = self.pending
        run_id = self.run_id or ""
        try:
            lease = await _shielded(
                asyncio.to_thread(
                    get_supervisor().lease, key, actor=actor, run_id=run_id or None
                ),
                lambda lease: lease.release(),
            )
        except BaseException as exc:
            self._release()
            if isinstance(exc, Exception):
                raise _refusal(self.agent_id, exc) from exc
            raise
        self.pending = None
        self.hold(lease, run_id)

    def _lease_for_continue(self) -> Lease:
        """A continue's lease (no pre-hook ran): the guard's, else a new one
        on the agent's current key, with the connections of the route the
        run paused on (the guard publishes it from the run's override row),
        so an overridden run continues on its ``override`` process, started
        again if it stopped."""
        from runtime.agents import stored_agent
        from runtime.override import run_route

        adopted = _adopt(self.agent_id, None)
        if adopted is not None:
            return adopted
        current = stored_agent(self.agent_id)
        if current is None:
            raise ToolboxUnavailable(f"Agent {self.agent_id} is gone")
        route = run_route.get()
        overrides = (
            route.overrides
            if route is not None and route.agent_id == self.agent_id
            else None
        )
        key = _key(self.agent_id, current.version, current.config, overrides)
        if key is None:
            raise ToolboxUnavailable(f"Agent {self.agent_id} has no Toolbox source")
        return get_supervisor().lease(key, actor=_actor())

    async def close(self) -> None:  # type: ignore[override]
        try:
            await super().close()
        finally:
            self._release()

    def _release(self) -> None:
        lease, self.lease, self.run_id = self.lease, None, None
        self.pending = None
        if lease is not None:
            lease.release()

    def should_use_temporary_run_session(self, run_context: Any = None) -> bool:
        return True

    @contextlib.asynccontextmanager
    async def get_temporary_session_for_run(  # type: ignore[override]
        self, run_context: Any = None, agent: Any = None, team: Any = None
    ) -> AsyncIterator[Any]:
        lease = self.lease
        if lease is None:
            raise ToolboxUnavailable(
                f"This run of {self.agent_id} holds no Toolbox process; nothing "
                "ran. Start the run again."
            )
        supervisor = get_supervisor()
        proc = await self._slot(supervisor, lease, run_context)
        try:
            self._record(proc, lease.key, agent)
            try:
                async with supervisor.session(proc) as session:
                    yield session
            except Exception as exc:
                if _transport_error(exc) or not proc.alive():
                    supervisor.broken(proc)
                raise
        finally:
            supervisor.end_call(proc)

    async def _slot(self, supervisor: Any, lease: Lease, run_context: Any) -> Any:
        """The call's start (:meth:`_begin`), retried on the event loop while
        every call slot of the process is taken, for up to the call timeout:
        a waiting call holds no worker thread."""
        deadline = time.monotonic() + CALL_SECONDS
        pause = 0.02
        while True:
            try:
                return await _shielded(
                    asyncio.to_thread(self._begin, lease, run_context),
                    supervisor.end_call,
                )
            except ToolboxBusy:
                if time.monotonic() + pause > deadline:
                    raise
            await asyncio.sleep(pause)
            pause = min(pause * 2, 0.5)

    def _begin(self, lease: Lease, run_context: Any) -> Any:
        """The per-call checks (module docs), then the call's start, which
        does not wait for a call slot."""
        refusal = owner_refusal(self.agent_id, lease.key)
        if refusal is not None:
            raise ToolboxError(refusal)
        refusal = pin_refusal(self.agent_id, lease.key, run_context)
        if refusal is not None:
            raise ToolboxError(refusal)
        return get_supervisor().begin_call(lease, wait=0)

    def _record(self, proc: Any, key: ProcessKey, agent: Any) -> None:
        from runtime.audit import caller_name, record_call

        names = [name for name, _, _ in key.sources]
        tool = _current_tool()
        source = self.tool_sources.get(tool or "") or (
            names[0] if len(names) == 1 else None
        )
        found = proc.audit.get(source) if source else None
        if source is None or found is None:
            logger.warning(
                "toolbox: no audit fields for a call of %s (tool %s)",
                self.agent_id,
                tool,
            )
            return
        record_call(
            source,
            found.connection,
            UUID(found.connection_id),
            found.ran_as,
            _via(key, source, self.config),
            caller_name(),
            agent,
        )


async def _shielded(work: Any, undo: Any) -> Any:
    """``work`` (a thread that takes a count), awaited so that a cancelled
    caller gives the count back with ``undo`` once the thread finishes."""
    task = asyncio.ensure_future(work)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:

        def give_back(done: Any) -> None:
            if not done.cancelled() and done.exception() is None:
                undo(done.result())

        task.add_done_callback(give_back)
        raise


def check_per_call_session() -> None:
    """Stop the boot when agno's MCP entry point no longer asks a toolkit
    for a session on each call: Toolbox calls would then run on a session
    of no run's lease, unchecked (module docs)."""
    import inspect

    from agno.utils import mcp

    source = inspect.getsource(mcp.get_entrypoint_for_tool)
    for name in ("should_use_temporary_run_session", "get_temporary_session_for_run"):
        if name not in source:
            raise RuntimeError(
                f"agno's MCP entry point no longer calls {name}: Toolbox calls "
                "would not run on the run's leased process (toolbox.runtime)"
            )


def _via(key: ProcessKey, source: str, config: Mapping[str, Any]) -> str:
    """``override`` when the call's source runs on another connection than
    the agent's own, else ``agent``."""
    if key.kind != "override":
        return "agent"
    mapping = (config.get("dependencies") or {}).get("sources") or {}
    own = str((mapping.get(source) or {}).get("connection") or "")
    held = next((c for n, c, _ in key.sources if n == source), "")
    return "override" if held != own else "agent"


def _current_tool() -> str | None:
    """The tool the current span (agno's tool span) is for."""
    from opentelemetry import trace

    attributes = getattr(trace.get_current_span(), "attributes", None) or {}
    name = attributes.get("tool.name")
    return name if isinstance(name, str) else None


def _transport_error(exc: BaseException) -> bool:
    import anyio
    import httpx

    return isinstance(
        exc,
        httpx.TransportError
        | anyio.ClosedResourceError
        | anyio.BrokenResourceError
        | ConnectionError,
    )


def _tool_sources(marker: Mapping[str, Any]) -> dict[str, str]:
    """Each Toolbox tool's source, from the agent's Toolbox marker."""
    sources = marker.get("sources") or {}
    out = {
        name: str(doc.get("source"))
        for name, doc in (marker.get("tools") or {}).items()
        if isinstance(doc, dict)
    }
    try:
        attached = resolve_prebuilt(sources, marker.get("prebuilt") or [])
    except ValueError:
        attached = {}
    for source, found in attached.items():
        out.update(dict.fromkeys(found.tools, source))
    return out


# ---------------------------------------------------------------------------
# Leases for a run
# ---------------------------------------------------------------------------


def _actor() -> Any:
    from auth.context import current_principal

    return current_principal.get()


def _key(
    agent_id: str,
    version: int | None,
    config: Mapping[str, Any],
    overrides: Mapping[str, UUID] | None,
) -> ProcessKey | None:
    from sources.service import get_sources_service

    key: ProcessKey | None = get_sources_service().agent_key(
        agent_id, version, config, overrides
    )
    return key


def _adopt(agent_id: str, key: ProcessKey | None) -> Lease | None:
    """The guard's lease of ``agent_id`` for this request, taken over, when
    it serves ``key``'s connections (any key when None). The version is not
    compared: the guard and the hook may name the same version differently
    (a link's pin, a stamp), and the hook has already refused a version
    whose Toolbox tools differ."""
    lease = (guard_leases.get() or {}).get(agent_id)
    if lease is None or (
        key is not None
        and (lease.key.kind, lease.key.sources) != (key.kind, key.sources)
    ):
        return None
    return lease if lease.adopt() else None


def lease_for_run(
    agent: Any, agent_id: str, config: Mapping[str, Any], run_context: Any
) -> None:
    """The pre-hook's Toolbox duty: give the run's toolkit its lease on the
    process of the version that runs: the guard's, else one on a process
    that serves, else the key for :func:`start_hook` to start off the
    event loop. Raises ``InputCheckError`` with the refusal (at
    capacity among them), so the run ends before its first tool call."""
    from agno.exceptions import InputCheckError
    from agno.os.utils import stamped_component_version

    from runtime.agents import stored_agent
    from runtime.override import run_route

    tools = toolbox_tools(agent)
    if tools is None:
        return
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # A sync run(): agno connects MCP tools only on the async paths, and
        # would not release the lease either.
        return
    run_id = str(getattr(run_context, "run_id", "") or "")
    if tools.serving():
        if tools.run_id == run_id:
            return
        raise InputCheckError(
            f"Agent {agent_id}'s Toolbox tools already serve run {tools.run_id}; "
            "one loaded agent serves one run at a time."
        )
    try:
        version = stamped_component_version(run_context)
        if version is None:
            current = stored_agent(agent_id)
            if current is None:
                raise ToolboxUnavailable(f"Agent {agent_id} is gone")
            version, stored = current.version, current.config
        else:
            from db.session import get_postgres_db

            row = get_postgres_db().get_config(agent_id, version=version)
            stored = (row or {}).get("config") or {}
        if _served(stored) != _served(config):
            raise ToolboxUnavailable(
                f"Agent {agent_id} was applied while this run started; start it again."
            )
        route = run_route.get()
        overrides = (
            route.overrides
            if route is not None and route.agent_id == agent_id
            else None
        )
        key = _key(agent_id, version, stored, overrides)
        if key is None:
            return
        # The hook runs on the event loop: it adopts the guard's lease or
        # takes one on a process that already serves, and leaves a start
        # (up to the start timeout) to start_hook, which runs it in a thread.
        lease = _adopt(agent_id, key) or get_supervisor().lease_serving(
            key, actor=_actor(), run_id=run_id or None
        )
        if lease is None:
            tools.defer(key, _actor(), run_id)
    except Exception as exc:  # noqa: BLE001 — agno swallows anything else
        raise _refusal(agent_id, exc) from exc
    if lease is not None:
        tools.hold(lease, run_id)
    # agno closes the tools it connected in the run's ``finally``; listing
    # them now also releases the lease when the run ends before ``connect``
    # (a later hook refuses it, or it is cancelled). ``close`` is idempotent.
    opened = getattr(agent, "_mcp_tools_initialized_on_run", None)
    if isinstance(opened, list) and tools not in opened:
        opened.append(tools)


def _refusal(agent_id: str, exc: Exception) -> Exception:
    """The ``InputCheckError`` that ends a run of ``agent_id`` for ``exc``."""
    from agno.exceptions import InputCheckError

    from runtime.resolve import SourceConnectionGone

    if isinstance(exc, InputCheckError):
        return exc
    if isinstance(exc, ToolboxError | SourceConnectionGone):
        return InputCheckError(getattr(exc, "detail", None) or str(exc))
    logger.error("toolbox: no lease for a run of %s", agent_id, exc_info=exc)
    return InputCheckError(
        f"Agent {agent_id} could not reach its Toolbox process: {exc}"
    )


class _StartHook(BaseGuardrail):
    """The pre-hook after the run check of an agent with Toolbox tools. On
    the async paths agno calls :meth:`async_check`, which awaits the process
    start :func:`lease_for_run` deferred, off the event loop, and ends the
    run with the refusal when the start fails. A guardrail, because agno's
    sync ``run()`` raises ``ValueError`` for a coroutine pre-hook; it calls
    :meth:`check` instead, which does nothing: a sync run defers no start
    and takes no lease. An agent agno normalised for a sync run first keeps
    :meth:`check` for its async runs too, and ``connect`` takes the start
    (module docs)."""

    def check(self, run_input: Any, agent: Any = None) -> None:
        return None

    async def async_check(self, run_input: Any, agent: Any = None) -> None:
        tools = toolbox_tools(agent)
        if tools is not None:
            await tools.start_deferred()


start_hook = _StartHook()


# ---------------------------------------------------------------------------
# Per-call checks
# ---------------------------------------------------------------------------

_owners: dict[str, tuple[float, str | None]] = {}
_owners_lock = threading.Lock()


def owner_refusal(agent_id: str, key: ProcessKey) -> str | None:
    """The ``connection_owner_disabled`` text when the owner of a personal
    or agent-owned connection of ``key`` is disabled, the
    :class:`~connections.service.OwnerNotAdmin` text when such a connection
    signs in as the instance's own cloud identity and its owner is not an
    admin, or a refusal when the connection is gone; else None. What it
    reads about a connection is trusted for :data:`OWNER_SECONDS`."""
    from connections.service import (
        OwnerNotAdmin,
        get_connections_service,
        owner_is_admin,
    )
    from runtime.resolve import ConnectionOwnerDisabled, SourceConnectionGone

    now = time.monotonic()
    wanted: dict[str, str] = {}
    with _owners_lock:
        for source, connection_id, _ in key.sources:
            cached = _owners.get(connection_id)
            if cached is not None and now - cached[0] < OWNER_SECONDS:
                if cached[1] is not None:
                    return cached[1].replace("<source>", source)
            else:
                wanted[connection_id] = source
    if not wanted:
        return None
    found = get_connections_service().by_ids(UUID(c) for c in wanted)
    texts: dict[str, str | None] = {}
    for connection_id in wanted:
        connection = found.get(UUID(connection_id))
        text = None
        if connection is None:
            text = str(SourceConnectionGone(agent_id, "<source>"))
        elif connection.scope != "instance" and connection.owner_disabled:
            text = str(
                ConnectionOwnerDisabled(
                    agent_id, "<source>", connection.owner, connection.name
                )
            )
        elif (
            connection.scope != "instance"
            and cloud_identity(connection.type, connection.config) is not None
            and not owner_is_admin(connection.owner)
        ):
            text = (
                f"{agent_id}: source '<source>': "
                f"{OwnerNotAdmin(connection.owner, connection.name)}"
            )
        texts[connection_id] = text
    refusal: str | None = None
    with _owners_lock:
        for connection_id, source in wanted.items():
            text = texts[connection_id]
            _owners[connection_id] = (now, text)
            if text is not None and refusal is None:
                refusal = text.replace("<source>", source)
    return refusal


def pin_refusal(agent_id: str, key: ProcessKey, run_context: Any) -> str | None:
    """Why a call of run ``run_context`` must not run on ``key``'s process:
    the run's override pin (:func:`runtime.override.run_overrides`) names
    other connections for its Toolbox sources than the process holds, or
    the run is marked and has no pin. None when they agree."""
    from runtime.override import (
        OVERRIDE_MARKER,
        OverrideConnectionGone,
        run_overrides,
    )

    metadata = getattr(run_context, "metadata", None)
    marked = isinstance(metadata, dict) and bool(metadata.get(OVERRIDE_MARKER))
    run_id = getattr(run_context, "run_id", None)
    try:
        pinned = run_overrides(agent_id, run_id, marked=marked) or {}
    except OverrideConnectionGone as exc:
        return str(exc)
    held = {name: connection for name, connection, _ in key.sources}
    wanted = {n: str(c) for n, c in pinned.items() if n in held}
    if (key.kind == "override") != bool(wanted) or any(
        held[n] != c for n, c in wanted.items()
    ):
        return (
            f"Run {run_id} of agent {agent_id} is pinned to other connections than "
            "the Toolbox process it reached; nothing ran. Start the run again."
        )
    return None


def toolbox_marker(data: dict[str, Any]) -> dict[str, Any] | None:
    """The config's ``dependencies.toolbox`` when it names a Toolbox source."""
    marker = ((data or {}).get("dependencies") or {}).get("toolbox")
    if not isinstance(marker, dict):
        return None
    sources = marker.get("sources") or {}
    if not any(
        isinstance(doc, dict) and doc.get("type") != IBMI for doc in sources.values()
    ):
        return None
    return marker


def confirm_tools(marker: dict[str, Any]) -> list[str]:
    """The Toolbox tools that pause for approval, from the manifest alone."""
    sources = marker.get("sources") or {}
    names = [
        name
        for name, doc in (marker.get("tools") or {}).items()
        if isinstance(doc, dict)
        and doc.get("confirm") is True
        and (sources.get(doc.get("source")) or {}).get("type") not in (None, IBMI)
    ]
    for attached in resolve_prebuilt(sources, marker.get("prebuilt") or []).values():
        names += attached.confirm
    return list(dict.fromkeys(names))


def attach(agent: Any, data: dict[str, Any]) -> None:
    """Append the agent's :class:`ToolboxMCPTools` when its manifest has a
    Toolbox source. Only manifest-managed configs are read."""
    from runtime.agents import is_manifest_managed

    marker = toolbox_marker(data)
    if marker is None or not is_manifest_managed((data or {}).get("metadata")):
        return
    agent_id = (data or {}).get("id") or getattr(agent, "id", None)
    if not agent_id:
        raise ValueError("a Toolbox agent needs an id")
    if agent.tools is not None and not isinstance(agent.tools, list):
        raise TypeError("the agent's tools are not a list")
    agent.tools = [
        *(agent.tools or []),
        ToolboxMCPTools(str(agent_id), confirm=confirm_tools(marker), config=data),
    ]


def toolbox_tools(agent: Any) -> ToolboxMCPTools | None:
    """The agent's :class:`ToolboxMCPTools`, if it has one."""
    for tool in getattr(agent, "tools", None) or []:
        if isinstance(tool, ToolboxMCPTools):
            return tool
    return None


# ---------------------------------------------------------------------------
# The run guard's check
# ---------------------------------------------------------------------------


def _stored_marker(config: Any) -> dict[str, Any] | None:
    """A stored config's Toolbox marker, for a manifest-managed config only."""
    from runtime.agents import is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return None
    return toolbox_marker(config)


# The links agno writes for a team's members and a workflow's steps: each pins
# its child at a version (None: the child's current version).
_LINK_KINDS = frozenset({"member", "step_agent", "step_team", "step_workflow"})
_KIND_TYPES = {"teams": "team", "workflows": "workflow"}


def pinned_version(value: str | None) -> int | None:
    """A run's ``version`` form field as agno reads it (a pydantic ``int`` in
    lax mode: ``" 1"``, ``"1.0"`` and ``"+1"`` are 1), or None when it is
    absent or not an integer, which agno answers itself (422)."""
    from pydantic import TypeAdapter, ValidationError

    if value is None:
        return None
    try:
        return TypeAdapter(int).validate_python(value)
    except ValidationError:
        return None


def stamped_version(
    kind: str, run_id: str, session_id: str | None, user_id: str | None
) -> int | None:
    """The version agno continues run ``run_id`` on: the one stamped on the
    run when it started pinned (agno's ``stamped_component_version``), else
    None (the current version). None too when the session or the run is not
    the caller's to read; agno answers that continue itself."""
    from agno.db.base import SessionType
    from agno.os.utils import stamped_component_version

    from db.session import get_postgres_db

    if not session_id:
        return None
    session_type = {
        "agents": SessionType.AGENT,
        "teams": SessionType.TEAM,
        "workflows": SessionType.WORKFLOW,
    }[kind]
    session = get_postgres_db().get_session(
        session_id, session_type=session_type, user_id=user_id
    )
    get_run = getattr(session, "get_run", None)
    run = get_run(run_id) if callable(get_run) else None
    return stamped_component_version(run)


def _references(config: Any) -> Iterator[tuple[str, str]]:
    """Each ``(kind, id)`` a stored team's or workflow's config names: its
    members and steps (``agent_id``, ``team_id``, ``workflow_id``), at any
    depth."""
    if isinstance(config, dict):
        for key, kind in (
            ("agent_id", "agent"),
            ("team_id", "team"),
            ("workflow_id", "workflow"),
        ):
            if isinstance(config.get(key), str) and config[key]:
                yield kind, config[key]
        for value in config.values():
            yield from _references(value)
    elif isinstance(config, list):
        for value in config:
            yield from _references(value)


def _runs_agents(
    component_id: str, version: int | None, seen: set[tuple[str, int | None]]
) -> Iterator[tuple[str, int | None]]:
    """The agents a version of a stored team or workflow runs (``version``
    None: its current one), each with the version agno loads it at: the one
    its link pins, else None (current). Nested teams and workflows count, at
    their pinned versions, as agno's loaders read them."""
    from db.session import get_postgres_db

    if (component_id, version) in seen:
        return
    seen.add((component_id, version))
    db = get_postgres_db()
    row = db.get_config(component_id, version=version)
    if row is None:
        return
    linked: set[str] = set()
    for link in db.get_links(component_id, row["version"]) or []:
        child = link.get("child_component_id")
        if link.get("link_kind") not in _LINK_KINDS or not child:
            continue
        linked.add(child)
        pinned = link.get("child_version")
        stored = db.get_component(child)
        child_type = str((stored or {}).get("component_type"))
        if child_type == "agent":
            yield child, pinned
        elif child_type in ("team", "workflow"):
            yield from _runs_agents(child, pinned, seen)
    # A member or step saved without a link loads at its current version.
    for kind, child in _references(row.get("config")):
        if child in linked:
            continue
        if kind == "agent":
            yield child, None
        else:
            yield from _runs_agents(child, None, seen)


def runs_agents(
    component_id: str, version: int | None = None
) -> list[tuple[str, int | None]]:
    """The agents a version of a stored team or workflow runs (``version``
    None: its current one), once each (:func:`_runs_agents`)."""
    return list(dict.fromkeys(_runs_agents(component_id, version, set())))


def _manifest_team(team_id: str) -> bool:
    """Whether a team manifest defines the stored team ``team_id``."""
    from db.session import get_postgres_db
    from runtime.agents import is_manifest_managed

    component = get_postgres_db().get_component(team_id)
    return component is not None and is_manifest_managed(component.get("metadata"))


def _changed(kind: str, component_id: str, agent_id: str, pinned: int) -> Any:
    from app.errors import ApiError

    if kind == "agents":
        fix = "Run the current version, or apply that version's manifest."
    elif kind == "teams" and _manifest_team(component_id):
        fix = (
            "Apply the team's manifest again (ixora teams apply <manifest>), "
            "which pins the agent's current version."
        )
    else:
        noun = _KIND_TYPES[kind]
        fix = (
            f"Run the {noun}'s current version, or save the {noun} again so "
            "it pins the agent's current version."
        )
    runs = (
        f"Version {pinned} of '{agent_id}'"
        if kind == "agents"
        else f"{_KIND_TYPES[kind].capitalize()} '{component_id}' runs version "
        f"{pinned} of '{agent_id}', which"
    )
    if kind == "agents":
        why = (
            "declares other Toolbox sources or tools than the agent's current "
            "version, and the agent's Toolbox process serves the current version."
        )
    else:
        why = (
            "declares other sources or tools than the agent's current version, "
            "and the agent's connections and Toolbox process serve the current "
            "version."
        )
    return ApiError(409, "sources_changed", f"{runs} {why} {fix}")


def _served(config: Any) -> Any:
    """What a pinned run of a stored config needs to match the current
    version: its Toolbox marker and its ``dependencies.sources`` (each
    source's connection and access); None for neither."""
    from runtime.agents import is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return None
    sources = (config.get("dependencies") or {}).get("sources")
    marker = toolbox_marker(config)
    if marker is None and not sources:
        return None
    return marker, sources or {}


def _surface_moved(pinned: Any, current: Any) -> bool:
    """Whether a manifest agent's version that a team's or workflow's link
    pins has another surface (:func:`runtime.agents.definition_surface`: its
    tools of any kind, IBM i ones included) than its current version. Such a
    pin is refused like one whose Toolbox sources moved: the member's
    connections and approval mode follow its current version."""
    from runtime.agents import definition_surface, is_manifest_managed

    if not isinstance(pinned, dict) or not is_manifest_managed(pinned.get("metadata")):
        return False
    return definition_surface(pinned) != definition_surface(
        current if isinstance(current, dict) else {}
    )


def pin_blocked(pinned: Any, current: Any) -> bool:
    """Whether a team or workflow that pins an agent at the config
    ``pinned`` is refused while ``current`` is the agent's current config:
    their Toolbox sources or connections differ (:func:`_served`), or their
    surface does (:func:`_surface_moved`)."""
    old = _served(pinned)
    return (old is not None and old != _served(current)) or _surface_moved(
        pinned, current
    )


def needs_apply(config: Any) -> bool:
    """Whether a stored config is an ixora/v3 version compiled before its
    sources were recorded (no ``dependencies.sources``), or before its IBM i
    tools named the source each runs on (an ibmi source and no
    ``dependencies.ibmi_tool_sources``): it runs only once its manifest is
    applied again. An ixora/v2 version is never checked."""
    from runtime.agents import ixora_metadata, is_manifest_managed

    if not isinstance(config, dict) or not is_manifest_managed(config.get("metadata")):
        return False
    if ixora_metadata(config).get("manifest") != "ixora/v3":
        return False
    dependencies = config.get("dependencies")
    if not isinstance(dependencies, dict) or "sources" not in dependencies:
        return True
    sources = dependencies.get("sources")
    ibmi = isinstance(sources, dict) and any(
        isinstance(s, dict) and s.get("type") == IBMI for s in sources.values()
    )
    return ibmi and "ibmi_tool_sources" not in dependencies


def needs_apply_refusal(agent_id: str) -> Any:
    """409 ``agent_needs_apply`` (an :class:`app.errors.ApiError`)."""
    from app.errors import ApiError

    return ApiError(
        409,
        "agent_needs_apply",
        f"Agent {agent_id} was applied before its sources were stored with the "
        "version. Apply its manifest again.",
        agent=agent_id,
    )


def schedule_refusal(kind: str, component_id: str, user_id: str | None) -> Any:
    """The refusal of a schedule that runs ``/{kind}/{component_id}`` at
    its current version: the first refusal
    (:func:`runtime.guard.connection_refusal`) of an agent it runs, else
    None. None for a top-level code agent or team, which agno serves ahead
    of a stored row with its id."""
    from db.session import get_postgres_db
    from runtime.agents import served_components, stored_agent
    from runtime.guard import connection_refusal

    if served_components(kind, component_id):
        return None
    if kind == "agents":
        runners: list[tuple[str, int | None]] = [(component_id, None)]
    elif kind in _KIND_TYPES:
        if get_postgres_db().get_component(component_id, user_id=user_id) is None:
            return None
        runners = list(dict.fromkeys(_runs_agents(component_id, None, set())))
    else:
        return None
    for agent_id, _ in runners:
        current = stored_agent(agent_id, user_id)
        refusal = (
            None if current is None else connection_refusal(agent_id, current.config)
        )
        if refusal is not None:
            return refusal
    return None


def run_refusal(
    kind: str,
    component_id: str,
    version: int | None = None,
    user_id: str | None = None,
    overrides: Mapping[str, UUID] | None = None,
) -> tuple[Any, dict[str, Lease]]:
    """The refusal (an :class:`app.errors.ApiError`) of a run of
    ``/{kind}/{component_id}`` that cannot have its Toolbox tools, else
    None; with it, the leases taken for the run, by agent id (empty on a
    refusal: they are released).

    ``version`` is the version the run loads (a pinned run's, or the one a
    continued run is stamped with; None: the current one). ``user_id`` is
    agno's scoped user id (None for an admin): an agent, team or workflow
    that caller may not see is left to agno's 404, and no process starts.
    A team's members and a workflow's steps are checked at the versions
    their links pin. ``overrides`` is an agent run's override (its sources'
    connections). A top-level code agent or team, which agno serves ahead of
    a stored row with its id, has no Toolbox tools: None, and no process
    starts. Starts each process it needs, so call it off the event loop."""
    from app.errors import ApiError
    from db.session import get_postgres_db
    from runtime.agents import served_components, stored_agent
    from runtime.guard import connection_refusal
    from runtime.resolve import SourceConnectionGone

    if served_components(kind, component_id):
        return None, {}
    db = get_postgres_db()
    if kind == "agents":
        runners: list[tuple[str, int | None]] = [(component_id, version)]
    elif kind in _KIND_TYPES:
        if db.get_component(component_id, user_id=user_id) is None:
            return None, {}
        runners = list(dict.fromkeys(_runs_agents(component_id, version, set())))
    else:
        return None, {}
    leases: dict[str, Lease] = {}

    def refuse(refusal: Any) -> tuple[Any, dict[str, Lease]]:
        for lease in leases.values():
            lease.release()
        return refusal, {}

    for agent_id, pinned in runners:
        current = stored_agent(agent_id, user_id)
        if current is None:
            continue
        loaded: Any = current.config
        at = current.version
        if pinned is not None and pinned != current.version:
            row = db.get_config(agent_id, version=pinned)
            loaded, at = (row or {}).get("config"), pinned
            old = _served(loaded)
            if (
                pin_blocked(loaded, current.config)
                if kind != "agents"
                else old is not None and old != _served(current.config)
            ):
                return refuse(_changed(kind, component_id, agent_id, pinned))
        # The version that runs: conversion, apply, a gone connection or a
        # disabled owner refuse it before its process starts.
        refusal = connection_refusal(agent_id, loaded)
        if refusal is not None:
            return refuse(refusal)
        if agent_id in leases or _stored_marker(loaded) is None:
            continue
        try:
            key = _key(agent_id, at, loaded, overrides if kind == "agents" else None)
            if key is not None:
                leases[agent_id] = get_supervisor().lease(key, actor=_actor())
        except SourceConnectionGone as exc:
            return refuse(ApiError(409, "source_connection_gone", str(exc)))
        except ToolboxAtCapacity as exc:
            return refuse(
                ApiError(
                    503,
                    "toolbox_at_capacity",
                    exc.detail,
                    headers={"Retry-After": "5"},
                )
            )
        except ToolboxNotInstalled as exc:
            return refuse(ApiError(501, "toolbox_not_installed", exc.detail))
        except ToolboxError as exc:
            return refuse(ApiError(502, "toolbox_unavailable", exc.detail))
    return None, leases


# ---------------------------------------------------------------------------
# Loopback MCP clients ignore proxies
# ---------------------------------------------------------------------------


def _loopback(url: Any) -> bool:
    host = urlsplit(url).hostname if isinstance(url, str) else None
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _no_proxy(factory: Any) -> Any:
    """``factory`` (agno's httpx client factory) building the same client
    with ``trust_env=False``: no proxy variable applies."""
    import httpx2

    def build(**kwargs: Any) -> Any:
        made = factory(**kwargs)  # for the timeouts agno chose
        return httpx2.AsyncClient(
            headers=kwargs.get("headers"),
            auth=kwargs.get("auth"),
            timeout=made.timeout,
            follow_redirects=bool(kwargs.get("follow_redirects", False)),
            trust_env=False,
        )

    return build


def _install_loopback_no_proxy() -> None:
    """Wrap agno's ``_build_fastmcp_client`` (every MCPTools connection goes
    through it) so an HTTP client for a loopback URL ignores proxies. Stops
    the import when agno no longer builds its clients there."""
    import agno.tools.mcp.mcp as mcp_module

    sentinel = "_ixora_loopback_no_proxy"
    if getattr(mcp_module, sentinel, False):
        return
    original = getattr(mcp_module, "_build_fastmcp_client", None)
    if original is None:
        raise RuntimeError(
            "agno.tools.mcp.mcp._build_fastmcp_client is gone: the Toolbox "
            "child's MCP client could go through a proxy (toolbox.runtime)"
        )

    def build(transport: Any, params: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        client = original(transport, params, *args, **kwargs)
        if transport in ("streamable-http", "sse") and _loopback(params.get("url")):
            made = client.transport
            factory = getattr(made, "httpx_client_factory", None)
            if factory is None:
                raise RuntimeError(
                    "agno no longer gives its MCP transport an httpx client "
                    "factory (toolbox.runtime)"
                )
            made.httpx_client_factory = _no_proxy(factory)
        return client

    mcp_module._build_fastmcp_client = build  # type: ignore[assignment]
    setattr(mcp_module, sentinel, True)


_install_loopback_no_proxy()
