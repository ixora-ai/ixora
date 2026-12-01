"""Which URLs a toolkit may point at (server-side request forgery guard).

A toolkit makes the API server open HTTP connections to a URL someone typed.
For a toolkit whose owner is not an admin, that URL must be https and every
address its host resolves to must be public: never loopback, private (RFC 1918,
fc00::/7), link-local (169.254/16 with the cloud metadata address, fe80::/10),
CGNAT (100.64/10), unspecified, multicast, or reserved; and the host must not
be one of this stack's own services. An IPv6 address that carries an IPv4
address (IPv4-mapped, IPv4-compatible, NAT64, 6to4, Teredo) is public only when
that IPv4 address is. An admin's toolkit may use any http(s) URL.

The check runs on add, update, test, and again when a run connects. DNS can
still change between the check and the connect (rebinding): see
``docs/toolkits.md``. A host that does not resolve within 3 seconds is
refused, and so is any host while 4 lookups are already running, or while
one for the same person is (:func:`_getaddrinfo`).

A toolkit's and a model provider's URL carry no query string. A model
provider's URL (:mod:`providers.service`) follows the admin rule, but with
``refuse_link_local``: no address its host resolves to may be link-local
(169.254/16, fe80::/10, or an IPv6 address carrying a 169.254/16 one) or AWS's
IPv6 metadata address ``fd00:ec2::254``.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from concurrent.futures import Future
from typing import Any
from urllib.parse import urlsplit

# The loopback name and this stack's compose service names: the repo
# compose.yaml's, then the release deploy/compose.yaml's.
STACK_HOSTS: tuple[str, ...] = (
    "localhost",
    "agentos-db",
    "agentos-api",
    "carbon-ui",
    "opensearch",
    "rag-api",
    "db",
    "api",
    "ui",
)


class UrlRefused(ValueError):
    """The URL is not one this toolkit may connect to (HTTP 400 ``toolkit_url_refused``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _stack_hosts() -> set[str]:
    from config import settings

    return {*STACK_HOSTS, settings.database.host.lower()}


# IPv6 forms that carry an IPv4 address in their last 32 bits. Python's
# ``is_global`` counts NAT64 and IPv4-compatible addresses as global whatever
# they carry, so ``::127.0.0.1`` would pass on its own.
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")
# NAT64 for a local network (RFC 8215): where the IPv4 address sits depends on
# the operator's prefix length, so none of it is public.
_NAT64_LOCAL = ipaddress.IPv6Network("64:ff9b:1::/48")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses a connection to ``ip`` can reach."""
    if ip.sixtofour is not None:
        return [ip.sixtofour]
    if ip.teredo is not None:
        return list(ip.teredo)  # the relay server and the client
    if ip in _NAT64 or ip in _IPV4_COMPATIBLE:
        return [ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)]
    return []


def _global(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return ip.is_global and not ip.is_multicast


_LINK_LOCAL_V4 = ipaddress.IPv4Network("169.254.0.0/16")
_LINK_LOCAL_V6 = ipaddress.IPv6Network("fe80::/10")
_AWS_METADATA_V6 = ipaddress.IPv6Address("fd00:ec2::254")


def _link_local(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv4Address):
        return ip in _LINK_LOCAL_V4
    if ip in _LINK_LOCAL_V6 or ip == _AWS_METADATA_V6:
        return True
    carried = [ip.ipv4_mapped] if ip.ipv4_mapped is not None else _embedded_ipv4(ip)
    return any(v4 in _LINK_LOCAL_V4 for v4 in carried)


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _global(ip.ipv4_mapped)
        if ip in _NAT64_LOCAL:
            return False
        if not all(_global(v4) for v4 in _embedded_ipv4(ip)):
            return False
    return _global(ip)


# Host lookups. The callers run on shared thread pools (sync request handlers,
# asyncio's default executor), and getaddrinfo has no timeout: a host whose
# DNS never answers would hold the caller's thread for as long as the system
# resolver retries. Each lookup therefore runs on a daemon thread of its own,
# which keeps its slot until getaddrinfo returns (it cannot be cancelled), and
# the caller waits at most _LOOKUP_SECONDS. With every slot taken, a check is
# refused at once instead of waiting. The person who chose the URL holds one of
# the slots at most, until the lookup ends, so one person's DNS cannot take the
# others' slots (each person's service accounts count as that person). Checks
# of the same person, host and port that start within _JOIN_SECONDS of a
# lookup share it (runs that connect one person's toolkit at the same moment)
# and wait for it only until it is that old.
_LOOKUP_THREADS = 4
_LOOKUP_SECONDS = 3.0
_LOOKUPS_PER_PERSON = 1
_JOIN_SECONDS = 0.5
_Infos = list[tuple[Any, ...]]
_lookups = threading.BoundedSemaphore(_LOOKUP_THREADS)
_running: dict[str, int] = {}  # lookups running, by person
_joinable: dict[tuple[str, str, int], tuple[Future[_Infos], float]] = {}
_running_lock = threading.Lock()


def _start_counting(key: tuple[str, str, int]) -> Future[_Infos]:
    """Count a new lookup against its person and a slot (``_running_lock`` held),
    or refuse it at once."""
    person, host, _ = key
    if _running.get(person, 0) >= _LOOKUPS_PER_PERSON:
        raise UrlRefused(
            f"{host} was not looked up: another address lookup for the same "
            "person is running; try again"
        )
    if not _lookups.acquire(blocking=False):
        raise UrlRefused(
            f"{host} was not looked up: too many address lookups are running; try again"
        )
    _running[person] = _running.get(person, 0) + 1
    found: Future[_Infos] = Future()
    _joinable[key] = (found, time.monotonic())
    return found


def _getaddrinfo(host: str, port: int, person: str) -> _Infos:
    key = (person, host, port)
    with _running_lock:
        joined = _joinable.get(key)
        if joined is None or time.monotonic() - joined[1] >= _JOIN_SECONDS:
            joined = None
            found = _start_counting(key)
    if joined is not None:  # wait outside the lock: the lookup needs it to end
        found, started = joined
        try:
            return found.result(timeout=started + _JOIN_SECONDS - time.monotonic())
        except TimeoutError:
            raise UrlRefused(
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
        threading.Thread(target=lookup, name="ssrf-lookup", daemon=True).start()
    except BaseException:
        release()
        raise
    try:
        return found.result(timeout=_LOOKUP_SECONDS)
    except TimeoutError:
        raise UrlRefused(
            f"{host} did not resolve within {_LOOKUP_SECONDS:g} seconds"
        ) from None


def _resolve(host: str, port: int, person: str) -> list[tuple[Any, ...]]:
    try:
        infos = _getaddrinfo(host, port, person)
    except (OSError, UnicodeError):
        raise UrlRefused(f"{host} does not resolve") from None
    if not infos:
        raise UrlRefused(f"{host} does not resolve")
    return list(infos)


def check_url(
    url: str,
    *,
    person: str,
    allow_private: bool,
    refuse_link_local: bool = False,
    refuse_query: bool = False,
) -> str:
    """Refuse ``url`` unless a toolkit may connect to it; returns its host.

    ``person`` is who chose the URL (a toolkit's owner, the member who adds
    it, the admin who sets a provider's URL); it bounds that person's lookups.

    Always: http or https, a host, no user info, no fragment. Without
    ``allow_private``: https, not a service of this stack, and every resolved
    address public. With ``refuse_link_local``: the host resolves, and to no
    link-local address. With ``refuse_query``: no query string, where a key
    (``?api_key=``) would be stored and shown in plain text. Raises
    :class:`UrlRefused`.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UrlRefused(f"{url!r} is not a URL") from None
    if parts.scheme not in ("http", "https"):
        raise UrlRefused("the URL scheme must be http or https")
    host = parts.hostname
    if not host:
        raise UrlRefused("the URL has no host")
    if "@" in parts.netloc:
        raise UrlRefused("the URL must not carry a user name or password")
    if parts.fragment:
        raise UrlRefused("the URL must not carry a fragment")
    if refuse_query and "?" in url:
        raise UrlRefused(
            "the URL must not carry a query string: a key goes in a header"
        )
    if refuse_link_local:
        infos = _resolve(host, port or (443 if parts.scheme == "https" else 80), person)
        if any(_link_local(str(info[4][0])) for info in infos):
            raise UrlRefused(f"{host} resolves to a link-local address")
    if allow_private:
        return host
    if parts.scheme != "https":
        raise UrlRefused("https is required")
    if host.rstrip(".") in _stack_hosts():
        raise UrlRefused(f"{host} is a service of this stack")
    infos = _resolve(host, port or 443, person)
    if not all(_public(str(info[4][0])) for info in infos):
        raise UrlRefused(f"{host} resolves to a private address")
    return host
