"""One Toolbox child process per agent, started on first use.

:meth:`Supervisor.ensure` starts an agent's child when it is not running and
returns its port. The child gets its configuration and its secrets from the
loader (:func:`set_loader`, which reads ``agent_sources`` and the vault). The
configuration is written to ``<DATA_DIR>/toolbox/<agent_id>/tools.yaml`` with
mode 0600 and holds no secret value: those reach the child only through its
environment, which is exactly ``PATH``, ``HOME`` and the loader's names. The
child listens on 127.0.0.1 only.

A child that has not been used for ``IXORA_TOOLBOX_IDLE_SECONDS`` (default
900) is stopped by a reaper thread. "Used" means :meth:`Supervisor.ensure` or
:func:`toolbox.service.call`; agno's own calls during a run go straight to the
child, so the clock starts again at each run's connect. A run that lasts
longer than the idle time with no new run of the agent can lose its child.

The API runs one process (``docs/architecture.md``), so an in-memory table
keyed by agent id is the whole registry.
"""

from __future__ import annotations

import collections
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

READY_SECONDS = 15.0
STOP_SECONDS = 5.0
_TAIL_LINES = 40

# fn(agent_id) -> (config_yaml, env), or None when the agent has no Toolbox sources.
Loader = Callable[[str], "tuple[str, dict[str, str]] | None"]

_loader: Loader | None = None


class ToolboxError(Exception):
    """A Toolbox failure with a message a caller may show."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class ToolboxNotInstalled(ToolboxError):
    """The image has no Toolbox binary."""


class ToolboxUnavailable(ToolboxError):
    """The agent's child is not running and cannot start."""


def set_loader(fn: Loader) -> None:
    """Install the function that reads an agent's Toolbox config and secrets."""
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
    ``'`` doubled, and URL-encoded (a DSN's query string)."""
    forms = {
        value,
        quote_value(value),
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


@dataclass
class _Child:
    lock: threading.Lock = field(default_factory=threading.Lock)
    process: subprocess.Popen[bytes] | None = None
    port: int = 0
    # What the running child started on: its YAML and its secrets.
    config: str = ""
    env: dict[str, str] = field(default_factory=dict)
    last_used: float = 0.0
    error: str | None = None
    tail: collections.deque[str] = field(
        default_factory=lambda: collections.deque(maxlen=_TAIL_LINES)
    )

    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None


def _drain(stream: object, tail: collections.deque[str]) -> None:
    for raw in iter(stream.readline, b""):  # type: ignore[attr-defined]
        tail.append(raw.decode("utf-8", "replace").rstrip())


def _error_text(tail: collections.deque[str], env: dict[str, str]) -> str:
    """The child's ``Error:`` line, or the end of its stderr, masked."""
    lines = list(tail)
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].startswith("Error: "):
            return mask(concise("\n".join(lines[index:])[len("Error: ") :]), env)
    return mask("\n".join(lines[-5:]), env) or "Toolbox exited without a message"


