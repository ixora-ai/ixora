"""Which URLs a toolkit may point at (server-side request forgery guard).

A toolkit makes the API server open HTTP connections to a URL someone typed.
For a toolkit whose owner is not an admin, that URL must be https and every
address its host resolves to must be public: never loopback, private (RFC 1918,
fc00::/7, site-local fec0::/10), link-local (169.254/16 with the cloud
metadata address, fe80::/10), CGNAT (100.64/10), unspecified, multicast, or
reserved; and the host must not be one of this stack's own services or a name
of the container host's gateway (``host.docker.internal``,
``host.containers.internal``, ``gateway.docker.internal``), nor resolve to
the gateway's address (:func:`gateway_address`), which reaches the services
the host publishes, this instance's own among them. An IPv6
address that carries an IPv4 address (IPv4-mapped, IPv4-translated,
IPv4-compatible, NAT64, 6to4, Teredo) is public only when that IPv4 address is. An admin's toolkit may use any http(s) URL.

The check runs on add, update, test, and again when a run connects. A
toolkit held to public addresses then connects only to an address its connect
resolved and checked (``app._pin_toolkit_connect``), so DNS that answers
differently between the check and the connect (rebinding) cannot move it to a
private one. A host that does not resolve within 3 seconds is
refused, and so is any host while 4 lookups are already running, or while
one for the same person is (:mod:`hostlookup`).

A toolkit's and a model provider's URL carry no query string. A model
provider's URL (:mod:`providers.service`) follows the admin rule, but with
``refuse_link_local``: no address its host resolves to may be link-local
(169.254/16, fe80::/10, or an IPv6 address carrying a 169.254/16 one) or AWS's
IPv6 metadata address ``fd00:ec2::254``.
"""

from __future__ import annotations

import ipaddress
import socket
import struct
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import hostlookup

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
# The names Docker and Podman give the container host, whose published ports
# include this instance's own.
GATEWAY_HOSTS: tuple[str, ...] = (
    "host.docker.internal",
    "host.containers.internal",
    "gateway.docker.internal",
)
ROUTE_FILE = Path("/proc/net/route")


class UrlRefused(ValueError):
    """The URL is not one this toolkit may connect to (HTTP 400 ``toolkit_url_refused``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _stack_hosts() -> set[str]:
    from config import settings

    return {*STACK_HOSTS, *GATEWAY_HOSTS, settings.database.host.lower()}


def gateway_address() -> ipaddress.IPv4Address | None:
    """The container's default-route gateway (the container host), read from
    :data:`ROUTE_FILE`; None when the file is absent or names none."""
    try:
        lines = ROUTE_FILE.read_text().splitlines()[1:]
    except OSError:
        return None
    for line in lines:
        fields = line.split()
        # Iface Destination Gateway Flags ...; RTF_GATEWAY is 0x2.
        try:
            if fields[1] == "00000000" and int(fields[3], 16) & 0x2:
                packed = struct.pack("<L", int(fields[2], 16))
                return ipaddress.IPv4Address(socket.inet_ntoa(packed))
        except (IndexError, ValueError, struct.error):
            continue
    return None


# IPv6 forms that carry an IPv4 address in their last 32 bits. Python's
# ``is_global`` counts NAT64 and IPv4-compatible addresses as global whatever
# they carry, so ``::127.0.0.1`` would pass on its own.
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")
_IPV4_COMPATIBLE = ipaddress.IPv6Network("::/96")
# IPv4-translated (RFC 2765, SIIT): Python's ``ipv4_mapped`` does not read it.
_IPV4_TRANSLATED = ipaddress.IPv6Network("::ffff:0:0:0/96")
# NAT64 for a local network (RFC 8215): where the IPv4 address sits depends on
# the operator's prefix length, so none of it is public.
_NAT64_LOCAL = ipaddress.IPv6Network("64:ff9b:1::/48")
# Site-local (RFC 3879 deprecated it; some networks still route it): Python
# counts it as global.
_SITE_LOCAL = ipaddress.IPv6Network("fec0::/10")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """The IPv4 addresses a connection to ``ip`` can reach."""
    if ip.sixtofour is not None:
        return [ip.sixtofour]
    if ip.teredo is not None:
        return list(ip.teredo)  # the relay server and the client
    if ip in _NAT64 or ip in _IPV4_COMPATIBLE or ip in _IPV4_TRANSLATED:
        return [ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)]
    return []


def _carried(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """``ip``, and the IPv4 addresses an IPv6 one carries."""
    if isinstance(ip, ipaddress.IPv4Address):
        return [ip]
    mapped = [ip.ipv4_mapped] if ip.ipv4_mapped is not None else []
    return [ip, *mapped, *_embedded_ipv4(ip)]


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
        if ip in _NAT64_LOCAL or ip in _SITE_LOCAL:
            return False
        if not all(_global(v4) for v4 in _embedded_ipv4(ip)):
            return False
    return _global(ip)


def _resolve(host: str, port: int, person: str) -> list[tuple[Any, ...]]:
    try:
        infos = hostlookup.getaddrinfo(host, port, person)
    except hostlookup.LookupRefused as exc:
        raise UrlRefused(str(exc)) from None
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
    if host.rstrip(".") in GATEWAY_HOSTS:
        raise UrlRefused(f"{host} is the container host's gateway")
    if host.rstrip(".") in _stack_hosts():
        raise UrlRefused(f"{host} is a service of this stack")
    public_addresses(host, port or 443, person)
    return host


def public_addresses(host: str, port: int, person: str) -> list[str]:
    """The addresses ``host`` resolves to, when every one is public; else
    raises :class:`UrlRefused`. A connection held to public addresses dials
    one of these, never the host name, so DNS cannot answer differently
    between the check and the connect (``app._pin_toolkit_connect``)."""
    addresses = [str(info[4][0]) for info in _resolve(host, port, person)]
    if not all(_public(address) for address in addresses):
        raise UrlRefused(f"{host} resolves to a private address")
    gateway = gateway_address()
    if gateway is not None and any(
        gateway in _carried(ipaddress.ip_address(a.split("%", 1)[0])) for a in addresses
    ):
        raise UrlRefused(f"{host} resolves to the container host's gateway")
    return list(dict.fromkeys(addresses))
