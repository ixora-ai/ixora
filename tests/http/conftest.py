"""HTTP-tier fixtures.

``build_app`` spins up a minimal FastAPI app per test with ixora's real
``CallerMiddleware`` mounted (the ``local`` admin under ``IXORA_AUTH=none``).

For token mode, ``signing_keys`` points the vault at a throwaway key file so
:mod:`auth.issuer` can sign access JWTs, and ``add_auth`` stacks agno's
``AuthMiddleware`` in front of the caller middleware, configured exactly as
``app.factory`` configures it. The principal store is whatever the test puts
behind ``auth.caller.get_principal_service``.

``callers`` does both for a test that calls routes as a given
:class:`~auth.principals.Principal`: it wraps the app in token-mode auth and
issues the credential that the caller middleware resolves to exactly that
principal (an access JWT, a service-account token, or the scheduler's
internal token).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, SCHEDULE_OWNER_HEADER
from agno.db.schemas.service_accounts import (
    SERVICE_ACCOUNT_PRINCIPAL_PREFIX,
    ServiceAccount,
)
from agno.os.middleware.jwt import AuthMiddleware, build_jwt_middleware_kwargs
from agno.os.service_accounts import ServiceAccountVerification, VerificationStatus
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from auth.principals import SCHEDULER_PRINCIPAL, Principal, Role
from auth.scopes import ADMIN_SCOPE
from auth.service_accounts import Owner

# agno's internal (scheduler) token, as AgentOS puts it on ``app.state``.
INTERNAL_TOKEN = "internal-service-token"


class FakeStore:
    """What the caller middleware asks the principal service."""

    def __init__(self) -> None:
        self.people: dict[str, tuple[UUID, Role]] = {}
        self.sessions: dict[str, str] = {}  # usable sign-in key id -> name
        self.accounts: dict[str, Owner] = {}
        self.disabled: set[str] = set()
        self.taken: set[str] = set()
        self.error: Exception | None = None
        # (action, target, credential_id) of each auth audit row recorded.
        self.events: list[tuple[str, str | None, str | None]] = []

    def person(self, name: str, role: Role = "member") -> str:
        """Add ``name`` with one usable sign-in key; returns its id."""
        self.people[name] = (uuid4(), role)
        sid = str(uuid4())
        self.sessions[sid] = name
        return sid

    def session(self, name: str, sid: str) -> tuple[UUID, Role] | None:
        if self.error:
            raise self.error
        if self.sessions.get(sid) != name or name in self.disabled:
            return None
        return self.people.get(name)

    def get(self, name: str) -> Principal | None:
        if name not in self.people or name in self.disabled:
            return None
        pid, role = self.people[name]
        return Principal(pid, name, role, is_admin=role == "admin")

    def service_account_owner(self, name: str) -> Owner | None:
        if self.error:
            raise self.error
        return self.accounts.get(name)

    def service_account_name_taken(self, name: str, owner_name: str) -> bool:
        if self.error:
            raise self.error
        return name in self.taken

    def record_event(
        self,
        action: str,
        *,
        target: str | None = None,
        credential_id: str | None = None,
    ) -> None:
        self.events.append((action, target, credential_id))


class FakeVerifier:
    """agno's service-account verifier over a dict of tokens."""

    def __init__(self) -> None:
        self.tokens: dict[str, ServiceAccount] = {}

    async def verify(
        self, token: str, client_key: str | None = None
    ) -> ServiceAccountVerification:
        account = self.tokens.get(token)
        status = VerificationStatus.OK if account else VerificationStatus.INVALID
        return ServiceAccountVerification(status=status, account=account)

    def invalidate(self, token_hash: str) -> None:
        pass


def _default_routes(app: FastAPI) -> None:
    @app.get("/health")
    def _health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/protected")
    def _protected(request: Request) -> dict[str, Any]:
        return {
            "user_id": getattr(request.state, "user_id", None),
            "scopes": getattr(request.state, "scopes", []),
            "authenticated": getattr(request.state, "authenticated", False),
        }


@pytest.fixture
def build_app() -> Callable[..., FastAPI]:
    """Return a factory that mounts the caller middleware on a fresh FastAPI app.

    Pass ``extra_routes`` to add custom endpoints.
    """

    def _factory(extra_routes: Callable[[FastAPI], None] | None = None) -> FastAPI:
        from auth.caller import CallerMiddleware

        app = FastAPI()
        _default_routes(app)
        if extra_routes is not None:
            extra_routes(app)
        app.add_middleware(CallerMiddleware)
        return app

    return _factory


