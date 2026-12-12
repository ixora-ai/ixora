"""``/auth`` routes behind agno's AuthMiddleware and the caller middleware.

The principal service is an in-memory stand-in that records what the routes
ask of it; ``tests/integration/test_principals.py`` runs the real service (codes,
passwords, cascades) and the same routes against Postgres.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import AsyncExitStack
from datetime import UTC, datetime, timedelta
from threading import Semaphore
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import anyio
import httpx
import jwt
import pytest
from anyio import to_thread
from agno.db.schemas.service_accounts import ServiceAccount
from agno.os.authz import Authorization
from agno.os.service_accounts import ServiceAccountVerification, VerificationStatus
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth.caller as caller
import config
import auth.router as router_mod
from app.errors import ApiError
from auth import issuer
from auth.principals import (
    Disabled,
    IssuedCode,
    KeyHolder,
    Principal,
    RoleChange,
    SignedIn,
    SignInKeyInfo,
    User,
    get_principal_service,
)
from auth.rate_limit import RateLimiter
from auth.removal import Removal
from auth.roles import TEMPLATES, role_not_found
from auth.scopes import ADMIN_SCOPE
from auth.service_accounts import Owner

NOW = datetime(2026, 9, 23, 14, 0, tzinfo=UTC)
CONNECTION_ID = UUID(int=7)
PASSWORD = "correct horse battery"


def _user(name: str, role: str | None = "member", status: str = "active") -> User:
    return User(name, role, status, NOW, NOW, None, 0, None)  # type: ignore[arg-type]


class FakeService:
    """The principal service, for the caller middleware and the routes."""

    def __init__(self) -> None:
        self.people: dict[str, tuple[UUID, str]] = {}
        self.sessions: dict[str, str] = {}
        self.keys: dict[str, KeyHolder] = {}  # sign-in key -> holder
        self.accounts: dict[str, Owner] = {}
        self.calls: list[tuple[str, Any]] = []

    def person(self, name: str, role: str = "member") -> tuple[str, str]:
        """``name`` with a sign-in key; returns (key, key id)."""
        self.people[name] = (uuid4(), role)
        key_id = uuid4()
        key = f"ixp_{name}_{key_id.hex}"
        self.sessions[str(key_id)] = name
        self.keys[key] = KeyHolder(name, role, key_id)
        return key, str(key_id)

    # The caller middleware's questions
    def session(self, name: str, sid: str) -> tuple[UUID, str | None] | None:
        return self.people.get(name) if self.sessions.get(sid) == name else None

    def get(self, name: str) -> Principal | None:
        return None

    def service_account_owner(self, name: str) -> Owner | None:
        return self.accounts.get(name)

    # The routes'
    def login(self, name: str, password: str, *, client: str, label: str) -> SignedIn:
        self.calls.append(("login", (name, client, label)))
        if name not in self.people or password != PASSWORD:
            raise ApiError(401, "invalid_credentials", "Invalid user name or password")
        return SignedIn(name, self.people[name][1], "ixp_new", uuid4(), NOW)

    def redeem(
        self, code: str, password: str | None, *, client: str, label: str
    ) -> SignedIn:
        self.calls.append(("redeem", (code, password, client, label)))
        if password is None:
            raise ApiError(
                400,
                "password_required",
                "Choose a password",
                name="bob",
                role="member",
                purpose="invite",
            )
        return SignedIn("bob", "member", "ixp_new", uuid4(), None)

    def exchange(self, key: str) -> KeyHolder | None:
        return self.keys.get(key)

    def logout(self, key: str) -> None:
        self.calls.append(("logout", key))
        self.keys.pop(key, None)

    def email_of(self, name: str) -> str | None:
        return None

    def sign_in_key(self, key_id: UUID) -> SignInKeyInfo | None:
        return SignInKeyInfo(key_id, "cli", "bob-thinkpad", "ixp_2mWcAbCd", NOW)

    def login_link(self, principal: Principal) -> IssuedCode:
        return IssuedCode(principal.name, principal.role, "login", "ixc_link", NOW)

    def list_users(self) -> list[User]:
        return [_user("admin", "admin"), _user("bob")]

    def invite(
        self,
        name: str,
        role: str | None,
        *,
        hours: int,
        created_by: UUID | None,
        email: str | None = None,
    ) -> IssuedCode:
        self.calls.append(("invite", (name, role, hours, created_by)))
        if role == "owner":
            raise role_not_found(role)
        return IssuedCode(
            name, role or "member", "invite", "ixc_invite", NOW + timedelta(hours=hours)
        )

    def set_role(self, name: str, role: str) -> RoleChange:
        return RoleChange(_user(name, role), [("deploy-bot", "hash-deploy")])

    def disable(self, name: str) -> Disabled:
        return Disabled(
            _user(name, status="disabled"),
            2,
            [("ci-nightly", "hash-ci")],
            ["dev", "prod-ro"],
            [name, "sa:ci-nightly"],
        )

    def enable(self, name: str) -> User:
        return _user(name)

    def remove(self, name: str, actor: Principal, *, dry_run: bool) -> Removal:
        self.calls.append(("remove", (name, actor.name, dry_run)))
        if name == actor.name:
            raise ApiError(409, "cannot_remove_self", "You cannot remove yourself.")
        return Removal(
            name=name,
            role="member",
            status="active",
            dry_run=dry_run,
            connections=["dev"],
            service_accounts=["ci-nightly"],
            toolkits=["github"],
            agents=["order-status"],
            reassigned_toolkits=[],
            disabled_schedules=1,
            rows={"ai.agno_sessions": 4, "ixora.principals": 1},
            token_hashes=["hash-ci"],
            pools=[(CONNECTION_ID, 2)],
        )

    def reset(
        self, name: str, *, hours: int | None, created_by: UUID | None
    ) -> IssuedCode:
        self.calls.append(("reset", (name, hours)))
        return IssuedCode(name, "member", "reset", "ixc_reset", NOW)


class FakeVerifier:
    def __init__(self) -> None:
        self.invalidated: list[str] = []

    def invalidate(self, token_hash: str) -> None:
        self.invalidated.append(token_hash)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> FakeService:
    fake = FakeService()
    monkeypatch.setattr(caller, "get_principal_service", lambda: fake)
    monkeypatch.setattr(router_mod, "_client_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(router_mod, "_password_failures", RateLimiter(10, 900))
    return fake


@pytest.fixture
def verifier() -> FakeVerifier:
    return FakeVerifier()


@pytest.fixture
def app(
    add_auth: Callable[..., FastAPI], service: FakeService, verifier: FakeVerifier
) -> FastAPI:
    app = FastAPI()
    app.include_router(router_mod.auth_router)
    app.dependency_overrides[get_principal_service] = lambda: service
    add_auth(app)
    app.state.service_account_verifier = verifier
    return app


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    yield TestClient(app)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _signed_in(service: FakeService, name: str, role: str = "member") -> dict[str, str]:
    key, key_id = service.person(name, role)
    return _bearer(issuer.issue(name, role, UUID(key_id)))


def _claims(token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        issuer.signing_keys()[0],
        algorithms=["HS256"],
        audience=issuer.audience(),
    )


# --------------------------------------------------------------------------
# Signing in and out
# --------------------------------------------------------------------------


def test_login_with_a_password(client: TestClient, service: FakeService) -> None:
    service.person("bob")

    response = client.post(
        "/auth/login",
        json={"name": "bob", "password": PASSWORD, "label": "bob-thinkpad"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 900
    assert body["sign_in_key"] == "ixp_new"
    assert body["user"] == {"name": "bob", "role": "member"}
    assert _claims(body["access_token"])["sid"] == body["sign_in_key_id"]
    assert service.calls[-1] == ("login", ("bob", "cli", "bob-thinkpad"))


def test_login_with_a_code_and_the_browser_label_default(
    client: TestClient, service: FakeService
) -> None:
    response = client.post(
        "/auth/login",
        json={"code": "ixc_x", "password": PASSWORD, "client": "browser"},
    )

    assert response.status_code == 200
    assert service.calls[-1] == ("redeem", ("ixc_x", PASSWORD, "browser", "browser"))


def test_a_code_without_a_password_says_what_it_needs(client: TestClient) -> None:
    response = client.post("/auth/login", json={"code": "ixc_x"})

    assert response.status_code == 400
    assert response.json() == {
        "detail": "Choose a password",
        "error_id": "password_required",
        "name": "bob",
        "role": "member",
        "purpose": "invite",
    }


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": "bob"},
        {"name": "bob", "code": "ixc_x", "password": PASSWORD},
        {"code": "ixc_x", "client": "phone"},
        {"code": "ixc_x", "label": ""},
        {"code": "ixc_x", "scopes": ["agent_os:admin"]},
    ],
)
def test_malformed_logins_are_422(client: TestClient, body: dict[str, Any]) -> None:
    response = client.post("/auth/login", json=body)

    assert response.status_code == 422
    assert response.json()["error_id"] == "invalid_request"


@pytest.mark.parametrize(
    "name",
    ["x" * 1_000_000, "x" * 65, "Bob", "local"],
    ids=["1mb", "65-chars", "uppercase", "reserved"],
)
def test_a_name_no_user_can_have_is_refused_before_any_work(
    client: TestClient, service: FakeService, name: str
) -> None:
    """Before the password check, the audit row and the lockout limiter: an
    oversized name reaches none of them, nor the answer."""
    response = client.post("/auth/login", json={"name": name, "password": PASSWORD})

    assert (response.status_code, response.json()["error_id"]) == (
        422,
        "invalid_request",
    )
    assert len(response.content) < 1000
    assert service.calls == []
    assert router_mod._password_failures._requests == {}


def test_ten_failed_passwords_lock_the_name(
    client: TestClient, service: FakeService
) -> None:
    service.person("bob")
    for _ in range(10):
        bad = client.post("/auth/login", json={"name": "bob", "password": "wrong" * 3})
        assert bad.status_code == 401
        assert bad.json()["error_id"] == "invalid_credentials"

    locked = client.post("/auth/login", json={"name": "bob", "password": PASSWORD})

    assert (locked.status_code, locked.json()["error_id"]) == (429, "rate_limited")
    other = client.post("/auth/login", json={"name": "carol", "password": PASSWORD})
    assert other.status_code == 401  # another name is not locked


def test_the_lockout_holds_only_for_the_failing_client(
    app: FastAPI, client: TestClient, service: FakeService
) -> None:
    """Wrong passwords from one address cannot lock the name out elsewhere."""
    service.person("bob")
    for _ in range(10):
        client.post("/auth/login", json={"name": "bob", "password": "wrong" * 3})
    assert (
        client.post("/auth/login", json={"name": "bob", "password": PASSWORD})
    ).status_code == 429

    elsewhere = TestClient(app, client=("203.0.113.7", 50000))
    response = elsewhere.post("/auth/login", json={"name": "bob", "password": PASSWORD})

    assert response.status_code == 200


CHECKS = router_mod.PASSWORD_CHECKS


@pytest.fixture(autouse=True)
def _no_checks_running(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Each test starts with every password check slot free, and leaves them so."""
    monkeypatch.setattr(router_mod, "_checks_in_flight", Counter())
    monkeypatch.setattr(router_mod, "_checks_waiting", [])
    yield
    assert (router_mod._checks_in_flight, router_mod._checks_waiting) == ({}, [])


