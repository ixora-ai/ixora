"""The connections service against real Postgres and a real vault.

The IBM i side is a fake ``sign_on`` (the live tier covers the real one); pool
closes are recorded fakes, and an agent uses a connection through a real
``agent_sources`` row. What is pinned here: the password is
sealed in the vault bound to the connection's host, port, user, and pinned
certificate and never stored in the clear; references resolve per owner; changes sign on before they
are stored, bump the credential version, and close the old pool; ``target`` is
cached per version and audited on every reveal; a connection an agent's
source holds is not removed.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

import connections.router as router_mod
import connections.service as service_mod
from auth.context import current_principal
from auth.principals import Principal
from connections.service import (
    CertificateMismatch,
    ConnectionInUse,
    ConnectionNameTaken,
    ConnectionNotFound,
    ConnectionNotOwned,
    ConnectionsService,
    OwnerDisabled,
    SignOnFailed,
    SignOnThrottled,
)
from connections.signon import SignOn
from db.tables import (
    agent_sources,
    connections,
    principals,
    vault_audit,
    vault_secrets,
)
from mapepire import (
    DaemonServer,
    MapepireAuthError,
    MapepireCertificateError,
)
from vault.errors import VaultError
from vault.keyring import KEY_BYTES, Keyring
from vault.service import Vault
from tests.integration.conftest import add_principal

PIN = "sha256:" + "ab" * 32
NEW_PIN = "sha256:" + "cd" * 32
PASSWORD = f"canary-{uuid4().hex}"


def ibmi_document(
    host: str = "acmedev.example.com",
    user: str = "ohinspect",
    fingerprint: str = PIN,
    port: int = 8076,
    options: dict[str, str] | None = None,
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "type": "ibmi",
        "host": host,
        "port": port,
        "user": user,
        "password": "${PASSWORD}",
        "fingerprint": fingerprint,
    }
    if options is not None:
        document["options"] = options
    return document


def add_ibmi(
    service: ConnectionsService,
    owner: Principal,
    *,
    name: str | None = None,
    password: SecretStr = SecretStr(PASSWORD),
    scope: str = "personal",
    **document: Any,
) -> service_mod.Connection:
    """Add an IBM i connection; named ``<user>@acmedev`` by default."""
    user = str(document.get("user", "ohinspect"))
    return service.add(
        owner,
        name=name or f"{user.strip().lower()}@acmedev",
        scope=scope,
        document=ibmi_document(**document),
        secrets={"PASSWORD": password},
    )


def update_ibmi(
    service: ConnectionsService,
    principal: Principal,
    ref: str,
    *,
    password: SecretStr | None = None,
    options: dict[str, str] | None = None,
    unset_options: tuple[str, ...] | list[str] = (),
    fingerprint: str | None = None,
) -> service_mod.Connection:
    """An IBM i connection's document with these changes: the whole document
    goes, and a changed one carries its password (the one given, else the
    one it was added with)."""
    current = service.get(principal, ref)
    document = current.document()
    document["options"] = {
        k: v for k, v in document["options"].items() if k not in unset_options
    } | (options or {})
    if fingerprint is not None:
        document["fingerprint"] = fingerprint
    secrets: dict[str, SecretStr] = {}
    if password is not None:
        secrets["PASSWORD"] = password
    elif document != current.document():
        secrets["PASSWORD"] = SecretStr(PASSWORD)
    if document == current.document():
        return service.update(principal, ref, secrets=secrets).connection
    return service.update(principal, ref, document=document, secrets=secrets).connection


@dataclass
class FakeIBMi:
    """Stands in for :func:`connections.signon.sign_on`."""

    calls: list[tuple[DaemonServer, dict[str, str]]] = field(default_factory=list)
    special: list[str] = field(default_factory=lambda: ["*JOBCTL"])
    error: Exception | None = None
    # The fingerprint the daemon presents; None: the one pinned.
    certificate: str | None = None

    async def presented(self, server: DaemonServer, person: str) -> tuple[str, str]:
        return self.certificate or server.fingerprint or "", "192.0.2.10"

    async def sign_on(
        self, server: DaemonServer, options: dict[str, str], address: str | None
    ) -> SignOn:
        assert address == "192.0.2.10"  # where the certificate was read
        self.calls.append((server, dict(options)))
        if self.error is not None:
            raise self.error
        return SignOn(
            system_name="ACMEDEV",
            user=server.user,
            release="7.5",
            special_authorities=list(self.special),
            group_profile=None,
        )


@pytest.fixture
def ibmi(monkeypatch: pytest.MonkeyPatch) -> FakeIBMi:
    fake = FakeIBMi()
    monkeypatch.setattr(service_mod, "sign_on", fake.sign_on)
    monkeypatch.setattr(service_mod, "_presented", fake.presented)
    return fake


@pytest.fixture
def closed_pools(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    closed: list[str] = []

    async def close_pool(key: str) -> bool:
        closed.append(key)
        return True

    monkeypatch.setattr(service_mod, "close_pool", close_pool)
    return closed


@pytest.fixture
def people(bound_engine: Engine) -> dict[str, Principal]:
    people = {
        "adam": Principal(id=uuid4(), name="adam", role="member", is_admin=False),
        "bob": Principal(id=uuid4(), name="bob", role="member", is_admin=False),
        "root": Principal(id=uuid4(), name="root", role="admin", is_admin=True),
    }
    with bound_engine.begin() as conn:
        for p in people.values():
            add_principal(conn, p.id, p.name, p.role)
    return people


@pytest.fixture
def service(
    bound_engine: Engine, ibmi: FakeIBMi, closed_pools: list[str]
) -> ConnectionsService:
    vault = Vault(Keyring((os.urandom(KEY_BYTES),)), bound_engine)
    return ConnectionsService(engine=bound_engine, vault=vault)


@pytest.fixture
def add(
    service: ConnectionsService, people: dict[str, Principal]
) -> Callable[..., service_mod.Connection]:
    def _add(owner: str = "adam", **kwargs: Any) -> service_mod.Connection:
        return add_ibmi(service, people[owner], **kwargs)

    return _add


def _reveals(engine: Engine) -> list[tuple[str | None, str | None, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(vault_audit.c.purpose, vault_audit.c.principal, vault_audit.c.run_id)
            .where(vault_audit.c.action == "reveal")
            .order_by(vault_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


def _stored_anywhere(engine: Engine, needle: str) -> list[str]:
    """Every ``ixora`` column whose value contains ``needle``."""
    hits: list[str] = []
    with engine.connect() as conn:
        columns = conn.execute(
            text(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns WHERE table_schema = 'ixora'"
            )
        ).all()
        for table, column, data_type in columns:
            cast = "" if data_type == "bytea" else "::text"
            value = needle.encode() if data_type == "bytea" else needle
            found = conn.execute(
                text(
                    f'SELECT count(*) FROM ixora."{table}" '
                    f'WHERE position(:needle IN "{column}"{cast}) > 0'
                ),
                {"needle": value},
            ).scalar_one()
            if found:
                hits.append(f"{table}.{column}")
    return hits


# ---------------------------------------------------------------------------
# add
# ---------------------------------------------------------------------------


def test_add_signs_on_through_the_pin_and_seals_the_password(
    add: Callable[..., service_mod.Connection],
    ibmi: FakeIBMi,
    bound_engine: Engine,
    people: dict[str, Principal],
) -> None:
    conn = add()

    assert (conn.name, conn.owner, conn.user) == (
        "ohinspect@acmedev",
        "adam",
        "OHINSPECT",
    )
    assert (conn.host, conn.port) == ("acmedev.example.com", 8076)
    assert (conn.system_name, conn.release, conn.group_profile) == (
        "ACMEDEV",
        "7.5",
        None,
    )
    assert conn.special_authorities == ["*JOBCTL"]
    assert conn.options == {"access": "read call"}
    assert (conn.jdbc_access, conn.access) == ("read call", "read_only")
    assert (conn.tls_fingerprint, conn.credential_version) == (PIN, 1)
    assert conn.last_checked_at is not None

    [(server, options)] = ibmi.calls
    assert server.fingerprint == PIN
    assert (server.user, server.password.get_secret_value()) == ("OHINSPECT", PASSWORD)
    assert options == {"access": "read call"}

    assert _stored_anywhere(bound_engine, PASSWORD) == []
    with bound_engine.connect() as db:
        secret = db.execute(select(vault_secrets)).one()
        row = db.execute(select(connections)).one()
    assert row.password_secret_id == secret.id
    assert (secret.owner_id, secret.kind, secret.name) == (
        people["adam"].id,
        "connection.password",
        str(conn.id),
    )
    assert secret.bound == {
        "host": "acmedev.example.com",
        "port": 8076,
        "user": "OHINSPECT",
        "tls_fingerprint": PIN,
    }


def test_add_takes_a_name_and_options(
    add: Callable[..., service_mod.Connection],
) -> None:
    conn = add(name="inspect", options={"access": "read only", "naming": "system"})

    assert conn.name == "inspect"
    assert conn.options == {"access": "read only", "naming": "system"}


def test_a_taken_name_leaves_no_secret_behind(
    add: Callable[..., service_mod.Connection], bound_engine: Engine
) -> None:
    add()
    with pytest.raises(ConnectionNameTaken):
        add()
    add(owner="bob")  # names are unique per owner only

    with bound_engine.connect() as db:
        assert db.execute(select(func.count()).select_from(vault_secrets)).scalar() == 2


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (MapepireAuthError("rejected the credentials for OHINSPECT"), SignOnFailed),
        (MapepireCertificateError("h", 8076, PIN, NEW_PIN), CertificateMismatch),
    ],
)
def test_a_failed_sign_on_stores_nothing(
    add: Callable[..., service_mod.Connection],
    ibmi: FakeIBMi,
    bound_engine: Engine,
    error: Exception,
    raised: type[Exception],
) -> None:
    ibmi.error = error

    with pytest.raises(raised) as info:
        add()

    assert PASSWORD not in str(info.value)
    if isinstance(info.value, CertificateMismatch):
        assert (info.value.expected, info.value.actual) == (PIN, NEW_PIN)
    with bound_engine.connect() as db:
        assert db.execute(select(func.count()).select_from(connections)).scalar() == 0
        assert db.execute(select(func.count()).select_from(vault_secrets)).scalar() == 0


# ---------------------------------------------------------------------------
# references and listing
# ---------------------------------------------------------------------------


def test_references_resolve_within_the_owner_unless_admin(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
) -> None:
    mine = add()
    adam, bob, root = people["adam"], people["bob"], people["root"]

    for ref in (mine.name, str(mine.id), f"adam/{mine.name}"):
        assert service.get(adam, ref).id == mine.id
    for ref in (mine.name, str(mine.id), f"adam/{mine.name}"):
        with pytest.raises(ConnectionNotFound):
            service.get(bob, ref)
    for ref in (str(mine.id), f"adam/{mine.name}"):
        assert service.get(root, ref).id == mine.id
    with pytest.raises(ConnectionNotFound):
        service.get(root, mine.name)  # a bare name is the caller's own


def test_list_is_per_owner_or_everyone(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
) -> None:
    add(name="b")
    add(name="a")
    add(owner="bob", name="c")

    assert [c.name for c in service.list(people["adam"])] == ["a", "b"]
    assert [
        (c.owner, c.name) for c in service.list(people["root"], all_owners=True)
    ] == [
        ("adam", "a"),
        ("adam", "b"),
        ("bob", "c"),
    ]


# ---------------------------------------------------------------------------
# check and update
# ---------------------------------------------------------------------------


def test_check_signs_on_again_and_refreshes_the_profile(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    before = add()
    ibmi.special = ["*ALLOBJ", "*JOBCTL"]

    after = service.check(people["adam"], before.name)

    assert after.special_authorities == ["*ALLOBJ", "*JOBCTL"]
    assert after.last_checked_at and before.last_checked_at
    assert after.last_checked_at > before.last_checked_at
    assert after.updated_at == before.updated_at
    assert after.credential_version == 1
    server, _ = ibmi.calls[-1]
    assert (server.password.get_secret_value(), server.fingerprint) == (PASSWORD, PIN)
    assert _reveals(bound_engine) == [("connection.check", "adam", None)]


def test_a_new_password_signs_on_bumps_the_version_and_closes_the_old_pool(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    closed_pools: list[str],
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add()

    updated = update_ibmi(service, people["adam"], conn.name, password=SecretStr("n3w"))

    assert updated.credential_version == 2
    assert ibmi.calls[-1][0].password.get_secret_value() == "n3w"
    assert closed_pools == [
        f"conn:{conn.id}:v1",
        f"conn:{conn.id}:v1:ro",
        f"conn:{conn.id}:v1:explore",
    ]
    target = service.target(conn.id)
    assert target.server.password.get_secret_value() == "n3w"
    assert target.pool_key == f"conn:{conn.id}:v2"
    assert _stored_anywhere(bound_engine, "n3w") == []
    assert [purpose for purpose, _, _ in _reveals(bound_engine)] == [
        "connection.update",  # the stored password still decrypts
        "tool.call",
    ]


def test_options_and_pin_changes(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    closed_pools: list[str],
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add(options={"naming": "system"})
    adam = people["adam"]

    updated = update_ibmi(
        service,
        adam,
        conn.name,
        options={"access": "all", "libraries": "ORDLIB"},
        unset_options=["naming"],
        fingerprint=NEW_PIN.upper().replace("SHA256:", "sha256:"),
    )

    assert updated.options == {"access": "all", "libraries": "ORDLIB"}
    assert updated.tls_fingerprint == NEW_PIN
    assert updated.credential_version == 2
    server, options = ibmi.calls[-1]
    assert (server.fingerprint, server.password.get_secret_value()) == (
        NEW_PIN,
        PASSWORD,
    )
    assert options == {"access": "all", "libraries": "ORDLIB"}
    assert _reveals(bound_engine) == [("connection.update", "adam", None)]
    assert closed_pools == [
        f"conn:{conn.id}:v1",
        f"conn:{conn.id}:v1:ro",
        f"conn:{conn.id}:v1:explore",
    ]
    # The password is sealed again, to the new pin.
    assert service.target(conn.id).server.fingerprint == NEW_PIN

    unchanged = update_ibmi(service, adam, conn.name, options={"access": "all"})

    assert unchanged.credential_version == 2
    assert len(ibmi.calls) == 2
    assert closed_pools == [
        f"conn:{conn.id}:v1",
        f"conn:{conn.id}:v1:ro",
        f"conn:{conn.id}:v1:explore",
    ]


def test_an_update_that_fails_to_sign_on_changes_nothing(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    closed_pools: list[str],
    people: dict[str, Principal],
) -> None:
    conn = add()
    ibmi.error = MapepireAuthError("rejected the credentials")

    with pytest.raises(SignOnFailed):
        update_ibmi(service, people["adam"], conn.name, password=SecretStr("wrong"))

    ibmi.error = None
    assert service.get(people["adam"], conn.name).credential_version == 1
    assert service.target(conn.id).server.password.get_secret_value() == PASSWORD
    assert closed_pools == []


def test_only_the_owner_updates_a_connection(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """An admin re-pinning or loosening another owner's connection would send
    that owner's password elsewhere, or widen their bindings."""
    adams = add()
    changes: list[dict[str, Any]] = [
        {"password": SecretStr("n3w")},
        {"options": {"access": "all"}},
        {"fingerprint": "sha256:" + "ab" * 32},
    ]

    for change in changes:
        for ref in (f"adam/{adams.name}", str(adams.id)):
            with pytest.raises(ConnectionNotOwned, match="only its owner changes it"):
                update_ibmi(service, people["root"], ref, **change)
    assert len(ibmi.calls) == 1  # the add's sign-on only
    assert _audit(bound_engine) == []  # no password was revealed
    assert service.get(people["adam"], adams.name).credential_version == 1


