"""HTTP-tier fixtures.

``build_app`` spins up a minimal FastAPI app per test with ixora's real
``CallerMiddleware`` mounted (the ``local`` admin under ``IXORA_AUTH=none``).

For token mode, ``signing_keys`` points the vault at a throwaway key file so
:mod:`auth.issuer` can sign access JWTs, ``roles`` puts agno's role store (with
the shipped roles) on a throwaway SQLite database, and ``add_auth`` stacks
agno's ``AuthMiddleware`` in front of the caller middleware, configured exactly
as ``app.factory`` configures it. The principal store is whatever the test puts
behind ``auth.caller.get_principal_service``.

``callers`` does both for a test that calls routes as a given
:class:`~auth.principals.Principal`: it wraps the app in token-mode auth and
issues the credential that the caller middleware resolves to exactly that
principal (an access JWT, a service-account token, or the scheduler's
internal token). On an app ``build`` made with ``scheduler=True``,
``callers.scheduled`` sends what agno 3.3.3's scheduler sends instead: the
scheduler token of the scheduler's service account.
"""

from __future__ import annotations

import json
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
from agno.db.sqlite import SqliteDb
from agno.os.authz import Authorization
from agno.os.middleware.jwt import AuthMiddleware, build_jwt_middleware_kwargs
from agno.os.scopes import get_default_scope_mappings
from agno.os.service_accounts import ServiceAccountVerification, VerificationStatus
from agno.run.authorization import AUTHORIZATION_HEADER
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from auth.principals import SCHEDULER_PRINCIPAL, Principal
from auth.roles import TEMPLATES, role_slug
from auth.scopes import ADMIN_SCOPE
from auth.service_accounts import Owner

# agno's internal (scheduler) token, as AgentOS puts it on ``app.state``.
INTERNAL_TOKEN = "internal-service-token"


class FakeStore:
    """What the caller middleware asks the principal service. With ``roles``
    (agno's role store), each person's role is written there too, as the real
    service does."""

    def __init__(self, roles: Authorization | None = None) -> None:
        self.roles = roles
        self.people: dict[str, tuple[UUID, str]] = {}
        self.sessions: dict[str, str] = {}  # usable sign-in key id -> name
        self.accounts: dict[str, Owner] = {}
        self.disabled: set[str] = set()
        self.error: Exception | None = None
        # (action, credential_id) of each auth audit row recorded.
        self.events: list[tuple[str, str]] = []

    def person(self, name: str, role: str = "member") -> str:
        """Add ``name`` with one usable sign-in key; returns its id."""
        self.set_role(name, role, uuid4())
        sid = str(uuid4())
        self.sessions[sid] = name
        return sid

    def set_role(self, name: str, role: str, pid: UUID | None = None) -> None:
        """Give ``name`` (an existing person, unless ``pid``) role ``role``."""
        self.people[name] = (pid or self.people[name][0], role)
        if self.roles is not None:
            self.roles.set_role(name, role_slug(role))

    def session(self, name: str, sid: str) -> tuple[UUID, str | None] | None:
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

    def record_event(self, action: str, *, credential_id: str) -> None:
        self.events.append((action, credential_id))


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


@pytest.fixture
def roles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Authorization]:
    """agno's role store on a throwaway SQLite database, holding the shipped
    roles: :func:`auth.roles.role_store`, its audit sink, and the database
    ``app.factory.authorization`` (and AgentOS, in ``build``) use."""
    import app.factory as factory
    import app.run_claims
    import auth.audit
    import auth.roles

    db = SqliteDb(db_file=str(tmp_path / "agno.db"))
    for module in (auth.roles, auth.audit, factory, app.run_claims):
        monkeypatch.setattr(module, "get_postgres_db", lambda: db)
    auth.roles.role_store.cache_clear()
    auth.audit.audit_sink.cache_clear()
    store = auth.roles.role_store()
    for template in TEMPLATES.values():
        store.set_role_scopes(
            role_slug(template.name),
            [*template.scopes],
            name=template.name,
            is_default=True if template.default else None,
        )
    yield store
    auth.roles.role_store.cache_clear()
    auth.audit.audit_sink.cache_clear()


def _add_auth(app: FastAPI, *, verifier: Any = None) -> FastAPI:
    from app.factory import authorization, ungate_filesystem_paths
    from auth.caller import CallerMiddleware
    from auth.scopes import AGNO_PUBLIC_PATHS, PUBLIC_PATHS

    if verifier is not None:
        app.state.service_account_verifier = verifier
    authz = authorization()
    # What AgentOS seeds from the Authorization object: the token-scope plane
    # OR the role store.
    app.state.authorization_provider = authz.provider
    # What ``get_app()`` leaves on app state: the route map its middleware
    # reads, which ``ungate_filesystem_paths`` edits.
    app.state.scope_mappings = get_default_scope_mappings(company=True)
    ungate_filesystem_paths(app)
    app.add_middleware(CallerMiddleware)
    app.add_middleware(
        AuthMiddleware,
        # AgentOS adds the top-level ``user_isolation`` flag itself; a
        # hand-built middleware must pass it.
        user_isolation=True,
        scope_mappings=app.state.scope_mappings,
        **build_jwt_middleware_kwargs(
            authz.authorization_config(),
            authorization=True,
            service_account_verifier=verifier,
            excluded_route_paths=[*AGNO_PUBLIC_PATHS, *PUBLIC_PATHS],
        ),
    )
    return app


