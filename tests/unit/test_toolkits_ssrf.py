"""The toolkit URL guard: scheme, shape, stack services, and every resolved address.

``getaddrinfo`` is replaced by a table, so no test touches DNS.
"""

from __future__ import annotations

import socket
import sys
import threading
import time
from typing import Any

import pytest

import hostlookup
from config import settings
from tests.fixtures.dns import DEADLINE, run_within, silent_dns
from toolkits.ssrf import UrlRefused, check_url

_PUBLIC_V4 = "93.184.216.34"
_PUBLIC_V6 = "2606:2800:220:1:248:1893:25c8:1946"


@pytest.fixture
def dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}

    def getaddrinfo(host: str, port: int, *args: object, **kwargs: object) -> list:
        if host not in table:
            raise socket.gaierror(socket.EAI_NONAME, "no such host")
        return [
            (
                socket.AF_INET6 if ":" in a else socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (a, port),
            )
            for a in table[host]
        ]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return table


def test_public_https_url_passes_and_returns_the_host(dns) -> None:
    dns["mcp.acmedev.example.com"] = [_PUBLIC_V4, _PUBLIC_V6]
    assert check_url(
        "https://mcp.acmedev.example.com/mcp", person="alice", allow_private=False
    ) == ("mcp.acmedev.example.com")


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",  # loopback
        "::1",
        "10.1.2.3",  # RFC 1918
        "172.16.0.9",
        "192.168.1.20",
        "169.254.169.254",  # link-local, cloud metadata
        "fe80::1",
        "100.64.0.1",  # CGNAT
        "fc00::1",  # unique local
        "fd12:3456::1",
        "0.0.0.0",  # unspecified
        "::",
        "224.0.0.1",  # multicast
        "ff02::1",
        "240.0.0.1",  # reserved
        "::ffff:10.0.0.1",  # IPv4-mapped private
        "::ffff:127.0.0.1",
        "fec0::1",  # site-local (deprecated, still routed on some networks)
        "feff::1",
    ],
)
def test_private_addresses_are_refused(dns, address: str) -> None:
    dns["api.example"] = [address]
    with pytest.raises(UrlRefused, match="api.example resolves to a private address"):
        check_url("https://api.example/mcp", person="alice", allow_private=False)


@pytest.mark.parametrize(
    "address",
    [
        "::127.0.0.1",  # IPv4-compatible
        "::10.0.0.1",
        "::169.254.169.254",
        "::ffff:0:127.0.0.1",  # IPv4-translated (SIIT)
        "::ffff:0:a00:1",  # IPv4-translated 10.0.0.1
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "64:ff9b:1::808:808",  # local-use NAT64, whatever it carries
        "2002:7f00:1::1",  # 6to4 of 127.0.0.1
        "2002:a00:1::1",  # 6to4 of 10.0.0.1
        "2001:0:4136:e378:8000:63bf:80ff:fffe",  # Teredo, client 127.0.0.1
        "2001:0:a00:1:8000:63bf:f7f7:f7f7",  # Teredo, relay 10.0.0.1
    ],
)
def test_ipv6_forms_carrying_a_private_ipv4_address_are_refused(
    dns, address: str
) -> None:
    dns["api.example"] = [address]
    with pytest.raises(UrlRefused, match="api.example resolves to a private address"):
        check_url("https://api.example/mcp", person="alice", allow_private=False)


@pytest.mark.parametrize(
    "address", ["64:ff9b::808:808", "::808:808", "::ffff:0:808:808"]
)
def test_ipv6_forms_carrying_a_public_ipv4_address_pass(dns, address: str) -> None:
    dns["api.example"] = [address]
    assert (
        check_url("https://api.example/mcp", person="alice", allow_private=False)
        == "api.example"
    )


def test_one_private_address_among_public_ones_is_refused(dns) -> None:
    dns["api.example"] = [_PUBLIC_V4, "10.0.0.5", _PUBLIC_V6]
    with pytest.raises(UrlRefused, match="private address"):
        check_url("https://api.example/mcp", person="alice", allow_private=False)


