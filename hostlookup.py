"""Host lookups with a bound, for hosts that someone other than the operator
chooses: a toolkit's or model provider's URL (:mod:`toolkits.ssrf`), and an
IBM i connection's host (:mod:`mapepire.connection`).

The callers run on shared thread pools (sync request handlers, asyncio's
default executor), and getaddrinfo has no timeout: a host whose DNS never
answers would hold the caller's thread for as long as the system resolver
retries. Each lookup therefore runs on a daemon thread of its own, which keeps
its slot until getaddrinfo returns (it cannot be cancelled), and the caller
waits at most _LOOKUP_SECONDS. With every slot taken, a lookup is refused at
once instead of waiting. The person who chose the host holds one of the slots
at most, until the lookup ends, so one person's DNS cannot take the others'
slots (each person's service accounts count as that person). Lookups of the
same person, host and port that start within _JOIN_SECONDS of a lookup share
it (runs that connect one person's toolkit at the same moment) and wait for it
only until it is that old. A lookup of another host of the same person that
starts while that person's lookup is under _JOIN_SECONDS old (two of their
connections, or their toolkit while a job opens on their connection) waits
for it to end, at most until _JOIN_SECONDS after it arrived, then tries
again.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from concurrent.futures import Future
from typing import Any

_LOOKUP_THREADS = 4
_LOOKUP_SECONDS = 3.0
_LOOKUPS_PER_PERSON = 1
_JOIN_SECONDS = 0.5
_Infos = list[tuple[Any, ...]]
_lookups = threading.BoundedSemaphore(_LOOKUP_THREADS)
_running: dict[str, int] = {}  # lookups running, by person
_joinable: dict[tuple[str, str, int], tuple[Future[_Infos], float]] = {}
_running_lock = threading.Lock()


class LookupRefused(Exception):
    """The host was not looked up (every slot, or the person's, is taken), or
    did not resolve in time."""


class LookupBusy(LookupRefused):
    """The host was not looked up: every slot, or the person's, is taken. It
    says nothing about the host's DNS, and a moment later it may be looked up."""


def _start_counting(key: tuple[str, str, int]) -> Future[_Infos]:
    """Count a new lookup against its person and a slot (``_running_lock`` held),
    or refuse it at once."""
    person, host, _ = key
    if _running.get(person, 0) >= _LOOKUPS_PER_PERSON:
        raise LookupBusy(
            f"{host} was not looked up: another address lookup for the same "
            "person is running; try again"
        )
    if not _lookups.acquire(blocking=False):
        raise LookupBusy(
            f"{host} was not looked up: too many address lookups are running; try again"
        )
    _running[person] = _running.get(person, 0) + 1
    found: Future[_Infos] = Future()
    _joinable[key] = (found, time.monotonic())
    return found


def _young(person: str, arrived: float) -> Future[_Infos] | None:
    """The person's running lookup when it is under _JOIN_SECONDS old and a
    caller that arrived at ``arrived`` may still wait for it (``_running_lock``
    held). A running lookup is joinable until it ends; one already answered is
    not waited for, so it cannot keep a caller looping."""
    now = time.monotonic()
    if now - arrived >= _JOIN_SECONDS:
        return None
    for (who, _, _), (found, started) in _joinable.items():
        if who == person and not found.done() and now - started < _JOIN_SECONDS:
            return found
    return None


def getaddrinfo(host: str, port: int, person: str) -> _Infos:
    """``socket.getaddrinfo(host, port, type=SOCK_STREAM)`` for ``person``, who
    chose the host, within the bounds above. Raises :class:`LookupRefused`
    (:class:`LookupBusy` when the slots are taken), or what getaddrinfo raises
    (``OSError``, ``UnicodeError``)."""
    key = (person, host, port)
    arrived = time.monotonic()
    while True:
        running = None
        with _running_lock:
            joined = _joinable.get(key)
            if joined is None or time.monotonic() - joined[1] >= _JOIN_SECONDS:
                joined = None
                running = _young(person, arrived)
                if running is None:
                    found = _start_counting(key)
        if running is None:
            break
        # The person's young lookup of another host: wait for it outside the
        # lock (it takes milliseconds when the DNS answers), then look again.
        with contextlib.suppress(Exception):
            running.result(timeout=arrived + _JOIN_SECONDS - time.monotonic())
    if joined is not None:  # wait outside the lock: the lookup needs it to end
        found, started = joined
        try:
            return found.result(timeout=started + _JOIN_SECONDS - time.monotonic())
        except TimeoutError:
            raise LookupRefused(
                f"{host} did not resolve within {_JOIN_SECONDS:g} seconds"
            ) from None

    def release() -> None:
        with _running_lock:
            if _joinable.get(key, (None, 0.0))[0] is found:
                del _joinable[key]
            if _running[person] > 1:
                _running[person] -= 1
            else:
                del _running[person]
        _lookups.release()

    def lookup() -> None:
        infos: _Infos = []
        error: Exception | None = None
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except Exception as exc:
            error = exc
        finally:
            # Before the answer: its caller may look the same person up again.
            release()
        if error is None:
            found.set_result(infos)
        else:
            found.set_exception(error)

    try:
        threading.Thread(target=lookup, name="host-lookup", daemon=True).start()
    except BaseException:
        release()
        raise
    try:
        return found.result(timeout=_LOOKUP_SECONDS)
    except TimeoutError:
        raise LookupRefused(
            f"{host} did not resolve within {_LOOKUP_SECONDS:g} seconds"
        ) from None
