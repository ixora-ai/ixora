"""What a service account sees, runs and changes of its owner's stored
components, end to end on Postgres.

The app is the one ``app.factory.create_agent_os`` builds in token mode, with
ixora's guards, over the test database, serving one code agent (``catalog``).
Stored components run on a stand-in model the registry holds, so runs
complete without a provider. People sign in through ``/auth``, accounts are
minted through ``/auth/service-accounts``, and components are written through
agno's ``POST /components`` as Studio writes them (manifest apply writes the
same published rows). ``/mcp`` is called with real JSON-RPC.

The cast:

- devuser publishes agent ``order-status``, team ``order-team`` and workflow
  ``order-flow``, and keeps the draft ``order-draft``;
- devuser2 publishes ``other-agent`` and keeps the draft ``other-draft``;
- ``shared-agent`` is a stored agent with no owner;
- an admin creates role ``order-portal`` (read and run on devuser's three,
  and ``config:read``), and devuser mints ``customer-portal`` holding it;
- devuser mints ``member-sa`` and devuser2 mints ``ops-bot``, both holding
  role ``member``, whose scopes reach every component: only ownership limits
  them. ``ops-bot`` keeps the draft ``ops-draft``.

agno 3.1's catalog rule decides what a scoped caller sees: its own rows,
unowned rows, and every live published row. A service account's identity is
``sa:<name>``, not its owner's. So it reads and runs its owner's published
components within its role, changes none of them, sees no one's draft (its
owner's included), and keeps its sessions and memories under its own name.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.db.base import ComponentType
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.registry import Registry
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

PASSWORD = "correct horse battery"
ECHO = {"id": "echo", "name": "Echo", "provider": "Echo"}
PORTAL = [
    "agents:order-status:read",
    "agents:order-status:run",
    "teams:order-team:read",
    "teams:order-team:run",
    "workflows:order-flow:read",
    "workflows:order-flow:run",
    "config:read",
]
OURS = (
    "order-flow",
    "order-team",
    "order-status",
    "order-draft",
    "order-ibmi-draft",
    "other-agent",
    "other-draft",
    "shared-agent",
    "ops-draft",
    "retired",
    "sa-made",
)
DRAFTS = ("order-draft", "other-draft", "ops-draft")
_JSON = {"Accept": "application/json, text/event-stream"}


class _Echo(Model):
    """Answers every call with ``ECHO`` and calls no tool."""

    def __init__(self) -> None:
        super().__init__(**ECHO)

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="ECHO")

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return ModelResponse(role="assistant", content="ECHO")

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="ECHO")

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield ModelResponse(role="assistant", content="ECHO")

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _forget(engine: Engine, db: Any) -> None:
    """Remove the rows these tests write to agno's tables."""
    for component_id in OURS:
        db.delete_component(component_id, hard_delete=True)
    with engine.begin() as conn:
        for table in (
            "agno_sessions",
            "agno_memories",
            "agno_service_accounts",
            "agno_schedules",
        ):
            name = f"ai.{table}"
            if conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}
            ).scalar_one():
                conn.execute(text(f"DELETE FROM {name}"))