class Supervisor:
    """The Toolbox children of this process, one per agent."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        idle_seconds: float | None = None,
        loader: Loader | None = None,
    ) -> None:
        self._data_dir = Path(data_dir) if data_dir is not None else None
        if idle_seconds is None:
            idle_seconds = float(os.environ.get("IXORA_TOOLBOX_IDLE_SECONDS") or 900)
        self.idle_seconds = idle_seconds
        self._loader = loader
        self._children: dict[str, _Child] = {}
        self._lock = threading.Lock()
        self._reaper: threading.Thread | None = None
        self._closed = threading.Event()

    # -- paths ---------------------------------------------------------------

    def _root(self) -> Path:
        if self._data_dir is None:
            from config import settings

            self._data_dir = Path(settings.runtime.data_dir)
        return self._data_dir / "toolbox"

    def _dir(self, agent_id: str) -> Path:
        if (
            not agent_id
            or agent_id in (".", "..")
            or "/" in agent_id
            or "\\" in agent_id
        ):
            raise ValueError(f"not an agent id: {agent_id!r}")
        return self._root() / agent_id

    def config_path(self, agent_id: str) -> Path:
        return self._dir(agent_id) / "tools.yaml"

    # -- table ---------------------------------------------------------------

    def _child(self, agent_id: str) -> _Child:
        with self._lock:
            return self._children.setdefault(agent_id, _Child())

    def _load(self, agent_id: str) -> tuple[str, dict[str, str]]:
        loader = self._loader or _loader
        if loader is None:
            raise ToolboxUnavailable("No Toolbox loader is installed")
        try:
            loaded = loader(agent_id)
        except Exception as exc:  # noqa: BLE001 — a source that cannot load is unavailable
            raise ToolboxUnavailable(
                f"Could not load the Toolbox sources of {agent_id!r}: {exc}"
            ) from exc
        if loaded is None:
            raise ToolboxUnavailable(f"Agent {agent_id!r} has no Toolbox sources")
        return loaded

    # -- lifecycle -----------------------------------------------------------

    def ensure(self, agent_id: str) -> int:
        """The port of the agent's running child; starts it when needed.

        Raises :class:`ToolboxNotInstalled` without the binary and
        :class:`ToolboxUnavailable` (with Toolbox's own message, secrets
        masked) when the child cannot start.
        """
        while True:
            child = self._child(agent_id)
            with child.lock:
                if not self._current(agent_id, child):
                    continue  # stop() retired it while this call waited
                if child.running():
                    child.last_used = time.monotonic()
                    return child.port
                return self._start(agent_id, child)

    def _current(self, agent_id: str, child: _Child) -> bool:
        with self._lock:
            return self._children.get(agent_id) is child

    def _start(self, agent_id: str, child: _Child) -> int:
        if not available():
            raise ToolboxNotInstalled("This image has no Toolbox binary")
        config, env = self._load(agent_id)
        path = self.config_path(agent_id)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(config)
        os.chmod(path, 0o600)

        port = free_port()
        child.tail.clear()
        child.config, child.env = config, dict(env)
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
            env=child_env(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        reader = threading.Thread(
            target=_drain,
            args=(process.stderr, child.tail),
            name=f"toolbox-stderr-{agent_id}",
            daemon=True,
        )
        reader.start()
        child.process, child.port = process, port

        if not self._ready(process, port):
            exited = process.poll() is not None
            self._terminate(child)
            reader.join(1)
            child.error = (
                _error_text(child.tail, env)
                if exited
                else f"Toolbox did not answer within {READY_SECONDS:.0f} seconds"
            )
            raise ToolboxUnavailable(child.error)
        child.error = None
        child.last_used = time.monotonic()
        self._start_reaper()
        logger.info("toolbox: started agent %s on 127.0.0.1:%d", agent_id, port)
        return port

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

    def _terminate(self, child: _Child) -> None:
        process = child.process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(STOP_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        child.process = None

    def restart(self, agent_id: str) -> None:
        """Stop the agent's child when the configuration or the secrets it
        would load now differ from those it runs on; the next use starts it
        on the current ones. A child that runs on the current ones keeps
        running, so a run in flight keeps its tools across an apply that
        changed nothing."""
        while True:
            child = self._child(agent_id)
            with child.lock:
                if not self._current(agent_id, child):
                    continue  # retired while this call waited: act on the new one
                if child.running():
                    try:
                        loaded = self._load(agent_id)
                    except ToolboxError:
                        loaded = None
                    if loaded == (child.config, child.env):
                        return
                self._retire(agent_id, child)
                return

    def stop(self, agent_id: str) -> None:
        """Stop the agent's child, clear its error and remove its directory.
        Acts on the agent's current entry: one retired while this call waited
        is passed over, so its directory is never removed under a newer
        child."""
        while True:
            child = self._child(agent_id)
            with child.lock:
                if not self._current(agent_id, child):
                    continue
                self._retire(agent_id, child)
                return

    def _retire(self, agent_id: str, child: _Child) -> None:
        """Under ``child.lock``: stop it, remove its directory and take it out
        of the table, so a waiting :meth:`ensure` starts a fresh one and no
        start writes into a directory being removed."""
        self._terminate(child)
        shutil.rmtree(self._dir(agent_id), ignore_errors=True)
        with self._lock:
            if self._children.get(agent_id) is child:
                del self._children[agent_id]

    def stop_all(self) -> None:
        self._closed.set()
        with self._lock:
            agents = list(self._children)
        for agent_id in agents:
            try:
                self.stop(agent_id)
            except Exception:  # noqa: BLE001 — stop the others
                logger.exception("toolbox: could not stop agent %s", agent_id)

    def state(self, agent_id: str) -> str:
        """``running``, ``stopped`` or ``error`` (the last start failed)."""
        with self._lock:
            child = self._children.get(agent_id)
        if child is None:
            return "stopped"
        if child.running():
            return "running"
        return "error" if child.error else "stopped"

    def error(self, agent_id: str) -> str | None:
        """The last start failure's message, masked."""
        with self._lock:
            child = self._children.get(agent_id)
        return None if child is None else child.error

    def touch(self, agent_id: str) -> dict[str, str]:
        """Mark the agent's child used; returns its secrets for masking."""
        with self._lock:
            child = self._children.get(agent_id)
        if child is None:
            return {}
        child.last_used = time.monotonic()
        return child.env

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
            self.reap_idle()

    def reap_idle(self) -> list[str]:
        """Stop every child unused for ``idle_seconds``; returns their agents."""
        now = time.monotonic()
        with self._lock:
            idle = [
                agent_id
                for agent_id, child in self._children.items()
                if child.running() and now - child.last_used >= self.idle_seconds
            ]
        stopped = []
        for agent_id in idle:
            child = self._child(agent_id)
            if not child.lock.acquire(blocking=False):
                continue  # starting or stopping right now
            try:
                if child.running() and now - child.last_used >= self.idle_seconds:
                    self._terminate(child)
                    stopped.append(agent_id)
            finally:
                child.lock.release()
        for agent_id in stopped:
            logger.info("toolbox: stopped idle agent %s", agent_id)
        return stopped