def _from(app: FastAPI, ip: str) -> httpx.AsyncClient:
    """A client on the test's event loop whose requests come from ``ip``."""
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app, client=(ip, 50000)),
        base_url="http://testserver",
    )


async def _sign_in(
    app: FastAPI, ip: str, name: str, into: list[httpx.Response]
) -> None:
    async with _from(app, ip) as http:
        into.append(
            await http.post("/auth/login", json={"name": name, "password": PASSWORD})
        )


class _HeldChecks:
    """``name``'s password checks (``service.login``) each hold their worker
    thread until :meth:`let_go` lets them finish."""

    def __init__(
        self, service: FakeService, monkeypatch: pytest.MonkeyPatch, name: str
    ) -> None:
        self._started, self._gate = Semaphore(0), Semaphore(0)
        login = service.login

        def held(who: str, *args: Any, **kwargs: Any) -> SignedIn:
            if who == name:
                self._started.release()
                assert self._gate.acquire(timeout=10)
            return login(who, *args, **kwargs)

        monkeypatch.setattr(service, "login", held)

    async def running(self, n: int) -> None:
        """Return once ``n`` held checks have started."""
        with anyio.fail_after(5):
            for _ in range(n):
                while not self._started.acquire(blocking=False):
                    await anyio.sleep(0.01)

    def let_go(self, n: int) -> None:
        self._gate.release(n)


