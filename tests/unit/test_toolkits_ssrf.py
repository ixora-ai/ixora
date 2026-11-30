"""The toolkit URL guard: scheme, shape, stack services, and every resolved address.

``getaddrinfo`` is replaced by a table, so no test touches DNS.
"""

from __future__ import annotations

import socket

import pytest

from config import settings
from toolkits import ssrf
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

    monkeypatch.setattr(ssrf.socket, "getaddrinfo", getaddrinfo)
    return table


def test_public_https_url_passes_and_returns_the_host(dns) -> None:
    dns["mcp.acmedev.example.com"] = [_PUBLIC_V4, _PUBLIC_V6]
    assert check_url("https://mcp.acmedev.example.com/mcp", allow_private=False) == (
        "mcp.acmedev.example.com"
    )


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
    ],
)
def test_private_addresses_are_refused(dns, address: str) -> None:
    dns["api.example"] = [address]
    with pytest.raises(UrlRefused, match="api.example resolves to a private address"):
        check_url("https://api.example/mcp", allow_private=False)


@pytest.mark.parametrize(
    "address",
    [
        "::127.0.0.1",  # IPv4-compatible
        "::10.0.0.1",
        "::169.254.169.254",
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
        check_url("https://api.example/mcp", allow_private=False)


@pytest.mark.parametrize("address", ["64:ff9b::808:808", "::808:808"])
def test_ipv6_forms_carrying_a_public_ipv4_address_pass(dns, address: str) -> None:
    dns["api.example"] = [address]
    assert check_url("https://api.example/mcp", allow_private=False) == "api.example"


def test_one_private_address_among_public_ones_is_refused(dns) -> None:
    dns["api.example"] = [_PUBLIC_V4, "10.0.0.5", _PUBLIC_V6]
    with pytest.raises(UrlRefused, match="private address"):
        check_url("https://api.example/mcp", allow_private=False)


def test_ip_literals_are_checked_too(dns) -> None:
    dns["169.254.169.254"] = ["169.254.169.254"]
    with pytest.raises(UrlRefused, match="private address"):
        check_url("https://169.254.169.254/latest", allow_private=False)


def test_unresolvable_host_is_refused(dns) -> None:
    with pytest.raises(UrlRefused, match="nowhere.example does not resolve"):
        check_url("https://nowhere.example/mcp", allow_private=False)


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
        check_url(f"https://{host}:8000/mcp", allow_private=False)


def test_the_configured_database_host_is_a_stack_service(dns, monkeypatch) -> None:
    monkeypatch.setattr(settings.database, "host", "db.acmedev.example.com")
    dns["db.acmedev.example.com"] = [_PUBLIC_V4]
    with pytest.raises(UrlRefused, match="db.acmedev.example.com is a service"):
        check_url("https://db.acmedev.example.com/", allow_private=False)


def test_members_need_https(dns) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    with pytest.raises(UrlRefused, match="https is required"):
        check_url("http://api.example/mcp", allow_private=False)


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
        check_url(url, allow_private=allow_private)


@pytest.mark.parametrize(
    "url", ["https://api.example/mcp?api_key=sk-123", "https://api.example/mcp?"]
)
@pytest.mark.parametrize("allow_private", [False, True])
def test_refuse_query_refuses_any_query_string(
    dns, url: str, allow_private: bool
) -> None:
    dns["api.example"] = [_PUBLIC_V4]
    assert check_url(url, allow_private=allow_private)
    with pytest.raises(UrlRefused, match="query string"):
        check_url(url, allow_private=allow_private, refuse_query=True)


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
    assert check_url(url, allow_private=True)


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
        ("fd00:ec2::254", ["fd00:ec2::254"]),  # AWS's IPv6 metadata address
    ],
)
def test_link_local_addresses_are_refused(dns, host: str, addresses: list[str]) -> None:
    dns[host] = addresses
    netloc = f"[{host}]" if ":" in host else host
    with pytest.raises(UrlRefused, match="resolves to a link-local address"):
        check_url(f"http://{netloc}/v1", allow_private=True, refuse_link_local=True)


def test_a_host_that_does_not_resolve_is_refused_under_the_link_local_rule(
    dns,
) -> None:
    with pytest.raises(UrlRefused, match="does not resolve"):
        check_url(
            "http://unresolvable.internal/v1",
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
        check_url(f"http://{host}:8000/v1", allow_private=True, refuse_link_local=True)
        == host
    )


def test_without_the_flag_link_local_is_the_admin_rule(dns) -> None:
    assert check_url("http://169.254.169.254/v1", allow_private=True)