# ---------------------------------------------------------------------------
# sign-on holds: every rejected sign-on counts toward QMAXSIGN
# ---------------------------------------------------------------------------


@dataclass
class Clock:
    """Stands in for the service's ``time`` module."""

    now: float = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(service_mod, "time", fake)
    return fake


REJECTED = MapepireAuthError("rejected the credentials for OHINSPECT")


def _rejected(add: Callable[..., service_mod.Connection], **kwargs: Any) -> None:
    with pytest.raises(SignOnFailed, match="rejected the sign-on"):
        add(**kwargs)


def test_two_rejections_in_a_row_hold_the_profile_for_a_day(
    add: Callable[..., service_mod.Connection], ibmi: FakeIBMi, clock: Clock
) -> None:
    """After two rejections in a row, nobody signs on as that profile on that
    system (the pinned certificate, whatever the host is called) until a day
    has passed; other profiles and systems are not held."""
    ibmi.error = REJECTED
    _rejected(add)
    _rejected(add, owner="bob")
    ibmi.error = None

    with pytest.raises(SignOnThrottled):
        add()
    with pytest.raises(SignOnThrottled):
        add(owner="bob", host="10.1.2.3")
    assert len(ibmi.calls) == 2

    add(user="ohother")
    add(owner="bob", fingerprint=NEW_PIN)
    clock.now += service_mod.SIGN_ON_HOLD - 1
    with pytest.raises(SignOnThrottled):
        add()
    clock.now += 1
    assert add().user == "OHINSPECT"
    assert len(ibmi.calls) == 5


