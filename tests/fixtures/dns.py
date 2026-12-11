"""A resolver that does not answer, for the bounded host lookup
(:mod:`hostlookup`) that the toolkit URL guard and IBM i connections use."""

from __future__ import annotations

import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

import pytest

import hostlookup

T = TypeVar("T")

DEADLINE = 0.2


@contextmanager
def silent_dns(monkeypatch: pytest.MonkeyPatch, *hosts: str) -> Iterator[None]:
    """``hosts`` (every host when none is named) do not resolve until the block
    ends, and a bounded lookup waits :data:`DEADLINE` seconds.

    On exit the lookups fail and their slots are taken back, so a later test
    does not find them busy.
    """
    answer = threading.Event()
    other = socket.getaddrinfo

    def getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> Any:
        if hosts and host not in hosts:
            return other(host, port, *args, **kwargs)
        answer.wait(10)
        raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(hostlookup, "_LOOKUP_SECONDS", DEADLINE)
    try:
        yield
    finally:
        answer.set()
        slots = hostlookup._lookups
        taken = [slots.acquire(timeout=5) for _ in range(hostlookup._LOOKUP_THREADS)]
        for ok in taken:
            if ok:
                slots.release()
        assert all(taken), "a lookup slot was never returned"
        assert not hostlookup._running, "a person's lookup was not counted off"
        assert not hostlookup._joinable, "a finished lookup stayed joinable"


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


# Names a source host may take in tests, and what they resolve to. The stack's
# own services and this container resolve to STACK_ADDRESSES.
SOURCE_DNS: dict[str, list[str]] = {
    "db.example.com": ["203.0.113.10"],
    "tb-demo-pg": ["10.89.30.9"],
    "agentos-db": ["10.89.30.4"],
    "ixora-tb-db": ["10.89.30.4"],
    "api-container": ["10.89.30.5"],
    "localtest.me": ["127.0.0.1"],
    "metadata.example": ["169.254.169.254"],
    "dual.example": ["203.0.113.11", "::ffff:10.89.30.4"],
}
STACK_ADDRESSES = ("10.89.30.4", "10.89.30.5")


def fake_source_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Source host checks (:mod:`sources.service`) resolve through
    :data:`SOURCE_DNS`; any other name does not resolve. The container
    host's gateway is the default route of ``toolkits.ssrf.ROUTE_FILE``,
    which names none until a test writes one."""
    import ipaddress
    from pathlib import Path

    import sources.service as sources_mod
    import toolkits.ssrf as ssrf

    monkeypatch.setattr(ssrf, "ROUTE_FILE", Path("/nonexistent/route"))
    monkeypatch.setattr(
        sources_mod,
        "_gateway_addresses",
        lambda: {a for a in (ssrf.gateway_address(),) if a is not None},
    )

    def addresses(host: str, person: str) -> set[Any]:
        try:
            return {ipaddress.ip_address(host)}
        except ValueError:
            pass
        if host not in SOURCE_DNS:
            raise LookupError(host)
        return {ipaddress.ip_address(a) for a in SOURCE_DNS[host]}

    monkeypatch.setattr(sources_mod, "_addresses", addresses)
    monkeypatch.setattr(
        sources_mod,
        "_stack_addresses",
        lambda: {ipaddress.ip_address(a) for a in STACK_ADDRESSES},
    )