def test_ip_literals_are_checked_too(dns) -> None:
    dns["169.254.169.254"] = ["169.254.169.254"]
    with pytest.raises(UrlRefused, match="private address"):
        check_url("https://169.254.169.254/latest", person="alice", allow_private=False)


def test_unresolvable_host_is_refused(dns) -> None:
    with pytest.raises(UrlRefused, match="nowhere.example does not resolve"):
        check_url("https://nowhere.example/mcp", person="alice", allow_private=False)


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "agentos-db",
        "agentos-api",
        "carbon-ui",
        "opensearch",
        "rag-api",
        "db",
        "api",
        "ui",
        "AGENTOS-DB",
    ],
)
def test_stack_services_are_refused_before_resolving(dns, host: str) -> None:
    dns[host.lower()] = [_PUBLIC_V4]  # even when they would resolve publicly
    with pytest.raises(UrlRefused, match="is a service of this stack"):
        check_url(f"https://{host}:8000/mcp", person="alice", allow_private=False)


def test_the_configured_database_host_is_a_stack_service(dns, monkeypatch) -> None:
    monkeypatch.setattr(settings.database, "host", "db.acmedev.example.com")
    dns["db.acmedev.example.com"] = [_PUBLIC_V4]
    with pytest.raises(UrlRefused, match="db.acmedev.example.com is a service"):
        check_url(
            "https://db.acmedev.example.com/", person="alice", allow_private=False
        )


def test_members_need_https(dns) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    with pytest.raises(UrlRefused, match="https is required"):
        check_url("http://api.example/mcp", person="alice", allow_private=False)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://api.example/mcp", "scheme must be http or https"),
        ("file:///etc/passwd", "scheme must be http or https"),
        ("https:///mcp", "has no host"),
        ("https://alice:pw@api.example/mcp", "user name or password"),
        ("https://token@api.example/mcp", "user name or password"),
        ("https://api.example/mcp#frag", "fragment"),
        ("https://api.example:99999/mcp", "is not a URL"),
    ],
)
@pytest.mark.parametrize("allow_private", [False, True])
def test_shape_rules_apply_to_everyone(
    dns, url: str, reason: str, allow_private: bool
) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    with pytest.raises(UrlRefused, match=reason):
        check_url(url, person="alice", allow_private=allow_private)


@pytest.mark.parametrize(
    "url", ["https://api.example/mcp?api_key=sk-123", "https://api.example/mcp?"]
)
@pytest.mark.parametrize("allow_private", [False, True])
def test_refuse_query_refuses_any_query_string(
    dns, url: str, allow_private: bool
) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    assert check_url(url, person="alice", allow_private=allow_private)
    with pytest.raises(UrlRefused, match="query string"):
        check_url(url, person="alice", allow_private=allow_private, refuse_query=True)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:9000/mcp",
        "http://10.0.0.5/mcp",
        "https://agentos-api:8000/mcp",
        "http://unresolvable.internal/mcp",
    ],
)
def test_admins_may_use_any_http_url(dns, url: str) -> None:
    assert check_url(url, person="alice", allow_private=True)


# ---------------------------------------------------------------------------
# refuse_link_local (model provider URLs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "addresses"),
    [
        ("169.254.169.254", ["169.254.169.254"]),
        ("metadata.acmedev.example", ["10.0.0.5", "169.254.1.2"]),
        ("fe80::1", ["fe80::1"]),
        ("::ffff:169.254.169.254", ["::ffff:169.254.169.254"]),
        ("64:ff9b::a9fe:a9fe", ["64:ff9b::a9fe:a9fe"]),  # NAT64 of 169.254.169.254
        ("::ffff:0:a9fe:a9fe", ["::ffff:0:a9fe:a9fe"]),  # IPv4-translated
        ("fd00:ec2::254", ["fd00:ec2::254"]),  # AWS's IPv6 metadata address
    ],
)
def test_link_local_addresses_are_refused(dns, host: str, addresses: list[str]) -> None:
    dns[host] = addresses
    netloc = f"[{host}]" if ":" in host else host
    with pytest.raises(UrlRefused, match="resolves to a link-local address"):
        check_url(
            f"http://{netloc}/v1",
            person="alice",
            allow_private=True,
            refuse_link_local=True,
        )


