"""Input rules and certificate reading for stored connections (no database)."""

from __future__ import annotations

import datetime as dt
from uuid import uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from connections.service import (
    InvalidConnection,
    SignOnFailed,
    certificate_info,
    merged_options,
    normalize_fingerprint,
    normalize_host,
    normalize_port,
    normalize_user,
    validate_name,
)
from mapepire import certificate_fingerprint

HEX = "ab" * 32


@pytest.mark.parametrize(
    "value",
    [f"sha256:{HEX}", HEX.upper(), ":".join(HEX[i : i + 2] for i in range(0, 64, 2))],
)
def test_fingerprint_forms_normalize_to_one(value: str) -> None:
    assert normalize_fingerprint(f"  {value} ") == f"sha256:{HEX}"


@pytest.mark.parametrize(
    "value", ["", "sha256:", "sha256:abc", "md5:" + HEX, HEX + "0"]
)
def test_malformed_fingerprints_are_refused(value: str) -> None:
    with pytest.raises(InvalidConnection):
        normalize_fingerprint(value)


def test_user_profile_is_upper_cased_and_checked() -> None:
    assert normalize_user(" ohinspect ") == "OHINSPECT"
    assert normalize_user("$sys_1") == "$SYS_1"
    for bad in ("", "1ADAM", "TOOLONGNAME1", "AD AM", "ADAM!"):
        with pytest.raises(InvalidConnection):
            normalize_user(bad)


def test_names_exclude_the_owner_separator_and_ids() -> None:
    assert validate_name("ohinspect@acmeprod") == "ohinspect@acmeprod"
    assert validate_name("$sys_1@ihost.dev") == "$sys_1@ihost.dev"
    for bad in ("", "adam/acme", "has space", "-flag", "x" * 65, str(uuid4())):
        with pytest.raises(InvalidConnection):
            validate_name(bad)


def test_host_and_port() -> None:
    assert normalize_host(" acmedev.example.com ") == "acmedev.example.com"
    for bad in ("", "  ", "a b", "user@host", "https://host", "host/db"):
        with pytest.raises(InvalidConnection):
            normalize_host(bad)
    assert normalize_port(8076) == 8076
    for bad in (0, 65536, -1):
        with pytest.raises(InvalidConnection):
            normalize_port(bad)


def test_options_always_carry_access() -> None:
    assert merged_options({}) == {"access": "read call"}
    assert merged_options({}, {"naming": "system"}) == {
        "naming": "system",
        "access": "read call",
    }


def test_options_merge_unset_and_reset_access() -> None:
    current = {"access": "all", "naming": "system", "libraries": "ORDLIB"}

    merged = merged_options(current, {"libraries": "ORDLIB,QGPL"}, ["naming", "access"])

    assert merged == {"libraries": "ORDLIB,QGPL", "access": "read call"}
    assert current["access"] == "all"  # the input is not mutated


@pytest.mark.parametrize(
    "changes",
    [
        {"access": "write"},
        {"": "x"},
        {" ": "x"},
        {"libraries": "A;B"},
        {"a=b": "c"},
        {"naming": "sql=1"},
    ],
)
def test_bad_options_are_refused(changes: dict[str, str]) -> None:
    with pytest.raises(InvalidConnection):
        merged_options({}, changes)


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "PASSWORD",
        "user",
        "key ring password",
        "keyRingPassword",
        "key_ring_password",
        "additional authentication factor",
    ],
)
def test_credential_options_are_refused(key: str) -> None:
    with pytest.raises(InvalidConnection, match="carries a credential"):
        merged_options({}, {key: "s3cret"})


def test_a_stored_credential_option_can_be_unset() -> None:
    assert merged_options(
        {"password": "x", "naming": "system"}, unset=["password"]
    ) == {
        "naming": "system",
        "access": "read call",
    }


