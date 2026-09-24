"""Which URLs a toolkit may point at (server-side request forgery guard).

A toolkit makes the API server open HTTP connections to a URL someone typed.
For a toolkit whose owner is not an admin, that URL must be https and every
address its host resolves to must be public: never loopback, private (RFC 1918,
fc00::/7), link-local (169.254/16 with the cloud metadata address, fe80::/10),
CGNAT (100.64/10), unspecified, multicast, reserved, or an IPv4-mapped form of
these; and the host must not be one of this stack's own services. An admin's
toolkit may use any http(s) URL.

The check runs on add, update, test, and again when a run connects. DNS can
still change between the check and the connect (rebinding): see
``docs/toolkits.md``.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

# The compose service names of this stack, and the loopback name.
STACK_HOSTS: tuple[str, ...] = (
    "localhost",
    "agentos-db",
    "agentos-api",
    "agentos-api-multi",
    "carbon-ui",
    "opensearch",
    "rag-api",
)


class UrlRefused(ValueError):
    """The URL is not one this toolkit may connect to (HTTP 400 ``toolkit_url_refused``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _stack_hosts() -> set[str]:
    from config import settings

    return {*STACK_HOSTS, settings.database.host.lower()}


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url(url: str, *, allow_private: bool) -> str:
    """Refuse ``url`` unless a toolkit may connect to it; returns its host.

    Always: http or https, a host, no user info, no fragment. Without
    ``allow_private``: https, not a service of this stack, and every resolved
    address public. Raises :class:`UrlRefused`.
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
    if allow_private:
        return host
    if parts.scheme != "https":
        raise UrlRefused("https is required")
    if host.rstrip(".") in _stack_hosts():
        raise UrlRefused(f"{host} is a service of this stack")
    try:
        infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise UrlRefused(f"{host} does not resolve") from None
    if not infos:
        raise UrlRefused(f"{host} does not resolve")
    if not all(_public(str(info[4][0])) for info in infos):
        raise UrlRefused(f"{host} resolves to a private address")
    return host