async def _until(condition: Callable[[], bool]) -> None:
    """Return once ``condition()`` holds; a loaded runner can take a while."""
    with anyio.fail_after(10):
        while not condition():
            await anyio.sleep(0.01)


def _bob_waits() -> bool:
    return any(t.ip == "203.0.113.9" for t in router_mod._checks_waiting)


async def test_sign_ins_waiting_for_a_check_leave_the_worker_threads_free(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sign-in that waits for a password check holds no thread of the pool
    every sync route shares, so a flood of them stalls no other route."""
    service.person("mallory")
    key, _ = service.person("bob")
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_WAIT", 10.0)
    held = _HeldChecks(service, monkeypatch, "mallory")
    threads = to_thread.current_default_thread_limiter()
    threads.total_tokens = CHECKS + 2  # one per running check, two to spare
    flood: list[httpx.Response] = []
    refreshed = None

    async with anyio.create_task_group() as tasks:
        for i in range(CHECKS + 8):
            tasks.start_soon(_sign_in, app, f"198.51.100.{i}", "mallory", flood)
        await held.running(CHECKS)
        await _until(lambda: len(router_mod._checks_waiting) == 8)
        # Under the 10 s after which the held checks give up and free their
        # threads anyway, so a refresh stuck behind them still fails.
        with anyio.move_on_after(8):
            async with _from(app, "203.0.113.9") as http:
                refreshed = await http.post("/auth/token", headers=_bearer(key))
        held.let_go(CHECKS + 8)

    assert refreshed is not None and refreshed.status_code == 200
    assert [r.status_code for r in flood] == [200] * (CHECKS + 8)


async def test_one_address_cannot_keep_the_checks_from_another(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sign-ins from one address fill every slot and queue up first, yet the
    next slot that frees goes to a sign-in from another address."""
    service.person("mallory")
    service.person("bob")
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_WAIT", 10.0)
    held = _HeldChecks(service, monkeypatch, "mallory")
    flood: list[httpx.Response] = []
    bob: list[httpx.Response] = []

    async with anyio.create_task_group() as tasks:
        for _ in range(CHECKS + 6):
            tasks.start_soon(_sign_in, app, "198.51.100.1", "mallory", flood)
        await held.running(CHECKS)
        await _until(lambda: len(router_mod._checks_waiting) == 6)
        tasks.start_soon(_sign_in, app, "203.0.113.9", "bob", bob)
        await _until(_bob_waits)  # bob waits behind them
        held.let_go(1)  # one of mallory's checks ends
        # Under the 10 s after which the held checks give up and free every
        # slot, so a bob kept waiting cannot get one that way and pass.
        with anyio.move_on_after(8):
            while not bob:
                await anyio.sleep(0.01)
        before_the_flood = list(bob)
        held.let_go(CHECKS + 6)

    assert [r.status_code for r in before_the_flood] == [200]
    assert [r.status_code for r in flood] == [200] * (CHECKS + 6)


async def test_as_many_addresses_as_slots_cannot_keep_the_checks_from_another(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four addresses each run one check and have one more waiting. The slot
    one of them frees goes to bob, from a fifth address, not back to it."""
    service.person("mallory")
    service.person("bob")
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_WAIT", 10.0)
    held = _HeldChecks(service, monkeypatch, "mallory")
    flood: list[httpx.Response] = []
    bob: list[httpx.Response] = []

    async with anyio.create_task_group() as tasks:
        for i in range(CHECKS):
            tasks.start_soon(_sign_in, app, f"198.51.100.{i}", "mallory", flood)
        await held.running(CHECKS)
        for i in range(CHECKS):  # one more each, waiting
            tasks.start_soon(_sign_in, app, f"198.51.100.{i}", "mallory", flood)
        await _until(lambda: len(router_mod._checks_waiting) == CHECKS)
        tasks.start_soon(_sign_in, app, "203.0.113.9", "bob", bob)
        await _until(_bob_waits)
        held.let_go(1)  # one of mallory's checks ends
        # Under the 10 s after which the held checks give up and free every
        # slot, so a bob kept waiting cannot get one that way and pass.
        with anyio.move_on_after(8):
            while not bob:
                await anyio.sleep(0.01)
        before_the_flood = list(bob)
        held.let_go(2 * CHECKS)

    assert [r.status_code for r in before_the_flood] == [200]


async def test_sign_ins_from_one_address_use_every_check_and_wait_their_turn(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Many people can share one address (a NAT, a proxy without
    FORWARDED_ALLOW_IPS, Docker Desktop, rootless Podman). While nobody else
    waits, their sign-ins run on every slot, and the rest wait for one rather
    than getting 429: neither client retries a 429."""
    service.person("bob")
    held = _HeldChecks(service, monkeypatch, "bob")
    signed: list[httpx.Response] = []

    async with anyio.create_task_group() as tasks:
        for _ in range(2 * CHECKS):
            tasks.start_soon(_sign_in, app, "10.89.0.1", "bob", signed)
        await held.running(CHECKS)
        held.let_go(2 * CHECKS)

    assert [r.status_code for r in signed] == [200] * (2 * CHECKS)


async def test_a_sign_in_that_finds_no_check_free_in_time_gets_429(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    service.person("mallory")
    service.person("bob")
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_WAIT", 0.05)
    held = _HeldChecks(service, monkeypatch, "mallory")
    busy: list[httpx.Response] = []
    refused: list[httpx.Response] = []

    async with anyio.create_task_group() as tasks:
        for i in range(CHECKS):
            tasks.start_soon(_sign_in, app, f"198.51.100.{i}", "mallory", busy)
        await held.running(CHECKS)
        await _sign_in(app, "203.0.113.9", "bob", refused)
        held.let_go(CHECKS)

    [response] = refused
    assert (response.status_code, response.json()["error_id"]) == (429, "rate_limited")
    assert response.headers["Retry-After"] == "1"
    assert "bob" not in [args[0] for _, args in service.calls]  # never checked


async def test_a_sign_in_past_a_full_queue_gets_429_at_once(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The waiting sign-ins are capped, so a flood cannot grow the list each
    freed slot searches on the event loop: one more is refused at once,
    without waiting, and the ones queued still get their turn."""
    service.person("mallory")
    service.person("bob")
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_QUEUE", 3)
    held = _HeldChecks(service, monkeypatch, "mallory")
    flood: list[httpx.Response] = []
    refused: list[httpx.Response] = []

    async with anyio.create_task_group() as tasks:
        for i in range(CHECKS + 3):
            tasks.start_soon(_sign_in, app, f"198.51.100.{i}", "mallory", flood)
        await held.running(CHECKS)
        with anyio.fail_after(5):
            while len(router_mod._checks_waiting) < 3:
                await anyio.sleep(0.01)
        started = anyio.current_time()
        await _sign_in(app, "203.0.113.9", "bob", refused)
        waited = anyio.current_time() - started
        held.let_go(CHECKS + 3)

    [response] = refused
    assert (response.status_code, response.json()["error_id"]) == (429, "rate_limited")
    assert response.headers["Retry-After"] == "1"
    assert waited < 1  # not the 15 s wait
    assert [r.status_code for r in flood] == [200] * (CHECKS + 3)


async def test_a_sign_in_cut_short_gives_back_its_place() -> None:
    """Cancelled while it waits (a shutdown, say) or while its check runs, a
    sign-in leaves no waiter and no busy slot behind."""
    async with AsyncExitStack() as running:
        for i in range(CHECKS):
            await running.enter_async_context(
                router_mod._password_check(f"198.51.100.{i}")
            )
        with anyio.move_on_after(0.05):
            async with router_mod._password_check("203.0.113.9"):
                pytest.fail("no check was free")
        assert router_mod._checks_waiting == []
    with anyio.CancelScope() as scope:
        async with router_mod._password_check("203.0.113.9"):
            scope.cancel()
            await anyio.sleep(1)


async def test_redeeming_a_code_with_a_password_takes_a_check_slot(
    app: FastAPI, service: FakeService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invite or reset code hashes the new password, so it waits for a
    password check slot like a password sign-in (F27)."""
    monkeypatch.setattr(router_mod, "_PASSWORD_CHECK_QUEUE", 0)
    async with AsyncExitStack() as running:
        for i in range(CHECKS):
            await running.enter_async_context(
                router_mod._password_check(f"198.51.100.{i}")
            )
        async with _from(app, "203.0.113.9") as http:
            response = await http.post(
                "/auth/login", json={"code": "ixc_x", "password": PASSWORD}
            )

    assert (response.status_code, response.json()["error_id"]) == (429, "rate_limited")
    assert "redeem" not in [call for call, _ in service.calls]


def test_a_label_with_a_control_character_is_refused(
    client: TestClient, service: FakeService
) -> None:
    """A NUL would fail the key's insert after the hash and leave the code
    reusable (F27)."""
    response = client.post(
        "/auth/login",
        json={"code": "ixc_x", "password": PASSWORD, "label": "laptop\u0000"},
    )

    assert response.status_code == 422
    assert "redeem" not in [call for call, _ in service.calls]


def test_a_reset_code_evicts_the_service_accounts_it_revoked(
    client: TestClient,
    service: FakeService,
    verifier: FakeVerifier,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    signed = SignedIn("bob", "member", "ixp_new", uuid4(), None, [("ci", "hash-ci")])
    monkeypatch.setattr(service, "redeem", lambda *a, **k: signed)

    response = client.post("/auth/login", json={"code": "ixc_x", "password": PASSWORD})

    assert response.status_code == 200
    assert verifier.invalidated == ["hash-ci"]


def test_public_routes_are_rate_limited_per_client(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(router_mod, "_client_limiter", RateLimiter(2, 60))

    codes = [client.post("/auth/logout").status_code for _ in range(3)]

    assert codes == [204, 204, 429]


def test_token_exchanges_a_sign_in_key(
    client: TestClient, service: FakeService
) -> None:
    key, key_id = service.person("bob")

    response = client.post("/auth/token", headers=_bearer(key))

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "user"}
    claims = _claims(body["access_token"])
    assert (claims["sub"], claims["role"], claims["sid"]) == ("bob", "member", key_id)
    # The access token works on the next call.
    me = client.get("/auth/me", headers=_bearer(body["access_token"]))
    assert me.json()["name"] == "bob"


@pytest.mark.parametrize("headers", [{}, _bearer("ixp_unknown"), _bearer("x")])
def test_token_refuses_anything_else(
    client: TestClient, headers: dict[str, str]
) -> None:
    response = client.post("/auth/token", headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (
        401,
        "invalid_credentials",
    )


def test_logout_revokes_the_key_and_is_idempotent(
    client: TestClient, service: FakeService
) -> None:
    key, _ = service.person("bob")

    assert client.post("/auth/logout", headers=_bearer(key)).status_code == 204
    assert client.post("/auth/logout", headers=_bearer(key)).status_code == 204
    assert client.post("/auth/token", headers=_bearer(key)).status_code == 401


# --------------------------------------------------------------------------
# Any caller
# --------------------------------------------------------------------------


def test_me_for_a_person(client: TestClient, service: FakeService) -> None:
    key, key_id = service.person("bob")
    headers = _bearer(issuer.issue("bob", "member", UUID(key_id)))

    body = client.get("/auth/me", headers=headers).json()

    assert body == {
        "user_id": "bob",
        "name": "bob",
        "kind": "user",
        "role": "member",
        "scopes": TEMPLATES["member"].scopes,  # the role's, not the token's (none)
        "service_account": None,
        "sign_in_key": {
            "id": key_id,
            "kind": "cli",
            "label": "bob-thinkpad",
            "prefix": "ixp_2mWcAbCd",
            "expires_at": "2026-09-23T14:00:00Z",
        },
        "email": None,
    }


def test_me_for_a_service_account(
    add_auth: Callable[..., FastAPI], service: FakeService, roles: Authorization
) -> None:
    roles.set_role_scopes("role:runner", ["agents:run", "sessions:read"], name="runner")
    owner_id, _ = service.people.setdefault("bob", (uuid4(), "member"))
    # The account's expiry is checked against the real clock, so it must lie
    # ahead of it (not of NOW).
    expires = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    account = ServiceAccount(
        id="sa-1",
        name="ci-nightly",
        token_hash="h",
        token_prefix="agno_pat_5vNq3Xk",
        scopes=["agents:run", "sessions:read"],
        user_id="bob",
    )
    service.accounts["ci-nightly"] = Owner(
        "sa-1",
        int(expires.timestamp()),
        owner_id,
        "bob",
        "member",
        None,
        "runner",
        account.scopes,
    )

    class Verifier:
        async def verify(
            self, token: str, client_key: str | None = None
        ) -> ServiceAccountVerification:
            return ServiceAccountVerification(VerificationStatus.OK, account)

    app = FastAPI()
    app.include_router(router_mod.auth_router)
    app.dependency_overrides[get_principal_service] = lambda: service
    add_auth(app, verifier=Verifier())

    body = TestClient(app).get("/auth/me", headers=_bearer("agno_pat_5vNq3Xk")).json()

    assert body == {
        "user_id": "sa:ci-nightly",
        "name": "bob",
        "kind": "service_account",
        "role": "member",
        "scopes": ["agents:run", "sessions:read"],
        "service_account": {
            "id": "sa-1",
            "name": "ci-nightly",
            "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "role": "runner",  # its own; "role" above is its owner's
        },
        "sign_in_key": None,
        "email": None,
    }


def test_me_for_the_scheduler(app: FastAPI, client: TestClient) -> None:
    app.state.internal_service_token = "internal"

    body = client.get("/auth/me", headers=_bearer("internal")).json()

    assert (body["user_id"], body["name"], body["kind"]) == (
        "__scheduler__",
        "__scheduler__",
        "scheduler",
    )


def test_me_in_none_mode_is_the_local_admin(
    monkeypatch: pytest.MonkeyPatch, service: FakeService
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    config.reload()  # the service fixture already read the settings
    app = FastAPI()
    app.include_router(router_mod.auth_router)
    app.add_middleware(caller.CallerMiddleware)

    body = TestClient(app, base_url="http://localhost").get("/auth/me").json()

    assert body["user_id"] == "local"
    assert (body["kind"], body["role"], body["scopes"]) == (
        "user",
        "admin",
        [ADMIN_SCOPE],
    )
    assert body["sign_in_key"] is None


def test_scopes_mark_what_the_caller_holds(
    client: TestClient, service: FakeService
) -> None:
    rows = client.get("/auth/scopes", headers=_signed_in(service, "bob")).json()

    agents = next(r for r in rows["resources"] if r["resource"] == "agents")
    assert agents["actions"]["run"] == {
        "scope": "agents:run",
        "privileged": False,
        "reserved": False,
        "held": True,
    }
    assert agents["actions"]["write"]["held"] is False
    users = next(r for r in rows["resources"] if r["resource"] == "users")
    assert users["actions"]["write"]["reserved"] is True


def test_login_links_are_for_people(client: TestClient, service: FakeService) -> None:
    response = client.post("/auth/login-links", headers=_signed_in(service, "bob"))

    assert response.status_code == 201
    assert response.json() == {"code": "ixc_link", "expires_at": "2026-09-23T14:00:00Z"}


# --------------------------------------------------------------------------
# Users
# --------------------------------------------------------------------------


def test_members_cannot_manage_users(client: TestClient, service: FakeService) -> None:
    headers = _signed_in(service, "bob")

    listed = client.get("/auth/users", headers=headers)
    invited = client.post(
        "/auth/users", json={"name": "carol", "role": "member"}, headers=headers
    )

    assert listed.status_code == 403
    assert listed.json()["detail"] == (
        "Insufficient permissions. Required scope(s): users:read"
    )
    assert invited.status_code == 403


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/auth/users", {"name": "carol"}),
        ("PATCH", "/auth/users/bob", {"role": "member"}),
        ("POST", "/auth/users/bob:disable", None),
        ("POST", "/auth/users/bob:enable", None),
        ("POST", "/auth/users/bob:reset", None),
        ("DELETE", "/auth/users/bob", None),
    ],
)
def test_an_admin_service_account_cannot_manage_users(
    add_auth: Callable[..., FastAPI],
    service: FakeService,
    method: str,
    path: str,
    body: dict[str, Any] | None,
) -> None:
    """An admin-role account holds agent_os:admin, and so every user scope;
    only a person changes people."""
    owner_id, _ = service.people.setdefault("admin", (uuid4(), "admin"))
    account = ServiceAccount(
        id="sa-ops",
        name="ops",
        token_hash="h",
        token_prefix="agno_pat_ops",
        scopes=[ADMIN_SCOPE],
        user_id="admin",
    )
    service.accounts["ops"] = Owner(
        "sa-ops", None, owner_id, "admin", "admin", None, "admin", [ADMIN_SCOPE]
    )

    class Verifier:
        async def verify(
            self, token: str, client_key: str | None = None
        ) -> ServiceAccountVerification:
            return ServiceAccountVerification(VerificationStatus.OK, account)

    app = FastAPI()
    app.include_router(router_mod.auth_router)
    app.dependency_overrides[get_principal_service] = lambda: service
    add_auth(app, verifier=Verifier())

    response = TestClient(app).request(
        method, path, json=body, headers=_bearer("agno_pat_ops")
    )

    assert (response.status_code, response.json()["error_id"]) == (
        403,
        "people_only",
    )
    assert response.json()["detail"] == "Only people manage users"
    assert service.calls == []


def test_list_users(client: TestClient, service: FakeService) -> None:
    body = client.get(
        "/auth/users", headers=_signed_in(service, "admin", "admin")
    ).json()

    assert [u["name"] for u in body] == ["admin", "bob"]
    assert set(body[0]) == {
        "name",
        "role",
        "status",
        "created_at",
        "activated_at",
        "last_sign_in_at",
        "service_accounts",
        "invited_by",
        "email",
        "control_plane_allowed",
        "control_plane_seen_at",
    }


def test_invite_returns_the_code_once(client: TestClient, service: FakeService) -> None:
    headers = _signed_in(service, "admin", "admin")

    response = client.post(
        "/auth/users",
        json={"name": "bob", "role": "member", "expires_in_hours": 24},
        headers=headers,
    )

    assert response.status_code == 201
    assert response.json() == {
        "name": "bob",
        "role": "member",
        "status": "invited",
        "code": "ixc_invite",
        "expires_at": "2026-09-24T14:00:00Z",
    }
    assert service.calls[-1] == (
        "invite",
        ("bob", "member", 24, service.people["admin"][0]),
    )


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Bob", "role": "member"},
        {"name": "local", "role": "member"},
        {"name": "bob", "role": 7},
        {"name": "bob", "role": "member", "expires_in_hours": 721},
    ],
)
def test_invalid_invites_are_422(
    client: TestClient, service: FakeService, body: dict[str, Any]
) -> None:
    headers = _signed_in(service, "admin", "admin")

    response = client.post("/auth/users", json=body, headers=headers)

    assert (response.status_code, response.json()["error_id"]) == (
        422,
        "invalid_request",
    )


def test_an_invite_takes_any_role_or_the_default(
    client: TestClient, service: FakeService
) -> None:
    headers = _signed_in(service, "admin", "admin")

    default = client.post("/auth/users", json={"name": "devuser"}, headers=headers)
    unknown = client.post(
        "/auth/users", json={"name": "ops", "role": "owner"}, headers=headers
    )

    assert (default.status_code, default.json()["role"]) == (201, "member")
    assert service.calls[-2][1][:2] == ("devuser", None)  # the service picks
    assert (unknown.status_code, unknown.json()["error_id"]) == (404, "role_not_found")


def test_a_role_change_names_and_evicts_the_resynced_accounts(
    client: TestClient, service: FakeService, verifier: FakeVerifier
) -> None:
    headers = _signed_in(service, "admin", "admin")

    response = client.patch("/auth/users/carol", json={"role": "ops"}, headers=headers)

    assert response.status_code == 200
    assert response.json()["resynced_service_accounts"] == ["deploy-bot"]
    assert "revoked_service_accounts" not in response.json()
    assert response.json()["user"]["role"] == "ops"
    assert verifier.invalidated == ["hash-deploy"]


def test_disable_reports_every_cascade(
    client: TestClient, service: FakeService, verifier: FakeVerifier
) -> None:
    headers = _signed_in(service, "admin", "admin")

    response = client.post("/auth/users/bob:disable", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["user"]["status"] == "disabled"
    assert {k: v for k, v in body.items() if k != "user"} == {
        "revoked_sign_in_keys": 2,
        "revoked_service_accounts": ["ci-nightly"],
        "connections": ["dev", "prod-ro"],
        "schedule_owners": ["bob", "sa:ci-nightly"],
    }
    assert verifier.invalidated == ["hash-ci"]


def test_enable_and_reset(client: TestClient, service: FakeService) -> None:
    headers = _signed_in(service, "admin", "admin")

    enabled = client.post("/auth/users/bob:enable", headers=headers)
    default = client.post("/auth/users/bob:reset", headers=headers)
    chosen = client.post(
        "/auth/users/bob:reset", json={"expires_in_hours": 2}, headers=headers
    )

    assert enabled.json() == {"user": enabled.json()["user"]}
    assert enabled.json()["user"]["status"] == "active"
    assert default.status_code == 201
    assert default.json() == {
        "name": "bob",
        "purpose": "reset",
        "code": "ixc_reset",
        "expires_at": "2026-09-23T14:00:00Z",
    }
    assert service.calls[-2:] == [("reset", ("bob", None)), ("reset", ("bob", 2))]
    assert chosen.status_code == 201


@pytest.fixture
def retired(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []
    monkeypatch.setattr(
        router_mod,
        "get_connections_service",
        lambda: SimpleNamespace(retire=lambda *args: calls.append(args)),
    )
    monkeypatch.setattr(
        router_mod, "clear_skills_cache", lambda: calls.append("skills")
    )
    return calls


def test_members_cannot_remove_users(client: TestClient, service: FakeService) -> None:
    response = client.delete("/auth/users/carol", headers=_signed_in(service, "bob"))

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "Insufficient permissions. Required scope(s): users:delete"
    )
    assert not [c for c in service.calls if c[0] == "remove"]


def test_a_dry_run_reports_and_evicts_nothing(
    client: TestClient,
    service: FakeService,
    verifier: FakeVerifier,
    retired: list[Any],
) -> None:
    response = client.delete(
        "/auth/users/bob?dry_run=true", headers=_signed_in(service, "admin", "admin")
    )

    assert response.status_code == 200
    assert response.json() == {
        "name": "bob",
        "role": "member",
        "status": "active",
        "dry_run": True,
        "connections": ["dev"],
        "service_accounts": ["ci-nightly"],
        "toolkits": ["github"],
        "agents": ["order-status"],
        "reassigned_toolkits": [],
        "disabled_schedules": 1,
        "rows": {"ai.agno_sessions": 4, "ixora.principals": 1},
        "sources_forgotten": [],
    }
    assert service.calls[-1] == ("remove", ("bob", "admin", True))
    assert verifier.invalidated == [] and retired == []


def test_removal_evicts_tokens_pools_and_skills(
    client: TestClient,
    service: FakeService,
    verifier: FakeVerifier,
    retired: list[Any],
) -> None:
    response = client.delete(
        "/auth/users/bob", headers=_signed_in(service, "admin", "admin")
    )

    assert response.status_code == 200
    assert response.json()["dry_run"] is False
    assert service.calls[-1] == ("remove", ("bob", "admin", False))
    assert verifier.invalidated == ["hash-ci"]
    assert retired == [(CONNECTION_ID, 2), "skills"]


def test_a_refused_removal_says_why(client: TestClient, service: FakeService) -> None:
    response = client.delete(
        "/auth/users/admin", headers=_signed_in(service, "admin", "admin")
    )

    assert response.status_code == 409
    assert response.json()["error_id"] == "cannot_remove_self"