def test_a_host_that_does_not_resolve_is_refused_under_the_link_local_rule(
    dns,
) -> None:
    with pytest.raises(UrlRefused, match="does not resolve"):
        check_url(
            "http://unresolvable.internal/v1",
            person="alice",
            allow_private=True,
            refuse_link_local=True,
        )


@pytest.mark.parametrize(
    ("host", "address"),
    [("10.0.0.5", "10.0.0.5"), ("127.0.0.1", "127.0.0.1"), ("localhost", "::1")],
)
def test_loopback_and_private_addresses_stay_allowed(
    dns, host: str, address: str
) -> None:
    dns[host] = [address]
    assert (
        check_url(
            f"http://{host}:8000/v1",
            person="alice",
            allow_private=True,
            refuse_link_local=True,
        )
        == host
    )


def test_without_the_flag_link_local_is_the_admin_rule(dns) -> None:
    assert check_url("http://169.254.169.254/v1", person="alice", allow_private=True)


# --------------------------------------------------------------------------
# lookups: off the shared thread pools, with a deadline
# --------------------------------------------------------------------------


class _Clock:
    """hostlookup's clock: it moves only when a test moves it, so a lookup's
    age does not depend on how fast the runner is. Waits still take real time."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now


def _stopped_clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(hostlookup, "time", clock)
    return clock


def _watch_young(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[Any], threading.Semaphore]:
    """What each call of ``hostlookup._young`` returns: the person's running
    lookup that a caller waits for, or None. The semaphore is released each
    time a caller is given one to wait for."""
    returned: list[Any] = []
    offers = threading.Semaphore(0)
    young = hostlookup._young

    def watched(person: str, arrived: float) -> Any:
        running = young(person, arrived)
        returned.append(running)
        if running is not None:
            offers.release()
        return running

    monkeypatch.setattr(hostlookup, "_young", watched)
    return returned, offers


def test_a_host_that_does_not_resolve_in_time_is_refused_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A member's DNS that never answers must not hold the caller's thread,
    # which belongs to a pool every request shares.
    with silent_dns(monkeypatch):
        with pytest.raises(UrlRefused) as refused:
            run_within(
                2,
                lambda: check_url(
                    "https://slow.attacker.example/mcp",
                    person="alice",
                    allow_private=False,
                ),
            )

    assert str(refused.value) == (
        f"slow.attacker.example did not resolve within {DEADLINE:g} seconds"
    )


def test_with_every_lookup_thread_busy_a_check_is_refused_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with silent_dns(monkeypatch):
        # Four people: each caller leaves at the deadline, and its lookup
        # keeps its thread.
        for n in range(hostlookup._LOOKUP_THREADS):
            with pytest.raises(UrlRefused, match="did not resolve within"):
                run_within(
                    2,
                    lambda n=n: check_url(
                        f"https://slow{n}.attacker.example/mcp",
                        person=f"member{n}",
                        allow_private=False,
                    ),
                )
        slots = hostlookup._lookups
        asked: list[tuple[bool, float | None]] = []

        class Watched:
            def acquire(
                self, blocking: bool = True, timeout: float | None = None
            ) -> bool:
                asked.append((blocking, timeout))
                return slots.acquire(blocking, timeout)

            def release(self) -> None:
                slots.release()

        monkeypatch.setattr(hostlookup, "_lookups", Watched())
        with pytest.raises(UrlRefused) as refused:
            run_within(
                2,
                lambda: check_url(
                    "https://mcp.acmedev.example.com/mcp",
                    person="alice",
                    allow_private=False,
                ),
            )
        # No wait for a thread: one would last until the DNS answers.
        assert asked and all(not wait or timeout == 0 for wait, timeout in asked)

    assert str(refused.value) == (
        "mcp.acmedev.example.com was not looked up: too many address lookups "
        "are running; try again"
    )


def test_one_person_holds_one_lookup_slot(monkeypatch: pytest.MonkeyPatch, dns) -> None:
    dns["mcp.acmedev.example.com"] = [_PUBLIC_V4]
    with silent_dns(monkeypatch, "slow.attacker.example", "slow2.attacker.example"):
        with pytest.raises(UrlRefused, match="did not resolve within"):
            run_within(
                2,
                lambda: check_url(
                    "https://slow.attacker.example/mcp",
                    person="mallory",
                    allow_private=False,
                ),
            )
        # Her lookup still runs: her next check waits for it while it is
        # young (at most half a second), not for its DNS, then is refused ...
        with pytest.raises(UrlRefused) as refused:
            run_within(
                2,
                lambda: check_url(
                    "https://slow2.attacker.example/mcp",
                    person="mallory",
                    allow_private=False,
                ),
            )
        # ... and another person's goes on.
        assert (
            check_url(
                "https://mcp.acmedev.example.com/mcp", person="bob", allow_private=False
            )
            == "mcp.acmedev.example.com"
        )

    assert str(refused.value) == (
        "slow2.attacker.example was not looked up: another address lookup for the "
        "same person is running; try again"
    )


def test_checks_of_one_silent_host_share_its_lookup_only_briefly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A window far longer than the test: a check that waited for the shared
    # lookup from its own arrival, not from the lookup's start, would still
    # be waiting when run_within gives up.
    monkeypatch.setattr(hostlookup, "_JOIN_SECONDS", 60)
    clock = _stopped_clock(monkeypatch)
    returned, _ = _watch_young(monkeypatch)

    def check() -> str:
        return check_url(
            "https://slow.attacker.example/mcp", person="mallory", allow_private=False
        )

    with silent_dns(monkeypatch, "slow.attacker.example"):
        with pytest.raises(UrlRefused, match=f"within {DEADLINE:g} seconds"):
            run_within(5, check)
        # Within the window it shares the lookup, until the lookup is 60 s old.
        clock.now = 59.9
        with pytest.raises(UrlRefused, match="did not resolve within 60 seconds"):
            run_within(5, check)
        # After it, the same person's lookup is still running: refused at once,
        # without waiting for any lookup.
        clock.now = 60.0
        returned.clear()
        with pytest.raises(UrlRefused, match="same person is running"):
            run_within(5, check)
        assert returned == [None]


def test_a_persons_other_host_waits_briefly_for_their_young_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One person's lookups of two hosts at once (two of their connections, or
    a toolkit while a job opens on their connection) do not refuse each
    other: the second waits for the first while it is under half a second
    old. Behind a lookup that never answers, it waits at most that long from
    when it arrived and is then refused; a fresh host after that is refused
    at once."""
    hosts = [f"s{n}.attacker.example" for n in range(3)]
    clock = _stopped_clock(monkeypatch)
    returned, offers = _watch_young(monkeypatch)

    def check(host: str) -> str:
        return check_url(f"https://{host}/mcp", person="mallory", allow_private=False)

    with silent_dns(monkeypatch, *hosts):
        # Her caller leaves at the deadline; her lookup keeps running, and on
        # the stopped clock it stays young.
        with pytest.raises(UrlRefused, match=f"within {DEADLINE:g} seconds"):
            run_within(5, lambda: check(hosts[0]))
        outcome: list[BaseException] = []

        def second() -> None:
            try:
                check(hosts[1])
            except BaseException as exc:
                outcome.append(exc)

        waiting = threading.Thread(target=second, daemon=True)
        waiting.start()
        # It waits for her young lookup, and after that wait, on the stopped
        # clock, is offered it again ...
        assert offers.acquire(timeout=5)
        assert offers.acquire(timeout=5)
        # ... until half a second after it arrived.
        clock.now += hostlookup._JOIN_SECONDS
        waiting.join(5)
        assert not waiting.is_alive()
        assert len(outcome) == 1 and isinstance(outcome[0], UrlRefused)
        assert "same person is running" in str(outcome[0])
        returned.clear()
        with pytest.raises(UrlRefused, match="same person is running"):
            run_within(5, lambda: check(hosts[2]))
        assert returned == [None]  # at once: it waited for no lookup