def _certificate(*, self_signed: bool) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "acmedev")])
    issuer_key = key if self_signed else ec.generate_private_key(ec.SECP256R1())
    issuer = (
        subject
        if self_signed
        else x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ACME CA")])
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(dt.datetime(2026, 1, 1, tzinfo=dt.UTC))
        .not_valid_after(dt.datetime(2027, 1, 1, tzinfo=dt.UTC))
        .sign(issuer_key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.DER)


def test_certificate_info_of_a_self_signed_certificate() -> None:
    der = _certificate(self_signed=True)

    info = certificate_info(der)

    assert info.fingerprint == certificate_fingerprint(der)
    assert info.subject == info.issuer == "CN=acmedev"
    assert info.not_after == dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
    assert info.self_signed


def test_certificate_info_of_a_ca_issued_certificate() -> None:
    info = certificate_info(_certificate(self_signed=False))

    assert info.issuer == "CN=ACME CA"
    assert not info.self_signed


def test_unreadable_certificate_is_a_sign_on_failure() -> None:
    with pytest.raises(SignOnFailed):
        certificate_info(b"not a certificate")


async def test_a_failed_probe_says_nothing_about_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refused, timed out, and not-TLS read the same: the probe is not a
    scanner for the network the API sits in."""
    import connections.service as service_mod
    from connections.service import ConnectionsService
    from mapepire import MapepireConnectionError

    async def resolve(host: str, port: int, person: str) -> list[str]:
        return ["172.18.0.2"]

    async def refused(host: str, port: int, *, addresses: list[str]) -> bytes:
        raise MapepireConnectionError(
            f"TLS connect to {host}:{port} failed: [Errno 61]"
        )

    monkeypatch.setattr(service_mod, "resolve", resolve)
    monkeypatch.setattr(service_mod, "fetch_certificate", refused)
    with pytest.raises(SignOnFailed) as info:
        await ConnectionsService().probe_certificate("agentos-db", 5432, person="adam")
    assert str(info.value) == (
        "Could not read a TLS certificate from agentos-db:5432: the host is "
        "unreachable or does not speak TLS on that port"
    )


def test_a_target_cannot_be_built_without_its_owner() -> None:
    """Its pool looks the host up as the owner (F22): a target without one
    would share one lookup key with every other such target."""
    from uuid import uuid4

    from connections.service import ConnectionTarget
    from mapepire import DaemonServer

    with pytest.raises(TypeError, match="owner"):
        ConnectionTarget(  # type: ignore[call-arg]
            connection_id=uuid4(),
            name="adam@acmedev",
            user="ADAM",
            system_name="ACMEDEV",
            server=DaemonServer(host="ibmi.example", user="ADAM", password="pw"),
            jdbc_options={"access": "read call"},
            access="read call",
            pool_key="conn:x:v1",
        )


async def test_a_busy_lookup_says_try_again_for_the_probe_and_the_sign_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """F22: too many host lookups at once says nothing about the host, so the
    probe and add, check and update say to try again in a moment, not that
    the host is unreachable."""
    import asyncio
    from uuid import uuid4

    import connections.service as service_mod
    from auth.principals import Principal
    from connections.service import ConnectionsService
    from mapepire import DaemonServer, MapepireLookupBusy

    async def busy(host: str, port: int, person: str) -> list[str]:
        raise MapepireLookupBusy(f"{host} was not looked up: ... try again")

    monkeypatch.setattr(service_mod, "resolve", busy)
    service = ConnectionsService(vault=object())  # type: ignore[arg-type]
    with pytest.raises(SignOnFailed) as probe:
        await service.probe_certificate("ibmi.example", 8076, person="adam")
    server = DaemonServer(
        host="ibmi.example",
        user="OHINSPECT",
        password="pw",
        fingerprint="sha256:" + "a" * 64,
    )
    adam = Principal(uuid4(), "adam", "member", False)
    with pytest.raises(SignOnFailed) as sign_on:
        await asyncio.to_thread(service._sign_on, adam, server, {})

    busy_text = "the server is busy looking up other addresses; try again in a moment"
    assert str(probe.value) == (
        f"Could not read a TLS certificate from ibmi.example:8076: {busy_text}"
    )
    assert str(sign_on.value) == f"Could not sign on at ibmi.example:8076: {busy_text}"
