"""Toolbox child processes, one per process key, shared by the runs that use it.

A :class:`ProcessKey` names what a process serves: an agent version's own
connections (``agent``), the same with a run's overrides (``override``), one
connection for ``explore``, or one explore ``tool`` call (never shared). Each
source in the key carries its connection id and credential version, so a
``connections update`` or an apply gives new runs a new key, and so a new
process, with no other bookkeeping.

**Leases and calls.** A run holds a :class:`Lease` on its process for its
whole length (taken by the run guard or the agent's pre-hook, adopted by the
toolkit, released at the run's ``close``). Each tool call counts as
``in_flight`` from :meth:`Supervisor.begin_call` to :meth:`Supervisor.end_call`.
The reaper stops a process only when both counts are zero and it is draining
or has been idle for ``IXORA_TOOLBOX_IDLE_SECONDS``, so a run in flight never
loses its child.

**Drain and stop.** :meth:`Supervisor.drain` marks the processes a key
predicate matches as draining (apply, ``connections update`` and ``remove``,
``agents delete``): a lease for the same key is still granted on a draining
process (the run was loaded at that version), and it stops when both counts
reach zero. :meth:`Supervisor.stop` stops the matching processes at once
(a disabled or removed owner): calls in flight fail and leases end.

**One lock.** Lease, call start, drain, stop and the reaper's decision run
under one lock; a process chosen to stop is marked ``stopping`` under it
before it is terminated, so no lease lands on it. A key has a list of
processes, so a stopping process and its replacement can exist together. A
child is started outside the lock (``starting``); leases for its key wait for
the start.

**Ceiling.** At most ``IXORA_TOOLBOX_MAX_PROCESSES`` processes run. A start
over the ceiling stops the least recently used process with no lease and no
call (``override`` ones first, then ``explore``, then ``agent``), or raises
:class:`ToolboxAtCapacity`. Nothing waits.

**Calls in flight.** A process runs at most ``IXORA_TOOLBOX_MAX_CALLS`` calls
at once. :meth:`Supervisor.begin_call` waits for a free slot for up to
``wait`` seconds and then raises :class:`ToolboxBusy`, with nothing run. The
cap bounds the sessions or requests a process opens on any of its sources,
which Toolbox itself does not bound on every type (MySQL's pool, an HTTP
API).

**Pooled client.** Each process has one long-lived MCP client, owned by one
task on the event loop that first asked for it (:meth:`Supervisor.session`).
A stop from another thread signals that task with
``loop.call_soon_threadsafe``. A caller on another event loop gets a client
of its own for the call.

Each process writes its configuration to
``<DATA_DIR>/toolbox/<key digest>/<serial>/tools.yaml`` (mode 0600, no secret
vault value: the values reach the child only through its environment, which
is exactly ``PATH``, ``HOME`` and the loader's names; a credential a document
writes as literal text is in the file, and Toolbox's text has it masked), and
the directory is
removed when the process stops. The child listens on 127.0.0.1 only. The API
runs one process (``docs/architecture.md``), so this in-memory table is the
whole registry.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import contextvars
import hashlib
import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import httpx

logger = logging.getLogger(__name__)

READY_SECONDS = 15.0
STOP_SECONDS = 5.0
CALL_SECONDS = 60
_TAIL_LINES = 40

Kind = Literal["agent", "override", "explore", "tool"]
# Which idle process the ceiling stops first.
_EVICTION = {"override": 0, "explore": 1, "tool": 1, "agent": 2}


@dataclass(frozen=True)
class ProcessKey:
    """What one Toolbox process serves (module docs). ``sources`` holds
    ``(source, connection id, credential version)``, sorted by source."""

    kind: Kind
    agent_id: str | None
    version: int | None
    sources: tuple[tuple[str, str, int], ...]

    def connection_ids(self) -> set[str]:
        return {connection for _, connection, _ in self.sources}

    def digest(self) -> str:
        text = json.dumps([self.kind, self.agent_id, self.version, self.sources])
        return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class SourceAudit:
    """What a call on one source runs as, for the audit fields
    (:mod:`runtime.audit`); never a secret."""

    connection: str
    connection_id: str
    ran_as: str


@dataclass
class Rendered:
    """A process's configuration: the Toolbox YAML, the secret values it
    references by child name, each source's audit fields, and the literal
    credentials its documents hold (masked in Toolbox's text, never put in
    the child's environment)."""

    config: str
    env: dict[str, str]
    audit: dict[str, SourceAudit] = field(default_factory=dict)
    literals: dict[str, str] = field(default_factory=dict)


# fn(key, actor, run_id) -> the process's configuration. ``actor`` (a
# principal) and ``run_id`` are who started it, for the vault audit.
Loader = Callable[[ProcessKey, Any, "str | None"], Rendered]

_loader: Loader | None = None


class ToolboxError(Exception):
    """A Toolbox failure with a message a caller may show."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ToolboxNotInstalled(ToolboxError):
    """The image has no Toolbox binary."""


class ToolboxUnavailable(ToolboxError):
    """The process is not running and cannot start."""


class ToolboxAtCapacity(ToolboxError):
    """Every process the ceiling allows holds a run or a call."""


class ToolboxBusy(ToolboxAtCapacity):
    """Every call slot of a process stayed taken; nothing ran."""


def set_loader(fn: Loader) -> None:
    """Install the function that renders a key's configuration and secrets."""
    global _loader
    _loader = fn


def binary() -> str:
    """The Toolbox binary's absolute path, found on the API's own ``PATH``
    (``IXORA_TOOLBOX_BIN`` overrides the name), so the child's environment
    never decides which program runs. The bare name when it is not found
    (:func:`available` is False)."""
    name = os.environ.get("IXORA_TOOLBOX_BIN") or "toolbox"
    return shutil.which(name) or name


def available() -> bool:
    """True when the Toolbox binary is on ``PATH`` (or at ``IXORA_TOOLBOX_BIN``)."""
    return shutil.which(binary()) is not None


def quote_value(value: str) -> str:
    """A secret value as the child's environment carries it: the renderer
    writes every reference single-quoted, so each ``'`` is doubled."""
    return value.replace("'", "''")


def child_env(env: dict[str, str]) -> dict[str, str]:
    """The child's whole environment: ``env``, then ``PATH`` and ``HOME``,
    which a declared name cannot replace (the manifest also refuses them)."""
    return {
        **{name: quote_value(value) for name, value in env.items()},
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/"),
    }


def echoes(value: str) -> list[str]:
    """The forms in which a driver can echo a secret value: as sent, with
    ``'`` doubled, with ``"`` and ``\\`` escaped (Toolbox quotes its own
    document so in a parse error), and URL-encoded (a DSN's query string)."""
    forms = {
        value,
        quote_value(value),
        json.dumps(value)[1:-1],
        urllib.parse.quote_plus(value),
        urllib.parse.quote(value, safe=""),
    }
    return sorted(forms, key=len, reverse=True)


def mask(text: str, env: dict[str, str]) -> str:
    """``text`` with every secret value of ``env``, in each form a driver can
    echo it (:func:`echoes`), replaced."""
    forms = sorted(
        {form for value in env.values() if value for form in echoes(value)},
        key=len,
        reverse=True,
    )
    for form in forms:
        text = text.replace(form, "***")
    return text


def concise(error: str) -> str:
    """A connect error with one line per attempt (pgx tries TLS first, then
    plain text, on each address) reduced to its first line and the last
    attempt, which names the reason, such as a refused password."""
    head, *attempts = error.split("\n\t")
    return f"{head.rstrip()} {attempts[-1].strip()}" if attempts else error


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


State = Literal["starting", "running", "draining", "stopping", "stopped"]


@dataclass(eq=False)
class Process:
    """One Toolbox child and its counts. Fields change under the
    supervisor's lock."""

    key: ProcessKey
    serial: int
    private: bool = False
    state: State = "starting"
    process: subprocess.Popen[bytes] | None = None
    port: int = 0
    env: dict[str, str] = field(default_factory=dict)
    # Every value masked in the child's text: ``env`` and the literals.
    masks: dict[str, str] = field(default_factory=dict)
    audit: dict[str, SourceAudit] = field(default_factory=dict)
    leases: int = 0
    in_flight: int = 0
    last_used: float = 0.0
    error: str | None = None
    # A drain that came while it started: it drains once it runs.
    drain_requested: bool = False
    started: threading.Event = field(default_factory=threading.Event)
    tail: collections.deque[str] = field(
        default_factory=lambda: collections.deque(maxlen=_TAIL_LINES)
    )
    # The pooled client, owned by one task on ``loop``.
    loop: asyncio.AbstractEventLoop | None = None
    owner: asyncio.Task[None] | None = None
    client: Any = None
    ready: asyncio.Event | None = None
    closing: asyncio.Event | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def serves(self) -> bool:
        """Running or draining, with a live child: it takes calls."""
        return self.state in ("running", "draining") and self.alive()


class Lease:
    """One run's (or one request's) hold on a process. :meth:`adopt` hands
    it over once: a guard's lease adopted by the run that it started."""

    def __init__(
        self,
        supervisor: Supervisor,
        process: Process,
        actor: Any = None,
        run_id: str | None = None,
    ) -> None:
        self._supervisor = supervisor
        self.process = process
        # Who took it, for the vault audit of a restart (begin_call).
        self.actor = actor
        self.run_id = run_id
        self.released = False
        self.adopted = False

    @property
    def key(self) -> ProcessKey:
        return self.process.key

    def adopt(self) -> bool:
        """Take this lease over; False when it was released or taken."""
        with self._supervisor._lock:
            if self.released or self.adopted:
                return False
            self.adopted = True
            return True

    def release(self) -> None:
        """End the hold (once). A draining or private process with no lease
        and no call left stops."""
        self._supervisor._release(self)


def _drain_stream(stream: object, tail: collections.deque[str]) -> None:
    for raw in iter(stream.readline, b""):  # type: ignore[attr-defined]
        tail.append(raw.decode("utf-8", "replace").rstrip())


def _error_text(tail: collections.deque[str], env: dict[str, str]) -> str:
    """The child's ``Error:`` line, or the end of its stderr, masked."""
    lines = list(tail)
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith("Error: "):
            return mask(concise("\n".join(lines[index:])[len("Error: ") :]), env)
    return mask("\n".join(lines[-5:]), env) or "Toolbox exited without a message"


def timeout_text(
    what: str, sources: list[str], lines: list[str], masks: dict[str, str]
) -> str:
    """``what`` (a start or load that timed out) naming the configuration's
    sources, with the end of what Toolbox printed so far, masked: a slow or
    unreachable source of any type says which one and why, if Toolbox
    said."""
    text = f"{what}; sources: {', '.join(sources) or 'none'}"
    printed = mask("\n".join(line for line in lines[-5:] if line.strip()), masks)
    return f"{text}. Toolbox printed: {printed}" if printed else text


def build_client(url: str) -> Any:
    """agno's MCP client for one Toolbox process (``trust_env=False``
    through :func:`toolbox.runtime._install_loopback_no_proxy`)."""
    from agno.tools.mcp.mcp import _build_fastmcp_client

    return _build_fastmcp_client(
        "streamable-http", {"url": url}, None, CALL_SECONDS, "legacy"
    )


class Supervisor:
    """This API process's Toolbox children (module docs)."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        idle_seconds: float | None = None,
        max_processes: int | None = None,
        max_calls: int | None = None,
        loader: Loader | None = None,
    ) -> None:
        self._data_dir = Path(data_dir) if data_dir is not None else None
        if idle_seconds is None or max_processes is None or max_calls is None:
            from config import settings

            if idle_seconds is None:
                idle_seconds = float(settings.tools.toolbox_idle_seconds)
            if max_processes is None:
                max_processes = int(settings.tools.toolbox_max_processes)
            if max_calls is None:
                max_calls = int(settings.tools.toolbox_max_calls)
        self.idle_seconds = idle_seconds
        self.max_processes = max_processes
        self.max_calls = max_calls
        self._loader = loader
        self._procs: dict[ProcessKey, list[Process]] = {}
        self._lock = threading.Lock()
        # Signalled when a call ends or a process stops (call slots).
        self._slots = threading.Condition(self._lock)
        self._serial = 0
        self._errors: dict[ProcessKey, str] = {}
        self._reaper: threading.Thread | None = None
        self._closed = threading.Event()

    # -- paths ---------------------------------------------------------------

    def _root(self) -> Path:
        if self._data_dir is None:
            from config import settings

            self._data_dir = Path(settings.runtime.data_dir)
        return self._data_dir / "toolbox"

    def directory(self, proc: Process) -> Path:
        return self._root() / proc.key.digest() / str(proc.serial)

    def config_path(self, proc: Process) -> Path:
        return self.directory(proc) / "tools.yaml"

    def remove_files(self) -> None:
        """Remove the configuration files a former API process left behind
        (it stopped without stopping its children). Called once at startup,
        before the first lease; it removes nothing once a process runs."""
        with self._lock:
            if self._procs:
                return
            shutil.rmtree(self._root(), ignore_errors=True)

    # -- leases --------------------------------------------------------------

    def lease(
        self,
        key: ProcessKey,
        *,
        actor: Any = None,
        run_id: str | None = None,
        render: Callable[[], Rendered] | None = None,
        private: bool = False,
    ) -> Lease:
        """A lease on ``key``'s process: the running one, or a draining one
        (the run was loaded at that version), else a new one. ``private``
        (an explore ``tool`` call) always starts its own process, which stops
        when its lease ends; ``render`` replaces the loader for it.

        Raises :class:`ToolboxAtCapacity` at the ceiling,
        :class:`ToolboxNotInstalled` without the binary, and
        :class:`ToolboxUnavailable` (Toolbox's message, secrets masked) when
        the child cannot start."""
        dead: list[Process] = []
        try:
            with self._lock:
                proc = None if private else self._usable(key, dead)
                start = proc is None
                if proc is None:
                    proc = self._new(key, private, dead)
                proc.leases += 1
                lease = Lease(self, proc, actor, run_id)
        finally:
            for gone in dead:
                self._terminate_soon(gone)
        if start:
            try:
                self._start(proc, actor, run_id, render)
            except BaseException:
                lease.release()
                raise
        elif not proc.started.wait(READY_SECONDS + STOP_SECONDS) or not proc.serves():
            lease.release()
            raise ToolboxUnavailable(
                proc.error or "The Toolbox process stopped while it started"
            )
        return lease

    def lease_serving(
        self, key: ProcessKey, *, actor: Any = None, run_id: str | None = None
    ) -> Lease | None:
        """A lease on ``key``'s process when one already serves, else None,
        without waiting: what code on the event loop may take (a start, or a
        wait for one, blocks for up to the start timeout). Raises
        :class:`ToolboxAtCapacity` when none serves and the ceiling leaves
        no room for one, so the caller can refuse at once."""
        dead: list[Process] = []
        try:
            with self._lock:
                proc = self._usable(key, dead)
                if proc is None or not proc.serves():
                    if proc is None and len(self._live()) >= self.max_processes:
                        if not any(
                            p.state != "starting" and p.leases == 0 and p.in_flight == 0
                            for p in self._live()
                        ):
                            raise ToolboxAtCapacity(
                                f"Every one of the {self.max_processes} Toolbox "
                                "processes is busy. Try again in a few seconds."
                            )
                    return None
                proc.leases += 1
                return Lease(self, proc, actor, run_id)
        finally:
            for gone in dead:
                self._terminate_soon(gone)

    def _usable(self, key: ProcessKey, dead: list[Process]) -> Process | None:
        """Under the lock: the newest process of ``key`` that takes a lease.
        A running one whose child died is marked stopping (into ``dead``)."""
        found: Process | None = None
        for proc in self._procs.get(key, []):
            if proc.private:
                continue
            if proc.state in ("running", "draining") and not proc.alive():
                proc.state = "stopping"
                dead.append(proc)
                continue
            if proc.state in ("starting", "running", "draining"):
                if (
                    found is None
                    or found.state == "draining"
                    or proc.state != "draining"
                ):
                    found = proc
        return found

    def _live(self) -> list[Process]:
        return [
            p
            for procs in self._procs.values()
            for p in procs
            if p.state in ("starting", "running", "draining")
        ]

    def _new(self, key: ProcessKey, private: bool, dead: list[Process]) -> Process:
        """Under the lock: a new ``starting`` process of ``key``, after making
        room under the ceiling (module docs)."""
        live = self._live()
        if len(live) >= self.max_processes:
            idle = [
                p
                for p in live
                if p.state != "starting" and p.leases == 0 and p.in_flight == 0
            ]
            if not idle:
                raise ToolboxAtCapacity(
                    f"Every one of the {self.max_processes} Toolbox processes is "
                    "busy. Try again in a few seconds."
                )
            victim = min(idle, key=lambda p: (_EVICTION[p.key.kind], p.last_used))
            victim.state = "stopping"
            dead.append(victim)
            logger.info(
                "toolbox: ceiling %d reached, stopping idle %s process %s",
                self.max_processes,
                victim.key.kind,
                victim.key.digest(),
            )
        self._serial += 1
        proc = Process(key=key, serial=self._serial, private=private)
        proc.last_used = time.monotonic()
        self._procs.setdefault(key, []).append(proc)
        return proc

    def _release(self, lease: Lease) -> None:
        with self._lock:
            if lease.released:
                return
            lease.released = True
            proc = lease.process
            proc.leases -= 1
            stop = self._done(proc)
        if stop:
            self._terminate_soon(proc)

    def _done(self, proc: Process) -> bool:
        """Under the lock: mark a draining or private process with no lease
        and no call stopping; True when it was."""
        if (
            proc.leases == 0
            and proc.in_flight == 0
            and (proc.state == "draining" or (proc.private and proc.state == "running"))
        ):
            proc.state = "stopping"
            return True
        return False

    # -- calls ---------------------------------------------------------------

    def begin_call(self, lease: Lease, *, wait: float = CALL_SECONDS) -> Process:
        """Count one call on the lease's process, waiting up to ``wait``
        seconds for one of its :attr:`max_calls` slots (:class:`ToolboxBusy`
        after that). A process that no longer serves is replaced once: the
        lease moves to the key's current process (which may start). Raises
        :class:`ToolboxUnavailable` otherwise."""
        deadline = time.monotonic() + wait
        for attempt in (0, 1):
            dead: list[Process] = []
            with self._lock:
                proc = lease.process
                if proc.state in ("running", "draining") and not proc.alive():
                    proc.state = "stopping"
                    dead.append(proc)
                ok = proc.serves() and not lease.released
                while ok and proc.in_flight >= self.max_calls:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise ToolboxBusy(
                            f"Every one of the {self.max_calls} call slots of the "
                            f"Toolbox process of {lease.key.agent_id or 'this connection'} "
                            "is busy; nothing ran. Try again in a few seconds."
                        )
                    self._slots.wait(left)
                    ok = proc.serves() and not lease.released
                if ok:
                    proc.in_flight += 1
                    proc.last_used = time.monotonic()
            for gone in dead:
                self._terminate_soon(gone)
            if ok:
                return proc
            if attempt or lease.released or proc.private:
                break
            moved = self.lease(proc.key, actor=lease.actor, run_id=lease.run_id)
            with self._lock:
                old, lease.process = lease.process, moved.process
                moved.released = True  # its count now belongs to ``lease``
                old.leases -= 1
                stop = self._done(old)
            if stop:
                self._terminate_soon(old)
        raise ToolboxUnavailable(
            f"The Toolbox process of {lease.key.agent_id or 'this connection'} "
            "stopped; nothing ran. Try again."
        )

    def end_call(self, proc: Process) -> None:
        with self._lock:
            proc.in_flight -= 1
            self._slots.notify_all()
            proc.last_used = time.monotonic()
            stop = self._done(proc)
        if stop:
            self._terminate_soon(proc)

    def broken(self, proc: Process) -> None:
        """A call on the pooled client failed in transport: stop the process,
        so the next lease or call starts a fresh one."""
        with self._lock:
            if proc.state in ("stopping", "stopped"):
                return
            proc.state = "stopping"
        self._terminate_soon(proc)

    @contextlib.asynccontextmanager
    async def session(self, proc: Process) -> AsyncIterator[Any]:
        """An MCP session on ``proc``: its pooled client on the loop that
        owns it, else a client of the call's own."""
        loop = asyncio.get_running_loop()
        with self._lock:
            if proc.loop is None and proc.serves():
                proc.loop = loop
                proc.ready, proc.closing = asyncio.Event(), asyncio.Event()
                proc.owner = loop.create_task(
                    self._own(proc), context=contextvars.Context()
                )
            pooled = proc.loop is loop
        if not pooled:
            async with build_client(proc.url) as own:
                yield own
            return
        assert proc.ready is not None
        await proc.ready.wait()
        if proc.client is None:
            raise ToolboxUnavailable(
                proc.error or "The Toolbox process's MCP client could not connect"
            )
        yield proc.client

    async def _own(self, proc: Process) -> None:
        """The pooled client's owner task: it enters and exits the client,
        so no anyio cancel scope crosses tasks."""
        assert proc.ready is not None and proc.closing is not None
        try:
            async with build_client(proc.url) as client:
                proc.client = client
                proc.ready.set()
                await proc.closing.wait()
        except Exception as exc:  # noqa: BLE001 — the waiting calls report it
            logger.warning("toolbox: the pooled client of %s failed: %s", proc.key, exc)
            self.broken(proc)
        finally:
            proc.client = None
            proc.ready.set()

    # -- drain, stop ---------------------------------------------------------

    def drain(self, match: Callable[[ProcessKey], bool]) -> int:
        """Mark every matching running process draining; returns how many.
        One with no lease and no call stops now."""
        stopping: list[Process] = []
        marked = 0
        with self._lock:
            # A failed start of a drained key is not that key's state now.
            for key in [k for k in self._errors if match(k)]:
                del self._errors[key]
            for key, procs in self._procs.items():
                if not match(key):
                    continue
                for proc in procs:
                    if proc.state == "starting":
                        proc.drain_requested = True
                        marked += 1
                    elif proc.state == "running":
                        proc.state = "draining"
                        marked += 1
                        if self._done(proc):
                            stopping.append(proc)
        for proc in stopping:
            self._terminate_soon(proc)
        return marked

    def stop(self, match: Callable[[ProcessKey], bool]) -> int:
        """Stop every matching process now; returns how many. Calls in
        flight fail and their leases end."""
        stopping: list[Process] = []
        with self._lock:
            for key, procs in self._procs.items():
                if match(key):
                    for proc in procs:
                        if proc.state not in ("stopping", "stopped"):
                            proc.state = "stopping"
                            stopping.append(proc)
        for proc in stopping:
            self._terminate(proc)
        return len(stopping)

    def stop_all(self) -> None:
        self._closed.set()
        self.stop(lambda key: True)

    # -- views ---------------------------------------------------------------

    def processes(self, match: Callable[[ProcessKey], bool]) -> list[Process]:
        """The matching processes that are not stopped."""
        with self._lock:
            return [
                p
                for key, procs in self._procs.items()
                if match(key)
                for p in procs
                if p.state != "stopped"
            ]

    def state(self, match: Callable[[ProcessKey], bool]) -> tuple[str, int, str | None]:
        """``(state, processes, error)`` over the matching keys: ``running``
        when one runs, ``draining`` when every live one drains, ``error``
        when the last start failed, else ``stopped``."""
        live = [p for p in self.processes(match) if p.state in ("running", "draining")]
        with self._lock:
            errors = [e for key, e in self._errors.items() if match(key)]
        if any(p.state == "running" for p in live):
            return "running", len(live), None
        if live:
            return "draining", len(live), None
        if errors:
            return "error", 0, errors[-1]
        return "stopped", 0, None

    # -- start and terminate --------------------------------------------------

    def _render(
        self,
        key: ProcessKey,
        actor: Any,
        run_id: str | None,
        render: Callable[[], Rendered] | None = None,
    ) -> Rendered:
        loader = self._loader or _loader
        if render is None and loader is None:
            raise ToolboxUnavailable("No Toolbox loader is installed")
        try:
            if render is not None:
                return render()
            assert loader is not None
            return loader(key, actor, run_id)
        except ToolboxError:
            raise
        except Exception as exc:  # noqa: BLE001 — a source that cannot load is unavailable
            raise ToolboxUnavailable(
                f"Could not load the Toolbox sources of "
                f"{key.agent_id or 'the connection'}: {exc}"
            ) from exc

    def _start(
        self,
        proc: Process,
        actor: Any,
        run_id: str | None,
        render: Callable[[], Rendered] | None,
    ) -> None:
        try:
            if not available():
                raise ToolboxNotInstalled("This image has no Toolbox binary")
            rendered = self._render(proc.key, actor, run_id, render)
            self._spawn(proc, rendered)
        except ToolboxError as exc:
            with self._lock:
                proc.error = exc.detail
                proc.state = "stopping"
                self._errors[proc.key] = exc.detail
            proc.started.set()
            self._terminate(proc)
            raise
        except BaseException:
            with self._lock:
                proc.state = "stopping"
            proc.started.set()
            self._terminate(proc)
            raise
        with self._lock:
            self._errors.pop(proc.key, None)
            proc.last_used = time.monotonic()
            # A drain or a stop may have come while it started.
            running = proc.state == "starting"
            if running:
                proc.state = "draining" if proc.drain_requested else "running"
        proc.started.set()
        if not running:
            self._terminate(proc)
            raise ToolboxUnavailable("The Toolbox process was stopped while it started")
        self._start_reaper()

    def _spawn(self, proc: Process, rendered: Rendered) -> None:
        path = self.config_path(proc)
        self._root().parent.mkdir(parents=True, exist_ok=True)
        # Each directory of the path is the owner's alone (mkdir's mode
        # applies only to the leaf, and only under the umask).
        for directory in (self._root(), path.parent.parent, path.parent):
            directory.mkdir(exist_ok=True, mode=0o700)
            os.chmod(directory, 0o700)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(rendered.config)
        os.chmod(path, 0o600)
        port = free_port()
        proc.env, proc.audit = dict(rendered.env), dict(rendered.audit)
        proc.masks = {**rendered.literals, **rendered.env}
        process = subprocess.Popen(
            [
                binary(),
                "--config",
                str(path),
                "--address",
                "127.0.0.1",
                "--port",
                str(port),
                "--disable-reload",
                "--disable-version-check",
            ],
            env=child_env(rendered.env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        reader = threading.Thread(
            target=_drain_stream,
            args=(process.stderr, proc.tail),
            name=f"toolbox-stderr-{proc.key.digest()}-{proc.serial}",
            daemon=True,
        )
        reader.start()
        proc.process, proc.port = process, port
        if not self._ready(process, port):
            exited = process.poll() is not None
            reader.join(1)
            raise ToolboxUnavailable(
                _error_text(proc.tail, proc.masks)
                if exited
                else timeout_text(
                    f"Toolbox did not answer within {READY_SECONDS:.0f} seconds",
                    [name for name, *_ in proc.key.sources],
                    list(proc.tail),
                    proc.masks,
                )
            )
        logger.info(
            "toolbox: started %s process %s (%s) on 127.0.0.1:%d",
            proc.key.kind,
            proc.key.digest(),
            proc.key.agent_id or "explore",
            port,
        )

    def _ready(self, process: subprocess.Popen[bytes], port: int) -> bool:
        deadline = time.monotonic() + READY_SECONDS
        url = f"http://127.0.0.1:{port}/healthz"
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return False
            try:
                if httpx.get(url, timeout=1, trust_env=False).status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.05)
        return False

    def _terminate_soon(self, proc: Process) -> None:
        """Terminate ``proc`` (marked stopping) without blocking the caller."""
        threading.Thread(
            target=self._terminate, args=(proc,), name="toolbox-stop", daemon=True
        ).start()

    def _terminate(self, proc: Process) -> None:
        """Stop a process marked ``stopping``: signal its pooled client,
        end the child, remove its directory and take it out of the table."""
        loop, closing = proc.loop, proc.closing
        if loop is not None and closing is not None and not loop.is_closed():
            with contextlib.suppress(RuntimeError):  # the loop closed meanwhile
                loop.call_soon_threadsafe(closing.set)
        process = proc.process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        directory = self.directory(proc)
        shutil.rmtree(directory, ignore_errors=True)
        with contextlib.suppress(OSError):
            directory.parent.rmdir()  # only when no other process of the key uses it
        with self._lock:
            proc.state = "stopped"
            self._slots.notify_all()  # callers waiting for a slot of it
            procs = self._procs.get(proc.key, [])
            if proc in procs:
                procs.remove(proc)
            if not procs:
                self._procs.pop(proc.key, None)
        proc.started.set()
        if process is not None:
            logger.info(
                "toolbox: stopped %s process %s", proc.key.kind, proc.key.digest()
            )

    # -- idle stop -----------------------------------------------------------

    def _start_reaper(self) -> None:
        with self._lock:
            if self._reaper is not None and self._reaper.is_alive():
                return
            self._reaper = threading.Thread(
                target=self._reap, name="toolbox-reaper", daemon=True
            )
            self._reaper.start()

    def _reap(self) -> None:
        interval = max(0.05, min(30.0, self.idle_seconds / 4))
        while not self._closed.wait(interval):
            try:
                self.reap()
            except Exception:  # noqa: BLE001 — the reaper keeps going
                logger.exception("toolbox: the reaper failed")

    def reap(self) -> list[ProcessKey]:
        """Stop every process with no lease and no call that drains, has
        been idle for ``idle_seconds``, or whose child died; returns their
        keys."""
        now = time.monotonic()
        stopping: list[Process] = []
        with self._lock:
            for procs in self._procs.values():
                for proc in procs:
                    if proc.state not in ("running", "draining"):
                        continue
                    died = not proc.alive()
                    idle = (
                        proc.leases == 0
                        and proc.in_flight == 0
                        and (
                            proc.state == "draining"
                            or now - proc.last_used >= self.idle_seconds
                        )
                    )
                    if died or idle:
                        proc.state = "stopping"
                        stopping.append(proc)
        for proc in stopping:
            self._terminate(proc)
        return [proc.key for proc in stopping]