@pytest.fixture
def served(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """The real app over the test database, and its admin's sign-in key."""
    import app.factory as factory
    import auth.caller as caller
    import auth.router as router_mod
    import config
    import runtime.agents as agents_mod
    import runtime.models as models_mod
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.packs import Deployment
    from auth import issuer
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from db import get_postgres_db
    from runtime.guard import RunGuardMiddleware
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
    monkeypatch.setenv("IXORA_AUTH", "token")
    config.reload()
    issuer.signing_keys.cache_clear()
    monkeypatch.setattr(router_mod, "_client_limiter", RateLimiter(1000, 60))
    monkeypatch.setattr(
        router_mod,
        "get_connections_service",
        lambda: SimpleNamespace(default=lambda principal: None),
    )
    monkeypatch.setattr(
        factory,
        "get_model_wiring",
        lambda: SimpleNamespace(apply_overrides=lambda: None),
    )
    monkeypatch.setattr(factory, "sync_default_model", lambda fresh: None)
    # Only this app's code agent: other tests' apps register theirs too.
    monkeypatch.setattr(agents_mod, "_code_components", {})
    echo = _Echo()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[echo]))
    # A stored config keeps the model it names, which the registry holds.
    monkeypatch.setattr(models_mod, "stored_model", lambda config: None)
    # The echo model is in the catalog, which stored configs must name (F34).
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["echo:echo"])
    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment(
            [Agent(id="catalog", name="catalog", model=echo)], [], [], [], {}, []
        ),
    )
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    db = get_postgres_db()
    _forget(bound_engine, db)

    base = factory.ixora_base_app()
    base.add_middleware(RunGuardMiddleware)
    base.add_middleware(DefinitionGuardMiddleware)
    base.add_middleware(caller.CallerMiddleware)
    agent_os, _ = factory.create_agent_os(
        name="AgentOS", deployment_config_path=None, tracing=False, base_app=base
    )
    app = agent_os.get_app()
    factory.ungate_filesystem_paths(app)
    key = generate_token()
    service.ensure_bootstrap_admin(hash_token(key))
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            yield SimpleNamespace(client=client, admin_key=key, db=db)
    finally:
        issuer.signing_keys.cache_clear()
        _forget(bound_engine, db)