def test_an_answered_lookup_is_never_waited_for(
    dns, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lookup that has answered while its entry is still listed is not a
    running one: the person's next host starts its own lookup at once
    instead of looping on it."""
    from concurrent.futures import Future

    dns["api.example"] = [_PUBLIC_V4]
    answered: Future[list[Any]] = Future()
    answered.set_result([])
    monkeypatch.setitem(
        hostlookup._joinable,
        ("alice", "old.example", 443),
        (answered, time.monotonic()),
    )
    returned, _ = _watch_young(monkeypatch)
    assert hostlookup.getaddrinfo("api.example", 443, "alice")
    assert returned == [None]


def test_finished_lookups_give_their_thread_back(dns) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    for _ in range(3 * hostlookup._LOOKUP_THREADS):
        assert check_url("https://api.example/mcp", person="alice", allow_private=False)
        with pytest.raises(UrlRefused, match="does not resolve"):
            check_url(
                "https://nowhere.example/mcp", person="alice", allow_private=False
            )


def test_a_finished_lookup_frees_its_person_before_answering(dns) -> None:
    # The count is released before the answer, so the same person's next
    # check (a knowledge URL list, a toolkit test then its connect) never finds
    # its own finished lookup still counted. Frequent thread switches make the
    # old order show.
    dns["api.example"] = [_PUBLIC_V4]
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        for _ in range(6000):
            check_url("https://api.example/mcp", person="alice", allow_private=False)
    finally:
        sys.setswitchinterval(interval)


def _route_file(tmp_path: Any, gateway_hex: str) -> Any:
    """A /proc/net/route with a default route through ``gateway_hex``."""
    path = tmp_path / "route"
    path.write_text(
        "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
        f"eth0\t00000000\t{gateway_hex}\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
        "eth0\t001E590A\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n"
    )
    return path


@pytest.mark.parametrize(
    "host",
    ["host.docker.internal", "host.containers.internal", "gateway.docker.internal"],
)
def test_the_container_hosts_names_are_refused(dns, host: str) -> None:
    """Refused by name, before any lookup; an admin's toolkit still may."""
    with pytest.raises(UrlRefused, match="is the container host's gateway"):
        check_url(f"https://{host}/mcp", person="alice", allow_private=False)
    assert check_url(f"http://{host}/mcp", person="root", allow_private=True) == host


def test_an_address_of_the_container_hosts_gateway_is_refused(
    dns, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """Podman's host network can make the gateway a public address: a name
    resolving to it is still refused."""
    import toolkits.ssrf as ssrf

    monkeypatch.setattr(ssrf, "ROUTE_FILE", _route_file(tmp_path, "22D8B85D"))
    assert str(ssrf.gateway_address()) == _PUBLIC_V4
    for address in (_PUBLIC_V4, f"::ffff:{_PUBLIC_V4}"):
        dns["mcp.example.com"] = [address]
        with pytest.raises(
            UrlRefused, match="resolves to the container host's gateway"
        ):
            check_url(
                "https://mcp.example.com/mcp", person="alice", allow_private=False
            )


@pytest.mark.parametrize(
    ("text", "gateway"),
    [
        (None, None),  # no file (not Linux, or no /proc)
        ("garbled\n\x00\x01", None),
        ("Iface\tDestination\tGateway\tFlags\neth0\t001E590A\t00000000\t0001\n", None),
        (
            "Iface\tDestination\tGateway\tFlags\neth0\t00000000\tZZZZ\t0003\n"
            "eth1\t00000000\t011E590A\t0003\n",
            "10.89.30.1",
        ),
    ],
)
def test_the_gateway_is_the_default_route_of_the_route_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    text: str | None,
    gateway: str | None,
) -> None:
    import toolkits.ssrf as ssrf

    path = tmp_path / "route"
    if text is not None:
        path.write_text(text)
    monkeypatch.setattr(ssrf, "ROUTE_FILE", path)
    found = ssrf.gateway_address()
    assert (None if found is None else str(found)) == gateway
