"""A resolver that does not answer, for the toolkit URL guard's lookup bound."""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

import pytest

from toolkits import ssrf

T = TypeVar("T")

DEADLINE = 0.2


@contextmanager
def silent_dns(monkeypatch: pytest.MonkeyPatch, *hosts: str) -> Iterator[None]:
    """``hosts`` (every host when none is named) do not resolve until the block
    ends, and the guard waits :data:`DEADLINE` seconds for a lookup.

    On exit the lookups fail and their slots are taken back, so a later test
    does not find them busy.
    """
    answer = threading.Event()
    other = ssrf.socket.getaddrinfo

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if hosts and host not in hosts:
            return other(host, port, *args, **kwargs)
        answer.wait(10)
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(ssrf, "_LOOKUP_SECONDS", DEADLINE, raising=False)
    try:
        yield
    finally:
        answer.set()
        slots = getattr(ssrf, "_lookups", None)
        if slots is not None:
            taken = [slots.acquire(timeout=5) for _ in range(ssrf._LOOKUP_THREADS)]
            for ok in taken:
                if ok:
                    slots.release()
            assert all(taken), "a lookup slot was never returned"
            assert not getattr(ssrf, "_running", {}), (
                "a person's lookup was not counted off"
            )
            assert not getattr(ssrf, "_joinable", {}), (
                "a finished lookup stayed joinable"
            )


def run_within(seconds: float, call: Callable[[], T]) -> T:
    """``call()`` on a thread of its own: its result, or the exception it raised.

    Fails the test when ``call`` still runs after ``seconds``: an unbounded
    lookup would otherwise hang the test.
    """
    outcome: list[tuple[bool, Any]] = []

    def run() -> None:
        try:
            outcome.append((True, call()))
        except BaseException as exc:
            outcome.append((False, exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        pytest.fail(f"still waiting after {seconds:g} s: the lookup holds its thread")
    ok, value = outcome[0]
    if not ok:
        raise value
    return value