def test_one_rejection_holds_nothing_and_a_sign_on_clears_it(
    add: Callable[..., service_mod.Connection], ibmi: FakeIBMi, clock: Clock
) -> None:
    """A mistyped password costs one rejection and nothing else; a valid
    sign-on resets the IBM i's count, and so the hold's."""
    ibmi.error = REJECTED
    _rejected(add)
    ibmi.error = None
    add()
    ibmi.error = REJECTED
    _rejected(add, owner="bob")
    _rejected(add, owner="bob")
    with pytest.raises(SignOnThrottled):
        add(owner="bob")
    assert len(ibmi.calls) == 4


def test_the_spelling_of_the_pin_or_the_user_is_one_profile(
    add: Callable[..., service_mod.Connection], ibmi: FakeIBMi, clock: Clock
) -> None:
    ibmi.error = REJECTED
    _rejected(add)
    _rejected(add)
    digits = PIN.removeprefix("sha256:")
    colons = ":".join(digits[i : i + 2] for i in range(0, 64, 2))
    for fingerprint in (PIN.upper(), digits, colons, f"SHA256:{digits}"):
        with pytest.raises(SignOnThrottled):
            add(owner="bob", fingerprint=fingerprint)
    with pytest.raises(SignOnThrottled):
        add(owner="bob", user=" OhInspect ")
    assert len(ibmi.calls) == 2


def test_the_pin_is_checked_before_a_sign_on_is_counted(
    add: Callable[..., service_mod.Connection], ibmi: FakeIBMi, clock: Clock
) -> None:
    """A host that does not present the pin gets no sign-on, and is not
    counted against the profile it names."""
    ibmi.error = REJECTED
    _rejected(add)
    ibmi.certificate = NEW_PIN
    with pytest.raises(CertificateMismatch) as info:
        add(owner="bob", host="elsewhere.example.com")
    assert (info.value.expected, info.value.actual) == (PIN, NEW_PIN)
    ibmi.certificate = None
    _rejected(add)
    assert len(ibmi.calls) == 2


def test_check_and_update_are_held_too(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    people: dict[str, Principal],
    clock: Clock,
) -> None:
    conn = add()
    ibmi.error = REJECTED
    for _ in range(2):
        with pytest.raises(SignOnFailed):
            service.check(people["adam"], conn.name)
    ibmi.error = None

    with pytest.raises(SignOnThrottled):
        service.check(people["adam"], conn.name)
    with pytest.raises(SignOnThrottled):
        update_ibmi(service, people["adam"], conn.name, password=SecretStr("n3w"))
    with pytest.raises(SignOnThrottled):
        add(owner="root")  # the same profile on the same system, by someone else
    # Check is for whoever may explore: another owner's personal connection
    # is not checked, admins included.
    with pytest.raises(ConnectionNotOwned):
        service.check(people["root"], f"adam/{conn.name}")
    assert len(ibmi.calls) == 3  # the add and the two rejected checks