@pytest.fixture
def signing_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fresh vault key file, so ``auth.issuer`` signs with a test key."""
    from auth import issuer
    from vault.keyring import create_key_file

    key_file = tmp_path / "vault.key"
    create_key_file(key_file)
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(key_file))
    issuer.signing_keys.cache_clear()
    yield
    issuer.signing_keys.cache_clear()


def _add_auth(app: FastAPI, *, verifier: Any = None) -> FastAPI:
    from app.factory import authorization
    from auth.caller import CallerMiddleware
    from auth.scopes import AGNO_PUBLIC_PATHS, PUBLIC_PATHS

    if verifier is not None:
        app.state.service_account_verifier = verifier
    app.add_middleware(CallerMiddleware)
    app.add_middleware(
        AuthMiddleware,
        # AgentOS adds the top-level ``user_isolation`` flag itself; a
        # hand-built middleware must pass it.
        user_isolation=True,
        **build_jwt_middleware_kwargs(
            authorization().authorization_config(),
            authorization=True,
            service_account_verifier=verifier,
            excluded_route_paths=[*AGNO_PUBLIC_PATHS, *PUBLIC_PATHS],
        ),
    )
    return app


@pytest.fixture
def add_auth(signing_keys: None) -> Callable[..., FastAPI]:
    """``add_auth(app, verifier=None)``: ixora's caller middleware inside agno's
    AuthMiddleware, as ``app.factory`` configures them in token mode.

    ``verifier`` stands in for agno's service-account verifier (on
    ``app.state``, where AgentOS puts it).
    """
    return _add_auth


@dataclass
class Callers:
    """Calls routes as a principal, authenticated as in token mode."""

    store: FakeStore
    verifier: FakeVerifier

    def app(self, app: FastAPI) -> FastAPI:
        """``app`` behind agno's ``AuthMiddleware`` and the caller middleware."""
        app.state.internal_service_token = INTERNAL_TOKEN
        return _add_auth(app, verifier=self.verifier)

    def client(
        self, app: FastAPI, principal: Principal, scopes: list[str] | None = None
    ) -> TestClient:
        """A client for ``app`` that calls as ``principal`` (see :meth:`headers`)."""
        return TestClient(self.app(app), headers=self.headers(principal, scopes))

    def headers(
        self, principal: Principal, scopes: list[str] | None = None
    ) -> dict[str, str]:
        """The credential the caller middleware resolves to exactly
        ``principal``:

        - a person: an access JWT for their role, whose ``sid`` is
          ``principal.credential_id``;
        - ``via="sa:<name>"``: a service-account token holding ``scopes``,
          whose account id is ``principal.credential_id``;
        - ``via="__scheduler__"``: agno's internal token, naming the person as
          the schedule's owner (none for ``SCHEDULER_PRINCIPAL``).
        """
        from auth import issuer

        if principal == SCHEDULER_PRINCIPAL:
            return {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
        self.store.people[principal.name] = (principal.id, principal.role)
        if principal.via == INTERNAL_SCHEDULER_USER_ID:
            assert not principal.is_admin and principal.credential_id is None
            return {
                "Authorization": f"Bearer {INTERNAL_TOKEN}",
                SCHEDULE_OWNER_HEADER: quote(principal.name),
            }
        sid = principal.credential_id
        assert sid is not None, "give the principal a credential_id"
        if principal.via is None:
            assert principal.is_admin == (principal.role == "admin")
            self.store.sessions[sid] = principal.name
            token = issuer.issue(principal.name, principal.role, UUID(sid))
            return {"Authorization": f"Bearer {token}"}
        name = principal.via.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
        assert scopes is not None, "give a service account its scopes"
        assert principal.is_admin == (ADMIN_SCOPE in scopes)
        token = f"agno_pat_{name}{'x' * 20}"
        self.verifier.tokens[token] = ServiceAccount(
            id=sid,
            name=name,
            token_hash=f"hash-{name}",
            token_prefix=token[:16],
            scopes=scopes,
            user_id=principal.name,
        )
        self.store.accounts[name] = Owner(
            sid, None, principal.id, principal.name, principal.role, None
        )
        return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def build(
    signing_keys: None, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., FastAPI]:
    """``build(agents=(), **kwargs)``: the app ``app.factory.create_agent_os``
    builds in token mode, with ixora's routes and middleware inside agno's,
    exactly as ``app.main`` builds it (``kwargs`` go to ``create_agent_os``).

    It has the given code agents and no other components, over an in-memory
    database: routes do not depend on either.
    """
    from agno.db.in_memory import InMemoryDb
    from agno.registry import Registry

    import app.factory as factory
    from app.cors import add_cors
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.models_router import install_models_routes
    from app.packs import Deployment
    from auth.caller import CallerMiddleware
    from runtime.guard import RunGuardMiddleware

    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    monkeypatch.setattr(factory, "create_registry", Registry)
    monkeypatch.setattr(factory, "get_postgres_db", InMemoryDb)

    def _build(agents: Sequence[Any] = (), **kwargs: object) -> FastAPI:
        deployment = Deployment(list(agents), [], [], [], {}, [])
        monkeypatch.setattr(factory, "load_deployment", lambda path: deployment)
        base = factory.ixora_base_app()
        base.add_middleware(RunGuardMiddleware)
        base.add_middleware(DefinitionGuardMiddleware)
        base.add_middleware(CallerMiddleware)
        add_cors(base, ["http://localhost:13000"])
        agent_os, _ = factory.create_agent_os(
            name="routes", deployment_config_path=None, base_app=base, **kwargs
        )
        app = agent_os.get_app()
        install_models_routes(app, agent_os)
        return app

    return _build


@pytest.fixture
def callers(signing_keys: None, monkeypatch: pytest.MonkeyPatch) -> Callers:
    """Call routes as a principal through agno's real ``AuthMiddleware`` and
    ixora's caller middleware, against an in-memory principal store."""
    import auth.caller

    found = Callers(FakeStore(), FakeVerifier())
    monkeypatch.setattr(auth.caller, "get_principal_service", lambda: found.store)
    return found