def _join(client: TestClient, admin: dict[str, str], name: str) -> dict[str, str]:
    code = client.post(
        "/auth/users", json={"name": name, "role": "member"}, headers=admin
    ).json()["code"]
    signed = client.post("/auth/login", json={"code": code, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def _mint(
    client: TestClient, owner: dict[str, str], name: str, role: str
) -> dict[str, str]:
    minted = client.post(
        "/auth/service-accounts",
        json={"name": name, "role": role, "allow_privileged": True},
        headers=owner,
    )
    assert minted.status_code == 201, minted.text
    return _bearer(minted.json()["token"])


def _component(
    client: TestClient,
    headers: dict[str, str],
    component_id: str,
    kind: str = "agent",
    *,
    stage: str = "published",
    **config: Any,
) -> dict[str, Any]:
    if kind != "workflow":
        config.setdefault("model", ECHO)
    created = client.post(
        "/components",
        json={
            "component_id": component_id,
            "component_type": kind,
            "name": component_id,
            "config": {"name": component_id, **config},
            "stage": stage,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body: dict[str, Any] = created.json()
    return body


@pytest.fixture
def cast(served: SimpleNamespace) -> SimpleNamespace:
    """The people, accounts and components in the module docstring."""
    client: TestClient = served.client
    signed = client.post("/auth/token", headers=_bearer(served.admin_key))
    assert signed.status_code == 200, signed.text
    admin = _bearer(signed.json()["access_token"])
    devuser = _join(client, admin, "devuser")
    devuser2 = _join(client, admin, "devuser2")

    _component(client, devuser, "order-status")
    _component(
        client,
        devuser,
        "order-team",
        "team",
        members=[{"type": "agent", "agent_id": "order-status"}],
    )
    _component(
        client,
        devuser,
        "order-flow",
        "workflow",
        steps=[{"type": "Step", "name": "status", "agent_id": "order-status"}],
    )
    _component(client, devuser, "order-draft", stage="draft")
    _component(client, devuser2, "other-agent")
    _component(client, devuser2, "other-draft", stage="draft")
    served.db.create_component_with_config(
        component_id="shared-agent",
        component_type=ComponentType.AGENT,
        name="shared-agent",
        config={"name": "shared-agent", "model": ECHO},
        stage="published",
    )

    created = client.post(
        "/auth/roles", json={"name": "order-portal", "scopes": PORTAL}, headers=admin
    )
    assert created.status_code == 201, created.text
    ops = _mint(client, devuser2, "ops-bot", "member")
    _component(client, ops, "ops-draft", stage="draft")
    return SimpleNamespace(
        client=client,
        admin=admin,
        devuser=devuser,
        devuser2=devuser2,
        portal=_mint(client, devuser, "customer-portal", "order-portal"),
        member=_mint(client, devuser, "member-sa", "member"),
        ops=ops,
    )


def _ids(client: TestClient, path: str, headers: dict[str, str]) -> list[str]:
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return sorted(row["id"] for row in response.json())


def _run(
    client: TestClient,
    kind: str,
    component_id: str,
    headers: dict[str, str],
    **form: str,
) -> Any:
    return client.post(
        f"/{kind}/{component_id}/runs",
        data={"message": "status of order 42?", "stream": "false", **form},
        headers=headers,
    )


def _session(engine: Engine, session_id: str) -> tuple[str | None, str]:
    """(user_id, component id) of the stored session ``session_id``."""
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT user_id, coalesce(agent_id, team_id, workflow_id) "
                "FROM ai.agno_sessions WHERE session_id = :s"
            ),
            {"s": session_id},
        ).one()
    return row[0], row[1]


def _schedule(
    client: TestClient, headers: dict[str, str], name: str, agent_id: str
) -> Any:
    """``POST /schedules``: run ``agent_id`` every morning."""
    return client.post(
        "/schedules",
        json={
            "name": name,
            "cron_expr": "0 7 * * *",
            "endpoint": f"/agents/{agent_id}/runs",
        },
        headers=headers,
    )


class _Mcp:
    """A JSON-RPC session on ``/mcp`` for one caller."""

    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client, self.headers, self.next_id = client, headers, 1
        initialized = self._post(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        assert initialized.status_code == 200, initialized.text
        self.headers = {
            **headers,
            "mcp-session-id": initialized.headers["mcp-session-id"],
        }
        self._post("notifications/initialized", {}, notify=True)

    def _post(self, method: str, params: dict[str, Any], notify: bool = False) -> Any:
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            body["id"], self.next_id = self.next_id, self.next_id + 1
        return self.client.post("/mcp", json=body, headers={**_JSON, **self.headers})

    def call(self, tool: str, **arguments: Any) -> dict[str, Any]:
        """The ``tools/call`` result: ``isError`` and the text it carries."""
        response = self._post("tools/call", {"name": tool, "arguments": arguments})
        assert response.status_code == 200, response.text
        payload = response.text
        if response.headers["content-type"].startswith("text/event-stream"):
            payload = next(
                line.removeprefix("data: ")
                for line in payload.splitlines()
                if line.startswith("data: ")
            )
        result: dict[str, Any] = json.loads(payload)["result"]
        return result


def _text(result: dict[str, Any]) -> str:
    return "".join(part.get("text", "") for part in result["content"])


def _rows(response: Any) -> list[dict[str, Any]]:
    """The rows of one of agno's paginated listings."""
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()["data"]
    return rows


# --------------------------------------------------------------------------
# What the account reads and runs
# --------------------------------------------------------------------------


def test_an_account_reads_and_runs_its_owners_published_components(
    cast: SimpleNamespace, bound_engine: Engine
) -> None:
    """customer-portal lists, reads and runs devuser's agent, team and
    workflow, as ``sa:customer-portal``."""
    client, portal = cast.client, cast.portal

    assert _ids(client, "/agents", portal) == ["order-status"]
    assert _ids(client, "/teams", portal) == ["order-team"]
    assert _ids(client, "/workflows", portal) == ["order-flow"]
    assert _ids(client, "/agents:runtime", portal) == ["order-status"]
    for path in ("/agents/order-status", "/teams/order-team", "/workflows/order-flow"):
        assert client.get(path, headers=portal).status_code == 200, path
    view = client.get("/agents/order-status/runtime", headers=portal).json()
    assert (view["source"], view["runnable"], view["can_bind"]) == (
        "stored",
        True,
        False,
    )

    sessions = {}
    for kind, component_id in (
        ("agents", "order-status"),
        ("teams", "order-team"),
        ("workflows", "order-flow"),
    ):
        ran = _run(client, kind, component_id, portal)
        assert ran.status_code == 200, ran.text
        body = ran.json()
        assert (body["content"], body["user_id"]) == ("ECHO", "sa:customer-portal")
        sessions[component_id] = body["session_id"]
    for component_id in sessions:
        assert _session(bound_engine, sessions[component_id]) == (
            "sa:customer-portal",
            component_id,
        )


def test_mcp_discovers_and_runs_what_the_account_may(cast: SimpleNamespace) -> None:
    mcp = _Mcp(cast.client, cast.portal)

    found = mcp.call("get_agentos_config")
    assert found.get("isError") is not True, found
    config = json.loads(_text(found))
    assert [
        [row["id"] for row in config[kind]] for kind in ("agents", "teams", "workflows")
    ] == [["order-status"], ["order-team"], ["order-flow"]]
    for tool, key, component_id in (
        ("run_agent", "agent_id", "order-status"),
        ("run_team", "team_id", "order-team"),
        ("run_workflow", "workflow_id", "order-flow"),
    ):
        ran = mcp.call(tool, **{key: component_id, "message": "status of order 42?"})
        assert ran.get("isError") is not True, ran
        assert "ECHO" in _text(ran)

    refused = mcp.call("run_agent", agent_id="other-agent", message="hi")
    assert refused["isError"] is True
    assert "Insufficient permissions" in _text(refused)


def test_the_role_bounds_what_the_account_reaches(cast: SimpleNamespace) -> None:
    """Published by someone else, unowned, or code-defined: each is outside
    customer-portal's role, so it is refused, not hidden by ownership. A
    member-role account owned by the same person reaches them all."""
    client = cast.client
    for agent_id in ("other-agent", "shared-agent", "catalog"):
        assert client.get(f"/agents/{agent_id}", headers=cast.portal).status_code == 403
        assert _run(client, "agents", agent_id, cast.portal).status_code == 403
        assert client.get(f"/agents/{agent_id}", headers=cast.member).status_code == 200
        ran = _run(client, "agents", agent_id, cast.member)
        assert ran.status_code == 200, ran.text
    assert _ids(client, "/agents", cast.member) == [
        "catalog",
        "order-status",
        "other-agent",
        "shared-agent",
    ]


def test_get_config_lists_code_defined_agents_only(cast: SimpleNamespace) -> None:
    """agno's ``GET /config`` serves the code-defined components the caller
    reads, for every caller: stored ones are on ``GET /agents`` and ``/mcp``."""

    def agents(headers: dict[str, str]) -> list[str]:
        response = cast.client.get("/config", headers=headers)
        assert response.status_code == 200, response.text
        return [row["id"] for row in response.json()["agents"]]

    assert agents(cast.portal) == []
    assert agents(cast.member) == agents(cast.devuser) == agents(cast.admin)
    assert agents(cast.admin) == ["catalog"]


# --------------------------------------------------------------------------
# What the account may change
# --------------------------------------------------------------------------


def test_an_account_changes_none_of_its_owners_components(
    cast: SimpleNamespace, bound_engine: Engine
) -> None:
    """member-sa holds every write scope; ownership refuses it on devuser's
    components, and a component it creates is its own, not devuser's."""
    client, member = cast.client, cast.member

    def state(component_id: str) -> tuple[Any, ...]:
        with bound_engine.connect() as conn:
            return tuple(
                conn.execute(
                    text(
                        "SELECT user_id, description, current_version, deleted_at "
                        "FROM ai.agno_components WHERE component_id = :c"
                    ),
                    {"c": component_id},
                ).one()
            )

    before = {c: state(c) for c in ("order-status", "order-team", "order-flow")}
    for component_id in before:
        patched = client.patch(
            f"/components/{component_id}",
            json={"description": "taken over"},
            headers=member,
        )
        assert patched.status_code == 403, patched.text
        deleted = client.delete(f"/components/{component_id}", headers=member)
        assert deleted.status_code == 403, deleted.text
    # Published, so found: the account reads its history, and ownership
    # refuses the archive and the rollback.
    history = client.get("/agents/order-status/versions", headers=member)
    assert history.status_code == 200, history.text
    for refused in (
        client.delete("/agents/order-status", headers=member),
        client.post("/agents/order-status/versions/1/current", headers=member),
    ):
        assert (refused.status_code, refused.json()["error_id"]) == (
            403,
            "not_agent_owner",
        )
    versioned = client.post(
        "/components/order-status/configs",
        json={"config": {"name": "order-status", "model": ECHO}, "stage": "published"},
        headers=member,
    )
    assert versioned.status_code == 403, versioned.text
    rewired = client.put(
        "/agents/order-status/model", json={"model": None}, headers=member
    )
    assert (rewired.status_code, rewired.json()["error_id"]) == (
        403,
        "not_agent_owner",
    )
    assert {c: state(c) for c in before} == before
    assert before["order-status"][0] == "devuser"

    mine = _component(client, member, "sa-made")
    assert mine["user_id"] == "sa:member-sa"
    taken = client.patch(
        "/components/sa-made", json={"description": "x"}, headers=cast.devuser
    )
    assert taken.status_code == 403, taken.text
    edited = client.patch(
        "/components/sa-made", json={"description": "x"}, headers=member
    )
    assert edited.status_code == 200, edited.text


# --------------------------------------------------------------------------
# Drafts and archives: where ownership hides a component
# --------------------------------------------------------------------------


def _hidden(client: TestClient, headers: dict[str, str], agent_id: str) -> None:
    """``agent_id`` is not found by any read, run or change of the caller's."""
    for path in (
        f"/agents/{agent_id}",
        f"/components/{agent_id}",
        f"/agents/{agent_id}/runtime",
        f"/agents/{agent_id}/bindings",
        f"/agents/{agent_id}/versions",
    ):
        assert client.get(path, headers=headers).status_code == 404, path
    assert agent_id not in _ids(client, "/agents", headers)
    assert agent_id not in _ids(client, "/agents:runtime", headers)
    for form in ({}, {"version": "1"}):
        assert _run(client, "agents", agent_id, headers, **form).status_code == 404
    refused = _Mcp(client, headers).call("run_agent", agent_id=agent_id, message="hi")
    assert refused["isError"] is True
    for changed in (
        client.post(f"/agents/{agent_id}/versions/1/current", headers=headers),
        client.delete(f"/agents/{agent_id}", headers=headers),
    ):
        assert (changed.status_code, changed.json().get("error_id")) == (
            404,
            "agent_not_found",
        ), changed.text


@pytest.mark.parametrize(
    ("caller", "draft"),
    [
        ("member", "order-draft"),  # its owner's
        ("member", "other-draft"),  # another person's
        ("member", "ops-draft"),  # another account's
        ("devuser", "other-draft"),
        ("devuser", "ops-draft"),
    ],
)
def test_a_draft_is_hidden_from_everyone_but_its_owner(
    cast: SimpleNamespace, caller: str, draft: str
) -> None:
    _hidden(cast.client, getattr(cast, caller), draft)


def test_a_draft_stays_visible_to_its_owner_and_an_admin(
    cast: SimpleNamespace,
) -> None:
    client = cast.client
    for headers, draft in (
        (cast.devuser, "order-draft"),
        (cast.ops, "ops-draft"),
        (cast.admin, "order-draft"),
        (cast.admin, "other-draft"),
        (cast.admin, "ops-draft"),
    ):
        for path in (
            f"/agents/{draft}",
            f"/components/{draft}",
            f"/agents/{draft}/runtime",
            f"/agents/{draft}/bindings",
            f"/agents/{draft}/versions",
        ):
            assert client.get(path, headers=headers).status_code == 200, path
        # Found, and a draft version cannot be made current.
        current = client.post(f"/agents/{draft}/versions/1/current", headers=headers)
        assert (current.status_code, current.json()["error_id"]) == (
            400,
            "invalid_version",
        )
    assert set(DRAFTS) <= set(_ids(client, "/agents", cast.admin))
    for headers, draft in ((cast.devuser, "order-draft"), (cast.admin, "other-draft")):
        archived = client.delete(f"/agents/{draft}", headers=headers)
        assert archived.status_code == 204, archived.text


def test_a_published_agents_draft_versions_stay_its_owners(
    cast: SimpleNamespace,
) -> None:
    """devuser adds a draft version to the published order-status. Every
    caller who sees the agent reads its published version; only devuser and
    an admin read the draft, as on agno's ``GET /components/{id}/configs``."""
    client = cast.client
    drafted = client.post(
        "/components/order-status/configs",
        json={"config": {"name": "order-status", "model": ECHO}, "stage": "draft"},
        headers=cast.devuser,
    )
    assert drafted.status_code == 201, drafted.text

    def stages(headers: dict[str, str], path: str) -> list[tuple[int, str]]:
        listed = client.get(path, headers=headers)
        assert listed.status_code == 200, listed.text
        return [(row["version"], row["stage"]) for row in listed.json()]

    for headers in (cast.devuser2, cast.member, cast.portal):
        assert stages(headers, "/agents/order-status/versions") == [(1, "published")]
    for headers in (cast.devuser, cast.admin):
        assert stages(headers, "/agents/order-status/versions") == [
            (2, "draft"),
            (1, "published"),
        ]
    # agno's own listing agrees.
    for headers in (cast.devuser2, cast.member, cast.devuser, cast.admin):
        assert stages(headers, "/agents/order-status/versions") == stages(
            headers, "/components/order-status/configs"
        )


def test_a_run_of_anothers_ibmi_draft_is_not_found(cast: SimpleNamespace) -> None:
    """The run guard reads the agent as the caller may see it: another
    caller's IBM i draft is agno's 404, not a 409 that names it. Its owner
    and an admin get the refusal: a Studio agent with IBM i tools has no
    connection until it is converted to an ixora/v3 manifest."""
    client = cast.client
    _component(
        client,
        cast.devuser,
        "order-ibmi-draft",
        stage="draft",
        tools=[{"toolkit": "ibmi"}],
    )
    for headers in (cast.devuser2, cast.ops, cast.member):
        ran = _run(client, "agents", "order-ibmi-draft", headers)
        assert ran.status_code == 404, ran.text
    for headers in (cast.devuser, cast.admin):
        ran = _run(client, "agents", "order-ibmi-draft", headers)
        assert (ran.status_code, ran.json()["error_id"]) == (
            409,
            "agent_needs_conversion",
        )


def test_a_schedule_of_anothers_ibmi_draft_is_left_to_agno(
    cast: SimpleNamespace, bound_engine: Engine
) -> None:
    """The schedule guard reads the agent and the stored schedule as the
    caller may see them. Scheduling another caller's IBM i draft answers as
    scheduling an agent that does not exist; repointing another caller's
    schedule at it is agno's 404. Its owner and an admin, who see the draft,
    get ``agent_needs_conversion``."""
    client = cast.client
    _component(
        client,
        cast.devuser,
        "order-ibmi-draft",
        stage="draft",
        tools=[{"toolkit": "ibmi"}],
    )
    for headers in (cast.devuser2, cast.ops, cast.member):
        hidden = _schedule(client, headers, "hidden", "order-ibmi-draft")
        missing = _schedule(client, headers, "missing", "no-such-agent")
        assert hidden.status_code == missing.status_code, hidden.text
        assert "agent_needs_conversion" not in hidden.text
    for headers in (cast.devuser, cast.admin):
        refused = _schedule(client, headers, "refused", "order-ibmi-draft")
        assert (refused.status_code, refused.json()["error_id"]) == (
            409,
            "agent_needs_conversion",
        )

    # devuser's schedule, aimed at the draft as only its owner could aim it.
    created = _schedule(client, cast.devuser, "daily", "order-status")
    assert created.status_code == 201, created.text
    schedule_id = created.json()["id"]
    with bound_engine.begin() as conn:
        conn.execute(
            text("UPDATE ai.agno_schedules SET endpoint = :e WHERE id = :i"),
            {"e": "/agents/order-ibmi-draft/runs", "i": schedule_id},
        )
    for headers in (cast.devuser2, cast.member):
        patched = client.patch(
            f"/schedules/{schedule_id}", json={"method": "POST"}, headers=headers
        )
        assert patched.status_code == 404, patched.text
    patched = client.patch(
        f"/schedules/{schedule_id}", json={"method": "POST"}, headers=cast.devuser
    )
    assert (patched.status_code, patched.json()["error_id"]) == (
        409,
        "agent_needs_conversion",
    )


def test_archiving_withdraws_an_agent_from_the_account(
    cast: SimpleNamespace,
) -> None:
    client = cast.client
    _component(client, cast.devuser, "retired")
    assert client.get("/agents/retired", headers=cast.member).status_code == 200

    assert client.delete("/agents/retired", headers=cast.devuser).status_code == 204

    _hidden(client, cast.member, "retired")


# --------------------------------------------------------------------------
# Sessions and memories stay the account's own
# --------------------------------------------------------------------------


def test_an_accounts_sessions_and_memories_stay_its_own(
    cast: SimpleNamespace, bound_engine: Engine
) -> None:
    client, member, devuser = cast.client, cast.member, cast.devuser
    accounts = _run(client, "agents", "order-status", member).json()["session_id"]
    owners = _run(client, "agents", "order-status", devuser).json()["session_id"]
    assert _session(bound_engine, accounts) == ("sa:member-sa", "order-status")
    assert _session(bound_engine, owners) == ("devuser", "order-status")

    def sessions(headers: dict[str, str]) -> set[str]:
        listed = client.get("/sessions?type=agent", headers=headers)
        return {row["session_id"] for row in _rows(listed)}

    assert sessions(member) == {accounts}
    assert sessions(devuser) == {owners}
    read = client.get(f"/sessions/{owners}?type=agent", headers=member)
    assert read.status_code == 404, read.text
    joined = _run(client, "agents", "order-status", member, session_id=owners)
    assert joined.status_code == 404, joined.text

    for headers, note in ((devuser, "prefers email"), (member, "batch at night")):
        made = client.post("/memories", json={"memory": note}, headers=headers)
        assert made.status_code in (200, 201), made.text

    def memories(headers: dict[str, str]) -> list[tuple[str, str]]:
        return [
            (row["user_id"], row["memory"])
            for row in _rows(client.get("/memories", headers=headers))
        ]

    assert memories(member) == [("sa:member-sa", "batch at night")]
    assert memories(devuser) == [("devuser", "prefers email")]


def test_an_account_lists_only_its_own_schedules(cast: SimpleNamespace) -> None:
    """devuser, devuser2 and member-sa each schedule order-status. Its runtime
    view, single and bulk, shows each caller only its own schedule: none to
    customer-portal, and member-sa's, not its owner's, to member-sa. An admin
    sees all three."""
    client = cast.client
    ids = {}
    for name in ("devuser", "devuser2", "member"):
        created = _schedule(client, getattr(cast, name), name, "order-status")
        assert created.status_code == 201, created.text
        ids[name] = created.json()["id"]

    def listed(headers: dict[str, str]) -> list[str]:
        single = client.get("/agents/order-status/runtime", headers=headers)
        assert single.status_code == 200, single.text
        schedules = single.json()["schedules"]
        bulk = client.get("/agents:runtime", headers=headers).json()
        assert [v["schedules"] for v in bulk if v["id"] == "order-status"] == [
            schedules
        ]
        return sorted(s["id"] for s in schedules)

    assert listed(cast.portal) == []
    for name, schedule_id in ids.items():
        assert listed(getattr(cast, name)) == [schedule_id], name
    assert listed(cast.admin) == sorted(ids.values())


# --------------------------------------------------------------------------
# Instance components and admins
# --------------------------------------------------------------------------


def test_instance_components_reach_every_caller_their_scopes_allow(
    cast: SimpleNamespace,
) -> None:
    """The code agent and the unowned stored agent, for a person, an account
    and an admin alike."""
    client = cast.client
    for headers in (cast.devuser, cast.devuser2, cast.member, cast.ops, cast.admin):
        listed = _ids(client, "/agents", headers)
        assert {"catalog", "shared-agent"} <= set(listed)
        for agent_id in ("catalog", "shared-agent"):
            assert client.get(f"/agents/{agent_id}", headers=headers).status_code == 200
            assert _run(client, "agents", agent_id, headers).status_code == 200