def test_a_day_of_guessing_lands_two_rejections(
    service: ConnectionsService,
    people: dict[str, Principal],
    ibmi: FakeIBMi,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QMAXSIGN as shipped (3): the IBM i counts rejected sign-ons in a row
    from every client, and only a valid sign-on resets the count. A member
    guessing every five minutes for a day lands two; the third lands when the
    hold ends, so a profile nobody signs on as is disabled after about a day."""
    invalid = 0

    async def qmaxsign(
        server: DaemonServer, options: dict[str, str], address: str | None
    ) -> SignOn:
        nonlocal invalid
        ibmi.calls.append((server, dict(options)))
        invalid += 1
        raise MapepireAuthError("rejected the credentials")

    monkeypatch.setattr(service_mod, "sign_on", qmaxsign)

    def guess() -> None:
        with pytest.raises((SignOnFailed, SignOnThrottled)):
            add_ibmi(
                service,
                people["bob"],
                user="ohinspect",
                password=SecretStr("guess"),
            )

    start = clock.now
    while clock.now < start + service_mod.SIGN_ON_HOLD:
        guess()
        clock.now += 301
    assert invalid == 2

    clock.now = start + 301 + service_mod.SIGN_ON_HOLD  # the hold of the second ends
    guess()
    assert invalid == 3


def test_a_pool_sign_on_clears_the_rejections_recorded_before_it_began(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    clock: Clock,
) -> None:
    """A pool's job signing on resets the IBM i's count. One that began
    before a rejection was recorded may have reached the IBM i first, so it
    leaves that rejection counted."""
    pool_server = DaemonServer(
        host="10.1.2.3",
        user="OHINSPECT",
        password=SecretStr(PASSWORD),
        fingerprint=PIN,
    )
    ibmi.error = REJECTED
    _rejected(add)
    began = clock.now
    clock.now += 1
    _rejected(add)

    service.signed_on(pool_server, began)
    with pytest.raises(SignOnThrottled):
        add()
    service.signed_on(pool_server, clock.now)
    _rejected(add)
    assert len(ibmi.calls) == 3


def test_one_sign_on_at_a_time_per_person_and_two_per_profile(
    service: ConnectionsService,
    people: dict[str, Principal],
    ibmi: FakeIBMi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sign-ons in flight count as rejections to come: even if every one is
    rejected, the profile gets no more than two in a row."""
    started, finish = threading.Barrier(3), threading.Event()

    async def slow_rejection(
        server: DaemonServer, options: dict[str, str], address: str | None
    ) -> Any:
        ibmi.calls.append((server, dict(options)))
        await asyncio.to_thread(started.wait, 10)
        await asyncio.to_thread(finish.wait, 10)
        raise REJECTED

    monkeypatch.setattr(service_mod, "sign_on", slow_rejection)

    def _add(who: str, user: str = "ohinspect") -> service_mod.Connection:
        return add_ibmi(
            service,
            people[who],
            user=user,
            password=SecretStr(PASSWORD),
        )

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(_add, "adam")
        second = pool.submit(_add, "bob")
        started.wait(10)
        with pytest.raises(SignOnThrottled):
            _add("root")  # the same profile on the same system
        with pytest.raises(SignOnThrottled, match="yours"):
            _add("adam", user="ohother")  # the same person
        finish.set()
        for answer in (first, second):
            with pytest.raises(SignOnFailed):
                answer.result(10)

    assert len(ibmi.calls) == 2


def test_a_person_whose_sign_ons_keep_being_rejected_is_held_off(
    add: Callable[..., service_mod.Connection], ibmi: FakeIBMi
) -> None:
    """One profile at a time is not the limit: spreading wrong passwords over
    many profiles is."""
    ibmi.error = REJECTED
    for n in range(service_mod.SIGN_ON_REJECTIONS):
        with pytest.raises(SignOnFailed):
            add(user=f"user{n}")

    with pytest.raises(SignOnThrottled):
        add(user="another")
    assert len(ibmi.calls) == service_mod.SIGN_ON_REJECTIONS
    with pytest.raises(SignOnFailed):
        add(owner="bob", user="another")  # bob is not held off


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------


def _use(engine: Engine, agent_id: str, connection_id: UUID) -> None:
    """Agent ``agent_id``'s source ``system`` runs on the connection."""
    with engine.begin() as db:
        db.execute(
            insert(agent_sources).values(
                agent_id=agent_id,
                source="system",
                type="ibmi",
                connection_id=connection_id,
            )
        )


def _unuse(engine: Engine) -> None:
    with engine.begin() as db:
        db.execute(delete(agent_sources))


def test_remove_is_refused_while_agents_use_it(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add()
    _use(bound_engine, "order-holds", conn.id)
    _use(bound_engine, "audit", conn.id)

    with pytest.raises(ConnectionInUse) as info:
        service.remove(people["adam"], conn.name)

    assert info.value.agent_ids == ["audit", "order-holds"]
    assert service.get(people["adam"], conn.name).id == conn.id


def test_remove_deletes_the_row_and_the_secret_and_closes_the_pool(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    closed_pools: list[str],
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add()

    service.remove(people["adam"], conn.name)

    with pytest.raises(ConnectionNotFound):
        service.get(people["adam"], conn.name)
    with bound_engine.connect() as db:
        assert db.execute(select(func.count()).select_from(vault_secrets)).scalar() == 0
    assert closed_pools == [
        f"conn:{conn.id}:v1",
        f"conn:{conn.id}:v1:ro",
        f"conn:{conn.id}:v1:explore",
    ]


def test_an_apply_that_lands_during_remove_is_connection_in_use(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    conn = add()
    # The check saw no source; the apply committed before the delete ran.
    _use(bound_engine, "order-holds", conn.id)
    used_by = service.used_by
    seen = iter([[]])
    monkeypatch.setattr(
        service,
        "used_by",
        lambda connection_id: next(seen, None) or used_by(connection_id),
    )

    with pytest.raises(ConnectionInUse) as info:
        service.remove(people["adam"], conn.name)

    assert info.value.agent_ids == ["order-holds"]
    assert service.get(people["adam"], conn.name).id == conn.id


# ---------------------------------------------------------------------------
# target
# ---------------------------------------------------------------------------


def test_target_is_cached_per_version_and_audited_on_reveal(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    bound_engine: Engine,
) -> None:
    conn = add(options={"access": "read only"})

    first = service.target(conn.id, agent_id="order-holds", run_id="run-1")
    again = service.target(conn.id, agent_id="order-holds", run_id="run-2")

    assert again is first
    assert (first.connection_id, first.name, first.user, first.system_name) == (
        conn.id,
        conn.name,
        "OHINSPECT",
        "ACMEDEV",
    )
    assert first.server.fingerprint == PIN
    assert first.server.password.get_secret_value() == PASSWORD
    assert (first.access, first.jdbc_options) == ("read only", {"access": "read only"})
    assert first.pool_key == f"conn:{conn.id}:v1"
    assert _reveals(bound_engine) == [("tool.call", None, "run-1")]
    with bound_engine.connect() as db:
        agent = db.execute(
            select(vault_audit.c.agent_id).where(vault_audit.c.action == "reveal")
        ).scalar_one()
    assert agent == "order-holds"


def test_a_row_edited_to_another_host_fails_to_decrypt(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add()
    with bound_engine.begin() as db:
        db.execute(
            update(connections)
            .where(connections.c.id == conn.id)
            .values(host="attacker.example.com")
        )

    with pytest.raises(VaultError, match="failed to decrypt"):
        service.target(conn.id)
    with pytest.raises(VaultError):
        service.check(people["adam"], conn.name)
    # A new password is not sent to where the edited row now points.
    with pytest.raises(VaultError):
        update_ibmi(service, people["adam"], conn.name, password=SecretStr("n3w"))
    assert len(ibmi.calls) == 1  # only the add signed on


def test_a_row_edited_to_another_pin_fails_to_decrypt(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    bound_engine: Engine,
) -> None:
    conn = add()
    with bound_engine.begin() as db:
        db.execute(
            update(connections)
            .where(connections.c.id == conn.id)
            .values(tls_fingerprint=NEW_PIN)
        )

    # The attacker's certificate never receives the password.
    with pytest.raises(VaultError, match="failed to decrypt"):
        service.target(conn.id)


def test_target_of_an_unknown_connection(service: ConnectionsService) -> None:
    with pytest.raises(ConnectionNotFound):
        service.target(uuid4())


def _set_disabled(engine: Engine, owner: Principal, disabled: bool) -> None:
    with engine.begin() as db:
        db.execute(
            update(principals)
            .where(principals.c.id == owner.id)
            .values(disabled_at=func.now() if disabled else None)
        )


def test_a_disabled_owners_connection_runs_nothing(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """Even from the cache, and without revealing the password; the owner's
    connection works again once they are enabled."""
    conn = add()
    first = service.target(conn.id)

    _set_disabled(bound_engine, people["adam"], True)
    with pytest.raises(OwnerDisabled) as info:
        service.target(conn.id)
    assert (info.value.owner, info.value.name) == ("adam", conn.name)
    assert (
        str(info.value) == f"Connection adam/{conn.name} is unusable: adam is disabled"
    )
    assert len(_reveals(bound_engine)) == 1

    _set_disabled(bound_engine, people["adam"], False)
    assert service.target(conn.id) is first


def _attribution(engine: Engine) -> list[tuple[str, str | None, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                vault_audit.c.action, vault_audit.c.principal, vault_audit.c.via
            ).order_by(vault_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


def test_the_audit_names_the_person_and_what_acts_for_them(
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """adam's service account acts for adam: every vault operation it causes
    is adam's, through ``sa:ci-nightly``."""
    ci = replace(people["adam"], via="sa:ci-nightly")
    conn = add_ibmi(
        service,
        ci,
        user="ohinspect",
        password=SecretStr(PASSWORD),
    )
    service.check(ci, conn.name)
    token = current_principal.set(ci)
    try:
        service.target(conn.id, agent_id="order-holds", run_id="run-1")
    finally:
        current_principal.reset(token)
    service.explore_target(ci, conn.name)
    update_ibmi(service, ci, conn.name, password=SecretStr("n3w-password"))
    service.remove(ci, conn.name)

    by_ci = ("adam", "sa:ci-nightly")
    assert _attribution(bound_engine) == [
        ("create", *by_ci),
        ("reveal", *by_ci),  # check
        ("reveal", *by_ci),  # tool call
        ("reveal", *by_ci),  # explore
        ("reveal", *by_ci),  # update reads the current password first
        ("update", *by_ci),
        ("delete", *by_ci),
    ]


# ---------------------------------------------------------------------------
# explore_target
# ---------------------------------------------------------------------------


def _audit(engine: Engine) -> list[tuple[str, str | None, str | None, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                vault_audit.c.action,
                vault_audit.c.purpose,
                vault_audit.c.principal,
                vault_audit.c.outcome,
            )
            .where(vault_audit.c.action == "reveal")
            .order_by(vault_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


def test_explore_target_has_its_own_pool_and_keeps_the_options(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
) -> None:
    conn = add(options={"naming": "system", "libraries": "ORDLIB"})

    target = service.explore_target(people["adam"], conn.name)

    assert target.pool_key == f"conn:{conn.id}:v1:explore"
    assert target.jdbc_options == {
        "access": "read call",
        "naming": "system",
        "libraries": "ORDLIB",
    }
    assert target.server.password.get_secret_value() == PASSWORD
    assert (target.name, target.user, target.system_name) == (
        conn.name,
        "OHINSPECT",
        "ACMEDEV",
    )


@pytest.mark.parametrize(
    ("access", "explored"), [("all", "read call"), ("read only", "read only")]
)
def test_explore_target_caps_access_at_read_call(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    access: str,
    explored: str,
) -> None:
    conn = add(options={"access": access})

    target = service.explore_target(people["adam"], conn.name)

    assert (target.access, target.jdbc_options["access"]) == (explored, explored)
    assert service.get(people["adam"], conn.name).jdbc_access == access


def test_every_explore_target_reveals_and_audits_and_nothing_is_cached(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = add()

    service.explore_target(people["adam"], conn.name)
    service.explore_target(people["adam"], str(conn.id))

    assert _audit(bound_engine) == [("reveal", "explore", "adam", "ok")] * 2
    assert service._targets == {}


def test_only_the_owner_explores_as_a_connection(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    adams = add()
    roots = add(owner="root", name="mine")

    for ref in (f"adam/{adams.name}", str(adams.id)):
        with pytest.raises(ConnectionNotOwned, match="only its owner explores it"):
            service.explore_target(people["root"], ref)
    with pytest.raises(ConnectionNotFound):
        service.explore_target(people["bob"], str(adams.id))
    assert _audit(bound_engine) == []

    target = service.explore_target(people["root"], "root/mine")
    assert target.connection_id == roots.id


def test_an_options_change_retires_the_explore_pool_too(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    closed_pools: list[str],
    people: dict[str, Principal],
) -> None:
    """Jobs apply JDBC options when they open: naming drift reaches exploration
    through a fresh pool."""
    conn = add()

    update_ibmi(service, people["adam"], conn.name, options={"naming": "system"})

    assert closed_pools == [
        f"conn:{conn.id}:v1",
        f"conn:{conn.id}:v1:ro",
        f"conn:{conn.id}:v1:explore",
    ]
    target = service.explore_target(people["adam"], conn.name)
    assert target.pool_key == f"conn:{conn.id}:v2:explore"
    assert target.jdbc_options["naming"] == "system"


# ---------------------------------------------------------------------------
# routes → service → database, through FastAPI's worker threads
# ---------------------------------------------------------------------------


def test_routes_drive_the_service_end_to_end(
    service: ConnectionsService,
    closed_pools: list[str],
    people: dict[str, Principal],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sync routes run in worker threads; sign-on and pool closes reach the
    app's event loop from there."""
    monkeypatch.setattr(router_mod, "get_connections_service", lambda: service)
    app = FastAPI()
    app.include_router(router_mod.connections_router)

    @app.middleware("http")
    async def as_adam(request: Any, call_next: Any) -> Any:
        request.state.principal = people["adam"]
        request.state.scopes = ["agents:*:read"]  # used_by lists every agent
        return await call_next(request)

    client = TestClient(app)
    added = client.post(
        "/connections",
        json={
            "name": "ohinspect@acmedev",
            "document": ibmi_document(),
            "secrets": {"PASSWORD": PASSWORD},
        },
    )
    assert added.status_code == 201, added.text
    conn_id = UUID(added.json()["id"])
    _use(service._db(), "order-holds", conn_id)

    listed = client.get("/connections")
    updated = client.patch(
        "/connections/adam/ohinspect@acmedev", json={"secrets": {"PASSWORD": "n3w"}}
    )
    in_use = client.delete("/connections/ohinspect@acmedev")
    _unuse(service._db())
    removed = client.delete(f"/connections/{conn_id}")

    assert [c["used_by"] for c in listed.json()] == [["order-holds"]]
    assert "is_default" not in added.json()
    assert updated.json()["credential_version"] == 2
    assert (in_use.status_code, in_use.json()["agents"]) == (409, ["order-holds"])
    assert removed.status_code == 204
    assert closed_pools == [
        f"conn:{conn_id}:v1",
        f"conn:{conn_id}:v1:ro",
        f"conn:{conn_id}:v1:explore",
        f"conn:{conn_id}:v2",
        f"conn:{conn_id}:v2:ro",
        f"conn:{conn_id}:v2:explore",
    ]
    for response in (added, listed, updated, in_use):
        assert PASSWORD not in response.text and "n3w" not in response.text


def test_a_revealed_password_is_masked_in_its_basic_auth_form(
    add: Callable[..., service_mod.Connection],
    service: ConnectionsService,
    ibmi: FakeIBMi,
    people: dict[str, Principal],
) -> None:
    import base64

    from vault import redact

    before = add()
    service.check(people["adam"], before.name)

    basic = base64.b64encode(f"{before.user}:{PASSWORD}".encode()).decode()
    server, _ = ibmi.calls[-1]
    assert server.auth_header() == f"Basic {basic}"
    assert redact.redact(f"Authorization: Basic {basic}") == (
        f"Authorization: Basic {redact.MASK}"
    )


def test_a_failed_forget_of_sources_is_retried_whole(
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forget removes each agent-owned connection with its source row and
    its secrets in one transaction, so one that fails part way (the vault
    refuses a delete) leaves the rows, and a v2 apply keyed on them
    (``app.manifest.apply``) runs it again; the second run finishes."""
    from db.tables import agent_sources
    from sources.service import SourcesService

    adam = people["adam"]
    vault = service._vault
    ids = {
        name: vault.put(
            owner_id=adam.id,
            kind="agent.source.secret",
            name=f"sales/{name}",
            value=SecretStr("pw"),
        ).id
        for name in ("A", "B")
    }
    import toolbox.service as toolbox_service

    monkeypatch.setattr(
        toolbox_service,
        "get_supervisor",
        lambda: type(
            "S", (), {"stop": lambda self, m: 0, "drain": lambda self, m: 0}
        )(),
    )
    connection_id = uuid4()
    with bound_engine.begin() as tx:
        tx.execute(
            insert(connections).values(
                id=connection_id,
                type="postgres",
                owner_id=adam.id,
                name="sales.shop",
                agent_id="sales",
                agent_source="shop",
                config={"password": "${A}", "user": "${B}"},
                secret_ids={n: str(i) for n, i in ids.items()},
            )
        )
        tx.execute(
            insert(agent_sources).values(
                agent_id="sales",
                source="shop",
                type="postgres",
                connection_id=connection_id,
                applied_by=adam.id,
            )
        )
    sources = SourcesService(engine=bound_engine, vault=vault)
    monkeypatch.setattr(service_mod, "get_connections_service", lambda: service)
    import sources.service as sources_mod

    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: service)
    real_delete, calls = vault.delete, []

    def flaky(secret_id: UUID, **kwargs: Any) -> None:
        calls.append(secret_id)
        if len(calls) == 2:
            raise VaultError("the vault is down")
        real_delete(secret_id, **kwargs)

    monkeypatch.setattr(vault, "delete", flaky)
    with pytest.raises(VaultError):
        sources.forget("sales", adam)
    assert set(sources.rows("sales")) == {"shop"}

    sources.forget("sales", adam)
    assert sources.rows("sales") == {}
    with bound_engine.connect() as conn:
        left = conn.execute(
            select(func.count()).where(vault_secrets.c.id.in_(list(ids.values())))
        ).scalar_one()
    assert left == 0


# ---------------------------------------------------------------------------
# Toolbox connections: Postgres, MySQL, SQLite
# ---------------------------------------------------------------------------

CRM = f"crm-{uuid4().hex}"


@dataclass
class FakeToolbox:
    """Stands in for ``toolbox.service.validate``: records each load."""

    loads: list[tuple[dict[str, Any], dict[str, str]]] = field(default_factory=list)
    error: Exception | None = None
    gate: threading.Event | None = None
    started: threading.Event = field(default_factory=threading.Event)

    def validate(
        self,
        sources: dict[str, dict[str, Any]],
        tools: dict[str, Any],
        prebuilt: list[Any],
        env: dict[str, str],
    ) -> None:
        [source] = sources.values()  # under the connection's name
        self.loads.append((source, dict(env)))
        self.started.set()
        if self.gate is not None:
            self.gate.wait(10)
        if self.error is not None:
            raise self.error


@pytest.fixture
def toolbox(monkeypatch: pytest.MonkeyPatch) -> FakeToolbox:
    import toolbox.service as toolbox_service

    fake = FakeToolbox()
    monkeypatch.setattr(toolbox_service, "available", lambda: True)
    monkeypatch.setattr(toolbox_service, "validate", fake.validate)
    return fake


def _postgres(host: str = "192.0.2.20") -> dict[str, Any]:
    return {
        "type": "postgres",
        "host": host,
        "port": 5432,
        "database": "crm",
        "user": "crm_reader",
        "password": "${CRM_PASSWORD}",
    }


def _add_crm(
    service: ConnectionsService,
    who: Principal,
    scope: str = "personal",
    **document: Any,
) -> service_mod.Connection:
    return service.add(
        who,
        name="crm",
        scope=scope,
        document=_postgres(**document),
        secrets={"CRM_PASSWORD": SecretStr(CRM)},
    )


def test_a_postgres_connection_loads_once_and_seals_its_secret(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    conn = _add_crm(service, people["adam"])

    [(source, env)] = toolbox.loads
    assert source["type"] == "postgres" and source["access"] == "read_only"
    assert env == {"IXS0_CRM_PASSWORD": CRM}  # the child name a run uses
    assert (conn.type, conn.scope, conn.access) == ("postgres", "personal", "read_only")
    assert conn.document()["password"] == "${CRM_PASSWORD}"
    assert _stored_anywhere(bound_engine, CRM) == []
    with bound_engine.connect() as db:
        kind = db.scalar(
            select(vault_secrets.c.kind).where(
                vault_secrets.c.id == UUID(str(conn.secret_ids["CRM_PASSWORD"]))
            )
        )
    assert kind == "connection.secret"


def test_a_host_that_reaches_the_stack_is_refused(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    """A member's personal connection and an admin's instance one are both
    checked; the stack's own database is refused before any load."""
    for who, scope in (("adam", "personal"), ("root", "instance")):
        with pytest.raises(service_mod.ApiError) as refused:
            _add_crm(service, people[who], scope, host="agentos-db")
        assert refused.value.error_id == "source_host_refused"
    assert toolbox.loads == []


def test_sqlite_and_instance_scope_are_for_admins(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    with pytest.raises(service_mod.ApiError) as sqlite:
        service.add(
            people["adam"],
            name="local",
            document={"type": "sqlite", "database": "/tmp/x.db"},
        )
    with pytest.raises(service_mod.ApiError) as instance:
        _add_crm(service, people["adam"], "instance")
    assert (sqlite.value.error_id, instance.value.error_id) == (
        "sqlite_admin_only",
        "admin_required",
    )
    assert toolbox.loads == []


@pytest.mark.parametrize(
    ("document", "what"),
    [
        ({"type": t, "project": "acmedev-project"}, f"a {t} source")
        for t in ("bigquery", "cloud-sql-postgres", "spanner")
    ]
    + [
        (
            {"type": t, "address": ["203.0.113.10:6379"], "useGCPIAM": True},
            f"a {t} source with useGCPIAM",
        )
        for t in ("redis", "valkey")
    ],
)
def test_cloud_identity_types_are_for_admins(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    bound_engine: Engine,
    document: dict[str, Any],
    what: str,
) -> None:
    """A source that signs in as the instance's own cloud identity (by its
    type, or by redis's and valkey's useGCPIAM) is refused to a member at
    each of the four sites (add, change, check and explore, and a manifest
    naming it), and an admin's is accepted."""
    member, admin = people["adam"], people["root"]
    type_ = document["type"]
    said = (
        f"Connection 'gcp' is {what}: only an admin adds, changes, "
        "checks or explores one, because it signs in as the instance's own "
        "cloud identity."
    )

    def refused(call: Callable[[], Any]) -> None:
        with pytest.raises(service_mod.ApiError) as caught:
            call()
        assert (caught.value.status_code, caught.value.error_id) == (
            403,
            "source_admin_only",
        )
        assert caught.value.detail == said

    refused(lambda: service.add(member, name="gcp", document=document))
    assert toolbox.loads == []

    # An admin's instance connection: every member may name it, but not
    # check, explore or name it in a manifest.
    service.add(admin, name="gcp", scope="instance", document=document)
    assert len(toolbox.loads) == 1
    refused(lambda: service.check(member, "gcp"))
    refused(lambda: service.explore_connection(member, "gcp"))
    refused(lambda: service.resolve(member, "gcp"))
    service.check(admin, "gcp")
    assert service.resolve(admin, "gcp").type == type_

    # A member's own row of the type (stored before the rule): changing,
    # removing and checking it are refused too.
    own = service.add(admin, name="gcp", document=document)
    with bound_engine.begin() as db:
        db.execute(
            update(connections)
            .where(connections.c.id == own.id)
            .values(owner_id=member.id)
        )
    refused(lambda: service.update(member, "gcp", scope="personal", document=document))
    refused(lambda: service.remove(member, "gcp", scope="personal"))
    refused(lambda: service.check(member, "gcp", scope="personal"))


def test_a_member_may_not_turn_on_gcp_iam_for_redis(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    """useGCPIAM off (absent or false) is any member's; a change that turns
    it on, also through a reference, is refused before anything loads."""
    member = people["adam"]
    plain = {"type": "redis", "address": ["203.0.113.10:6379"]}
    service.add(member, name="cache", document=plain)
    service.add(member, name="cache2", document={**plain, "useGCPIAM": False})
    loads = len(toolbox.loads)
    for on in (True, "${IAM}"):
        with pytest.raises(service_mod.ApiError) as caught:
            service.update(
                member,
                "cache",
                scope="personal",
                document={**plain, "useGCPIAM": on},
                secrets={"IAM": SecretStr("true")} if isinstance(on, str) else None,
            )
        assert caught.value.error_id == "source_admin_only"
    assert len(toolbox.loads) == loads


def test_every_reference_needs_a_value(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    with pytest.raises(service_mod.ApiError) as missing:
        service.add(people["adam"], name="crm", document=_postgres())
    assert (missing.value.error_id, missing.value.extra["names"]) == (
        "secret_missing",
        ["CRM_PASSWORD"],
    )
    with pytest.raises(service_mod.ApiError) as invalid:
        service.add(
            people["adam"],
            name="crm",
            document=_postgres(),
            secrets={"CRM_PASSWORD": SecretStr("line\nbreak")},
        )
    assert invalid.value.error_id == "secret_invalid"
    assert toolbox.loads == []


def test_a_rejected_load_stores_nothing(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    import toolbox.service as toolbox_service

    toolbox.error = toolbox_service.ToolboxRejected("password authentication failed")
    with pytest.raises(service_mod.ApiError) as rejected:
        _add_crm(service, people["adam"])
    assert rejected.value.error_id == "toolbox_rejected"
    with bound_engine.connect() as db:
        assert db.scalar(select(func.count()).select_from(connections)) == 0
        assert db.scalar(select(func.count()).select_from(vault_secrets)) == 0


def test_a_toolbox_load_counts_as_a_sign_on(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    """One sign-on at a time per person: a second add while the first loads
    is refused (429 rate_limited)."""
    toolbox.gate = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(_add_crm, service, people["adam"])
        assert toolbox.started.wait(10)
        with pytest.raises(SignOnThrottled):
            service.add(
                people["adam"],
                name="crm2",
                document=_postgres(),
                secrets={"CRM_PASSWORD": SecretStr(CRM)},
            )
        toolbox.gate.set()
        assert first.result(10).name == "crm"
    assert len(toolbox.loads) == 1


def test_a_toolbox_connection_is_explored_without_an_ibmi_target(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    conn = _add_crm(service, people["adam"])
    assert service.explore_connection(people["adam"], "crm").id == conn.id
    with pytest.raises(service_mod.ApiError) as refused:
        service.explore_target(people["adam"], "crm")
    assert refused.value.error_id == "explore_op_unsupported"


def test_a_document_edited_outside_the_service_fails_to_decrypt(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """The secret is bound to the document's digest: a row moved to another
    host (say by hand in the database) does not hand it the password."""
    conn = _add_crm(service, people["adam"])
    service.check(people["adam"], "crm")
    with bound_engine.begin() as tx:
        tx.execute(
            update(connections)
            .where(connections.c.id == conn.id)
            .values(config=dict(conn.config, host="203.0.113.9"))
        )
    with pytest.raises(VaultError, match="failed to decrypt"):
        service.check(people["adam"], "crm")
    assert len(toolbox.loads) == 2  # the add and the first check


def test_names_resolve_personal_first_then_instance(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    shared = _add_crm(service, people["root"], "instance")
    assert service.get(people["adam"], "crm").id == shared.id
    mine = _add_crm(service, people["adam"])
    assert service.get(people["adam"], "crm").id == mine.id
    assert service.get(people["adam"], "crm", "instance").id == shared.id
    assert service.get(people["bob"], "crm").id == shared.id
    # bob reads the instance connection, but only an admin changes it.
    with pytest.raises((ConnectionNotOwned, service_mod.ApiError)):
        service.update(people["bob"], "crm", secrets={"CRM_PASSWORD": SecretStr("n3w")})


def test_an_instance_connection_outlives_its_admins_disable(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """An instance connection is the instance's: a disabled admin who added
    it does not stop others using it."""
    shared = _add_crm(service, people["root"], "instance")
    with bound_engine.begin() as tx:
        tx.execute(
            update(principals)
            .where(principals.c.id == people["root"].id)
            .values(disabled_at=func.now())
        )
    service.check(people["bob"], "crm")
    assert service.get(people["bob"], "crm").id == shared.id


# ---------------------------------------------------------------------------
# agent-owned connections
# ---------------------------------------------------------------------------


def _source_secret(service: ConnectionsService, owner: Principal, name: str) -> UUID:
    return (
        service._secrets()
        .put(
            owner_id=owner.id,
            kind="agent.source.secret",
            name=f"sales/{name}",
            value=SecretStr("pw"),
        )
        .id
    )


def _hold(engine: Engine, connection: service_mod.Connection, by: Principal) -> None:
    from db.tables import agent_sources

    with engine.begin() as tx:
        tx.execute(
            insert(agent_sources).values(
                agent_id=connection.agent_id,
                source=connection.agent_source,
                type=connection.type,
                connection_id=connection.id,
                access=connection.access,
                applied_by=by.id,
            )
        )


def test_the_latest_applier_owns_the_agents_connections(
    service: ConnectionsService,
    people: dict[str, Principal],
) -> None:
    adam, root = people["adam"], people["root"]
    secret = _source_secret(service, adam, "SHOP_PASSWORD")
    config = {"host": "192.0.2.20", "password": "${SHOP_PASSWORD}"}
    first = service.put_agent_owned(
        adam,
        "sales",
        "shop",
        type_="postgres",
        config=config,
        secret_ids={"SHOP_PASSWORD": secret},
        access="read_only",
    )
    again = service.put_agent_owned(
        root,
        "sales",
        "shop",
        type_="postgres",
        config=config,
        secret_ids={"SHOP_PASSWORD": secret},
        access="read_only",
    )
    assert (first.owner, again.owner) == ("adam", "root")
    assert again.id == first.id
    assert again.credential_version == first.credential_version  # unchanged
    # An agent-owned connection is reached by id only, never by name.
    with pytest.raises(ConnectionNotFound):
        service.get(root, again.name)
    changed = service.put_agent_owned(
        root,
        "sales",
        "shop",
        type_="postgres",
        config=config,
        secret_ids={"SHOP_PASSWORD": secret},
        access="read_write",
    )
    assert changed.credential_version == first.credential_version + 1


def test_a_value_two_sources_share_goes_with_the_last_one(
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    """Two inline sources of one agent may reference the same name; removing
    one source keeps the value the other still lists. Each source's row goes
    first: the foreign key restricts deleting a connection a row holds."""
    adam = people["adam"]
    shared = _source_secret(service, adam, "PASSWORD")
    owned = {
        source: service.put_agent_owned(
            adam,
            "sales",
            source,
            type_="postgres",
            config={"host": "192.0.2.20", "password": "${PASSWORD}"},
            secret_ids={"PASSWORD": shared},
            access="read_only",
        )
        for source in ("shop", "crm")
    }
    for connection in owned.values():
        _hold(bound_engine, connection, adam)

    with pytest.raises(IntegrityError), bound_engine.begin() as tx:
        tx.execute(delete(connections).where(connections.c.id == owned["shop"].id))

    assert service.remove_agent_owned("sales", "shop", actor=adam) == ["sales.shop"]
    with bound_engine.connect() as db:
        assert db.scalar(select(func.count()).where(vault_secrets.c.id == shared)) == 1
    assert service.remove_agent_owned("sales", actor=adam) == ["sales.crm"]
    with bound_engine.connect() as db:
        assert db.scalar(select(func.count()).where(vault_secrets.c.id == shared)) == 0
        assert db.scalar(select(func.count()).select_from(connections)) == 0


def _disable(engine: Engine, who: Principal, disabled: bool = True) -> None:
    with engine.begin() as tx:
        tx.execute(
            update(principals)
            .where(principals.c.id == who.id)
            .values(disabled_at=func.now() if disabled else None)
        )


def test_after_an_admin_applies_the_admin_answers_for_the_source(
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """adam applied agent sales, then root applied it again: the connection
    is root's now, so disabling adam leaves the source loadable and disabling
    root does not."""
    import sources.service as sources_mod
    from sources.service import SourcesService

    monkeypatch.setattr(sources_mod, "get_connections_service", lambda: service)
    adam, root = people["adam"], people["root"]
    secret = _source_secret(service, adam, "SHOP_PASSWORD")
    for applier in (adam, root):
        connection = service.put_agent_owned(
            applier,
            "sales",
            "shop",
            type_="postgres",
            config={"host": "192.0.2.20", "password": "${SHOP_PASSWORD}"},
            secret_ids={"SHOP_PASSWORD": secret},
            access="read_only",
        )
    _hold(bound_engine, connection, root)
    sources = SourcesService(engine=bound_engine, vault=service._vault)

    _disable(bound_engine, adam)
    assert sources.rows("sales")["shop"].owner_disabled is False
    _disable(bound_engine, root)
    assert sources.rows("sales")["shop"].owner_disabled is True
    import db.session
    import toolbox.service as toolbox_service

    spec = {"sources": {"shop": {"type": "postgres"}}, "tools": {}, "prebuilt": []}
    monkeypatch.setattr(
        db.session,
        "get_postgres_db",
        lambda: SimpleNamespace(
            get_config=lambda *a, **k: {
                "config": {"dependencies": {"toolbox": spec, "sources": {}}}
            }
        ),
    )
    key = toolbox_service.ProcessKey(
        "agent",
        "sales",
        1,
        (("shop", str(connection.id), connection.credential_version),),
    )
    with pytest.raises(OwnerDisabled):
        sources.load(key)


def test_an_instance_ibmi_connection_serves_everyone_after_its_admin_goes(
    service: ConnectionsService,
    people: dict[str, Principal],
    bound_engine: Engine,
) -> None:
    shared = add_ibmi(service, people["root"], name="shared", scope="instance")
    _disable(bound_engine, people["root"])

    assert service.target(shared.id, agent_id="order-holds").server.host == (
        "acmedev.example.com"
    )
    # Every member explores an instance connection (read call at most).
    assert service.explore_target(people["bob"], "shared").access == "read call"


@pytest.mark.parametrize("params", [[["host", "agentos-db"]], "host=agentos-db"])
def test_query_params_must_be_a_mapping_on_add_and_update(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
    params: Any,
) -> None:
    """A list of pairs would slip past the host check; a string was a 500."""
    with pytest.raises(service_mod.InvalidConnection, match="queryParams"):
        service.add(
            people["adam"],
            name="crm",
            document={**_postgres(), "queryParams": params},
            secrets={"CRM_PASSWORD": SecretStr(CRM)},
        )
    _add_crm(service, people["adam"])
    with pytest.raises(service_mod.InvalidConnection, match="queryParams"):
        service.update(
            people["adam"], "crm", document={**_postgres(), "queryParams": params}
        )
    assert len(toolbox.loads) == 1


def test_add_and_update_carry_the_documents_warnings(
    service: ConnectionsService,
    toolbox: FakeToolbox,
    people: dict[str, Principal],
) -> None:
    # bigquery is admin only (it signs in as the instance's cloud identity).
    conn = service.add(
        people["root"],
        name="warehouse",
        document={"type": "bigquery", "project": "acme-data"},
    )
    assert any("not enforced for type bigquery" in w for w in conn.warnings)
    done = service.update(
        people["root"],
        "warehouse",
        document={"type": "bigquery", "project": "acme-data2", "access": "read_write"},
    )
    assert any("write switch of their own" in w for w in done.connection.warnings)
    # Stored nothing of them: a read has none.
    assert service.get(people["root"], "warehouse").warnings == []


def test_owner_is_admin_reads_the_owners_role_now(
    people: dict[str, Principal],
) -> None:
    """What a cloud-identity connection's process start asks of its owner."""
    from connections.service import owner_is_admin

    assert owner_is_admin(people["root"].name)
    assert not owner_is_admin(people["adam"].name)
    assert not owner_is_admin("nobody-by-this-name")