@pytest.fixture
def add_auth(signing_keys: None, roles: Authorization) -> Callable[..., FastAPI]:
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

        - a person: an access JWT for their role (also written to agno's role
          store), whose ``sid`` is ``principal.credential_id``;
        - ``via="sa:<name>"``: a service-account token holding ``scopes``,
          whose account id is ``principal.credential_id``;
        - ``via="__scheduler__"``: agno's internal token, naming the person as
          the schedule's owner (none for ``SCHEDULER_PRINCIPAL``).
        """
        from auth import issuer

        if principal == SCHEDULER_PRINCIPAL:
            return {"Authorization": f"Bearer {INTERNAL_TOKEN}"}
        self.store.set_role(principal.name, principal.role, principal.id)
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
            sid, None, principal.id, principal.name, principal.role, None, None, scopes
        )
        return {"Authorization": f"Bearer {token}"}

    def scheduled(
        self,
        app: FastAPI,
        owner: Principal | None,
        saved: list[str] | None = None,
    ) -> dict[str, str]:
        """What agno's scheduler sends when it fires a schedule of ``owner``
        (none: an unowned one) on ``app``, an app ``build`` made with
        ``scheduler=True`` whose lifespan runs: the scheduler token AgentOS
        put on ``app.state``, which authenticates as the scheduler's service
        account, and the owner's name. ``saved`` is the scopes of the
        authority saved with the schedule, when the owner saved one (agno
        asks for it on a built-in component)."""
        headers = {"Authorization": f"Bearer {app.state.scheduler_token}"}
        if owner is None:
            return headers
        self.store.set_role(owner.name, owner.role, owner.id)
        headers[SCHEDULE_OWNER_HEADER] = quote(owner.name)
        if saved is not None:
            snapshot = {
                "context": {"principal_id": owner.name, "scopes": saved},
                "service_account": False,
                "enforce_tools": True,
                "scheduled": True,
                "saved": True,
            }
            headers[AUTHORIZATION_HEADER] = json.dumps(snapshot)
        return headers


@pytest.fixture
def build(
    signing_keys: None, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., FastAPI]:
    """``build(agents=(), teams=(), **kwargs)``: the app
    ``app.factory.create_agent_os`` builds in token mode, with ixora's routes
    and middleware inside agno's, exactly as ``app.main`` builds it
    (``kwargs`` go to ``create_agent_os``).

    It has the given code agents and teams and no other components, over the
    ``roles`` SQLite database: routes do not depend on either.
    """
    from agno.registry import Registry

    import app.factory as factory
    from app.cors import add_cors
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.models_router import install_models_routes
    from app.packs import Deployment
    from agno.os.services import runs as run_service

    from app.run_claims import ContinueClaimMiddleware, claimed
    from auth.caller import CallerMiddleware
    from runtime.guard import RunGuardMiddleware

    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    monkeypatch.setattr(factory, "create_registry", Registry)
    # app.main's install_continue_claim, undone after the test.
    monkeypatch.setattr(
        run_service,
        "continue_paused_run",
        claimed(run_service.continue_paused_run),
    )

    def _build(
        agents: Sequence[Any] = (), teams: Sequence[Any] = (), **kwargs: object
    ) -> FastAPI:
        deployment = Deployment(list(agents), list(teams), [], [], {}, [])
        monkeypatch.setattr(factory, "load_deployment", lambda path: deployment)
        base = factory.ixora_base_app()
        base.add_middleware(ContinueClaimMiddleware)
        base.add_middleware(RunGuardMiddleware)
        base.add_middleware(DefinitionGuardMiddleware)
        base.add_middleware(CallerMiddleware)
        add_cors(base, ["http://localhost:13000"])
        agent_os, _ = factory.create_agent_os(
            name="routes", deployment_config_path=None, base_app=base, **kwargs
        )
        app = agent_os.get_app()
        factory.ungate_filesystem_paths(app)
        install_models_routes(app, agent_os)
        app.state.test_agent_os = agent_os  # for a test that reads it
        return app

    return _build


@pytest.fixture
def callers(
    signing_keys: None, roles: Authorization, monkeypatch: pytest.MonkeyPatch
) -> Callers:
    """Call routes as a principal through agno's real ``AuthMiddleware`` and
    ixora's caller middleware, against an in-memory principal store and agno's
    role store."""
    import auth.caller

    found = Callers(FakeStore(roles), FakeVerifier())
    monkeypatch.setattr(auth.caller, "get_principal_service", lambda: found.store)
    return found


@pytest.fixture(autouse=True)
def no_mcp_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    """No agent is published as an MCP tool, and the built-in tools are on:
    the MCP server reads both on each request, and these tests have no
    database (tests/integration/test_mcp_tools.py has one)."""
    from app.mcp_tools.service import McpToolsService

    monkeypatch.setattr(McpToolsService, "builtin_enabled", lambda self: True)
    monkeypatch.setattr(McpToolsService, "visible", lambda self, *a: [])


@pytest.fixture(autouse=True)
def no_run_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """No run has an override row or a stored marker: the run guard reads
    both on every agent continue, and these tests have no database. A test
    of overrides puts its own in (tests/http/test_run_connections.py)."""
    import runtime.guard
    import runtime.override

    monkeypatch.setattr(runtime.override, "_read", lambda run_id: None)
    monkeypatch.setattr(runtime.guard, "_paused_run_metadata", lambda *a: None)
