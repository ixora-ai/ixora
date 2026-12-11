"""The scheduler's service account on agno 3.3.2, on the app
``app.factory.create_agent_os`` builds in token mode with the scheduler on,
with its lifespan run (so agno creates the account), over the ``roles``
SQLite database.

agno's scheduler sends each request with the scheduler token AgentOS puts on
``app.state``; agno authorizes it as ``scheduler-worker`` on the live
``scheduler`` role, and Ixora's caller middleware then checks the schedule's
owner. The service-account routes refuse to change the account.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os.authz import Authorization
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runtime.models as models_mod
from app._boot import check_scheduler_account
from auth.principals import Principal
from auth.roles import SCHEDULER_ROLE, TEMPLATES, role_slug
from auth.service_accounts import SCHEDULER_ACCOUNT, scheduler_account
from tests.fakes.audit_sink import RecordingSink
from tests.http.conftest import Callers
from tests.unit.test_approval_mode import _Scripted

ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))


@pytest.fixture(autouse=True)
def no_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run guard finds no profile slots to bind: these agents carry no
    IBM i toolkit."""
    import runtime.guard

    monkeypatch.setattr(
        runtime.guard,
        "get_bindings_service",
        lambda: SimpleNamespace(
            bindings=lambda agent_id, user_id=None: {},
            for_caller=lambda agent_id, principal, user_id=None: None,
        ),
    )


@pytest.fixture
def started(
    build: Callable[..., FastAPI],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., Any]:
    """``started(**kwargs)``: a context manager that builds the app with the
    scheduler on (``kwargs`` go to ``build``) and runs its lifespan, giving
    the app and a client. The poller finds no due schedule and sends
    nothing. agno's launch telemetry and Ixora's own lifespan (the web
    search backend, the default-model poller and the trail prune, which reach
    outside the test) stay off."""
    from contextlib import asynccontextmanager, contextmanager

    import agno.api.os

    import app.factory as factory

    @asynccontextmanager
    async def _quiet(app: FastAPI) -> Any:
        yield

    monkeypatch.setattr(models_mod, "_followers", [])
    monkeypatch.setenv("AGNO_TELEMETRY", "false")
    monkeypatch.setattr(agno.api.os, "log_os_telemetry", lambda launch: None)
    monkeypatch.setattr(factory, "_context_provider_lifespan", _quiet)

    @contextmanager
    def _started(**kwargs: Any) -> Iterator[tuple[FastAPI, TestClient]]:
        reporter = Agent(id="reporter", name="reporter", model=_Scripted([]))
        app = build(
            agents=[reporter],
            scheduler=True,
            scheduler_base_url="http://127.0.0.1:9",
            **kwargs,
        )
        with TestClient(app) as client:
            yield app, client

    return _started


def _db() -> Any:
    import auth.roles

    return auth.roles.get_postgres_db()  # the fixture's SQLite database


def _rows() -> list[dict[str, Any]]:
    accounts, _ = _db().get_service_accounts(include_revoked=True, limit=100)
    return [a for a in accounts if a["name"] == SCHEDULER_ACCOUNT]


# --------------------------------------------------------------------------
# The account
# --------------------------------------------------------------------------


def test_startup_creates_the_account_once(started: Callable[..., Any]) -> None:
    """The first startup creates the account on the ``scheduler`` role; the
    next one finds it and changes nothing."""
    account = scheduler_account()
    with started() as (app, _):
        assert app.state.scheduler_account == account
        assert account.role.id == role_slug(SCHEDULER_ROLE)
        [row] = _rows()
        assert (row["id"], row["user_id"], row["created_by"]) == (
            account._id,
            None,
            "deployment",
        )
        assert asyncio.run(account._status(_db())) == "active"

    with started():
        assert _rows() == [row]
        assert asyncio.run(account._status(_db())) == "active"


def test_the_role_is_the_shipped_template(roles: Authorization) -> None:
    """It holds agno's scheduler scopes and Ixora Assistant's, and nothing
    agno's own default scheduler role lacks besides."""
    from agno.os.authz import SCHEDULER

    shipped = set(TEMPLATES[SCHEDULER_ROLE].scopes)
    assert set(SCHEDULER) <= shipped
    assert shipped - set(SCHEDULER) == {
        "teams:superagent:read",
        "teams:superagent:run",
    }
    assert sorted(roles.get_role_scopes(role_slug(SCHEDULER_ROLE))) == sorted(shipped)
    assert TEMPLATES[SCHEDULER_ROLE].locked


def test_the_boot_check_logs_an_account_that_cannot_dispatch(
    started: Callable[..., Any], caplog: pytest.LogCaptureFixture
) -> None:
    with started() as (app, _):
        agent_os = app.state.test_agent_os
        with caplog.at_level(logging.ERROR, logger="app._boot"):
            asyncio.run(check_scheduler_account(agent_os))
        assert not _errors(caplog)

        _db().update_service_account(scheduler_account()._id, revoked_at=1)
        with caplog.at_level(logging.ERROR, logger="app._boot"):
            asyncio.run(check_scheduler_account(agent_os))
    [error] = _errors(caplog)
    assert "scheduler-worker is revoked" in error


def test_an_account_minted_under_the_name_keeps_the_scheduler_out(
    started: Callable[..., Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A member's account named ``scheduler-worker``, minted before this
    release: agno does not create the scheduler's, and the boot check says
    which row to remove."""
    from agno.db.schemas.service_accounts import ServiceAccount

    _db().create_service_account(
        ServiceAccount(
            id=str(uuid4()),
            name=SCHEDULER_ACCOUNT,
            token_hash="hash-old",
            token_prefix="agno_pat_old",
            scopes=["agents:run"],
            user_id="alice",
            created_by="alice",
        ).to_dict()
    )
    with started() as (app, _):
        with caplog.at_level(logging.ERROR, logger="app._boot"):
            asyncio.run(check_scheduler_account(app.state.test_agent_os))

    [error] = _errors(caplog)
    assert "is unavailable" in error
    assert "Another service account holds its name" in error


def test_the_boot_check_is_quiet_without_the_scheduler(
    build: Callable[..., FastAPI],
    callers: Callers,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """With ``IXORA_SCHEDULER`` off agno sends no scheduler token, so the
    account is not checked."""
    app = build()
    assert getattr(app.state, "scheduler_token", None) is None
    with caplog.at_level(logging.ERROR, logger="app._boot"):
        asyncio.run(check_scheduler_account(app.state.test_agent_os))
    assert not _errors(caplog)


# --------------------------------------------------------------------------
# Scheduled requests
# --------------------------------------------------------------------------


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == "app._boot"]


def _rows_of(sink: RecordingSink) -> list[tuple[str, str | None, str | None]]:
    """``(action, actor, reason)`` of each decision row."""
    return [(action, actor, reason) for action, actor, _, _, reason in sink.decisions()]


def _wait(client: TestClient, path: str, session_id: str, headers: Any) -> Any:
    for _ in range(200):
        got = client.get(path, params={"session_id": session_id}, headers=headers)
        if got.status_code != 200 or got.json().get("status") in (
            "COMPLETED",
            "ERROR",
        ):
            return got
        time.sleep(0.05)
    return got


def test_a_members_schedule_runs_and_polls_as_the_member(
    started: Callable[..., Any], callers: Callers
) -> None:
    with started() as (app, client):
        scheduled = callers.scheduled(app, ALICE)
        ran = client.post(
            "/agents/reporter/runs",
            data={"message": "go", "stream": "false"},
            headers=scheduled,
        )
        assert ran.status_code == 200, ran.text
        out = ran.json()
        polled = _wait(
            client,
            f"/agents/reporter/runs/{out['run_id']}",
            out["session_id"],
            scheduled,
        )

    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "COMPLETED"
    assert polled.json()["user_id"] == "alice"


def test_a_schedule_on_ixora_assistant_runs_and_polls(
    started: Callable[..., Any], callers: Callers
) -> None:
    """The built-in team: the scheduler's role names it (run, and read for
    the poll), and the member's saved authority and role both reach it."""
    with started(company=True) as (app, client):
        app.state.test_agent_os._manager.team.model = _Scripted([])
        scheduled = callers.scheduled(
            app, ALICE, saved=["teams:superagent:run", "teams:superagent:read"]
        )
        ran = client.post(
            "/teams/superagent/runs",
            data={"message": "go", "stream": "false"},
            headers=scheduled,
        )
        assert ran.status_code == 200, ran.text
        out = ran.json()
        polled = _wait(
            client,
            f"/teams/superagent/runs/{out['run_id']}",
            out["session_id"],
            scheduled,
        )

    assert out["status"] == "COMPLETED"
    assert polled.status_code == 200, polled.text
    assert polled.json()["status"] == "COMPLETED"


def test_the_scheduler_does_not_reach_platform_builder(
    started: Callable[..., Any], callers: Callers
) -> None:
    """agno refuses a schedule on Platform Builder ("Schedule Super Agent
    instead"), so the scheduler's role does not name it, and agno refuses a
    scheduled request to it even for an owner who holds the scope."""
    with started(company=True) as (app, client):
        ran = client.post(
            "/agents/platform-builder/runs",
            data={"message": "go", "stream": "false"},
            headers=callers.scheduled(
                app, ALICE, saved=["agents:platform-builder:run"]
            ),
        )

    assert ran.status_code == 403
    assert "scheduler-worker" in ran.json()["detail"]


def test_the_owners_scopes_decide_an_ixora_route(
    started: Callable[..., Any], callers: Callers, roles: Authorization
) -> None:
    """The scheduler token leaves no scopes on the request; the caller
    middleware asks the owner's role, so ``agents:read`` passes GET /toolsets
    and its loss refuses it."""
    with started() as (app, client):
        scheduled = callers.scheduled(app, ALICE)
        assert client.get("/toolsets", headers=scheduled).status_code == 200
        # An unowned schedule runs on agno's internal scopes, as before 3.3.2.
        unowned = client.get("/toolsets", headers=callers.scheduled(app, None))
        assert unowned.status_code == 200, unowned.text

        member = TEMPLATES["member"].scopes
        roles.set_role_scopes(
            role_slug("member"), [s for s in member if s != "agents:read"]
        )
        refused = client.get("/toolsets", headers=scheduled)

    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "schedule_owner_denied",
    )


def test_an_owner_without_the_scope_is_refused(
    started: Callable[..., Any], callers: Callers, roles: Authorization
) -> None:
    """The scheduler's role still reaches the agent, so agno's dispatch check
    passes; the owner's role does not, so agno's owner check refuses. agno
    writes both rows. (In app.main, ``UnreachedRecorder`` adds a third, the
    owner's denial again, as it did before agno 3.3.2.)"""
    roles.set_role_scopes(role_slug("reader"), ["agents:read"], name="reader")
    reader = Principal(uuid4(), "bob", "reader", False, credential_id=str(uuid4()))
    with started() as (app, client):
        sink = RecordingSink()
        app.state.authz_audit = sink
        refused = client.post(
            "/agents/reporter/runs",
            data={"message": "go", "stream": "false"},
            headers=callers.scheduled(app, reader),
        )

    assert refused.status_code == 403
    assert "X-Agno-Scheduler-Denied" not in refused.headers
    assert _rows_of(sink) == [
        ("access.allowed", "sa:scheduler-worker", "scheduler_account_allowed"),
        ("access.denied", "bob", "schedule_owner_denied"),
    ]


def test_a_revoked_account_cannot_dispatch(
    started: Callable[..., Any], callers: Callers
) -> None:
    """agno refuses before it names a user, so its row is the only one."""
    with started() as (app, client):
        sink = RecordingSink()
        app.state.authz_audit = sink
        _db().update_service_account(scheduler_account()._id, revoked_at=1)
        refused = client.post(
            "/agents/reporter/runs",
            data={"message": "go", "stream": "false"},
            headers=callers.scheduled(app, ALICE),
        )

    assert refused.status_code == 403
    assert refused.headers["X-Agno-Scheduler-Denied"] == "1"
    assert _rows_of(sink) == [
        ("access.denied", "sa:scheduler-worker", "scheduler_account_denied")
    ]


def test_a_scheduled_request_has_the_owners_row_and_agnos(
    started: Callable[..., Any], callers: Callers
) -> None:
    """agno records the scheduler account's dispatch, with no scopes; the
    caller middleware records the owner's request, with the owner's scopes,
    which decided it."""
    with started() as (app, client):
        sink = RecordingSink()
        app.state.authz_audit = sink
        assert (
            client.get("/toolsets", headers=callers.scheduled(app, ALICE)).status_code
            == 200
        )

    assert sink.decisions() == [
        (
            "access.allowed",
            "sa:scheduler-worker",
            "GET /toolsets",
            ["schedules:run"],
            "scheduler_account_allowed",
        ),
        ("access.allowed", "alice", "GET /toolsets", ["agents:read"], None),
    ]
    assert [e.metadata["scopes"] for e in sink.events] == [
        [],
        TEMPLATES["member"].scopes,
    ]


# --------------------------------------------------------------------------
# The account is the system's
# --------------------------------------------------------------------------


def test_the_listing_marks_the_account_as_the_systems(
    started: Callable[..., Any],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import auth.sa_router

    with started() as (app, client):
        row = _rows()[0]
        monkeypatch.setattr(
            auth.sa_router.sa,
            "listing",
            lambda conn, owner, include_revoked: [{**row, "account_role": None}],
        )
        monkeypatch.setattr(
            auth.sa_router, "get_engine", lambda: SimpleNamespace(connect=_nothing)
        )
        listed = client.get(
            "/auth/service-accounts", headers=callers.headers(ADMIN)
        ).json()

    [view] = listed
    assert (view["name"], view["role"], view["system"], view["clamped"]) == (
        SCHEDULER_ACCOUNT,
        SCHEDULER_ROLE,
        True,
        False,
    )


def _nothing() -> Any:
    from contextlib import nullcontext

    return nullcontext()


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("DELETE", "/service-accounts/{id}", None),
        (
            "POST",
            "/auth/service-accounts",
            {"name": "scheduler-worker", "role": "member"},
        ),
    ],
    ids=["revoke", "mint"],
)
def test_no_route_changes_the_account(
    started: Callable[..., Any],
    callers: Callers,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    """Not even an admin revokes or re-mints it; a rotation, a revoke and a
    mint, is refused at its first step."""
    with started() as (_, client):
        refused = client.request(
            method,
            path.format(id=scheduler_account()._id),
            json=body,
            headers=callers.headers(ADMIN),
        )
        [row] = _rows()

    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "system_service_account",
    )
    assert row["revoked_at"] is None


def _set_role(
    started: Callable[..., Any],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
    account_id: str,
) -> Any:
    """An admin's ``PATCH /auth/service-accounts/scheduler-worker`` when the
    active account of that name has id ``account_id``. The role grant that
    follows the check answers ``418 reached`` (its SQL needs Postgres)."""
    import auth.sa_router
    from app.errors import ApiError

    def _reached(*_: Any, **__: Any) -> None:
        raise ApiError(418, "reached", "The role grant was reached.")

    monkeypatch.setattr(
        auth.sa_router, "get_engine", lambda: SimpleNamespace(begin=_nothing)
    )
    monkeypatch.setattr(auth.sa_router, "lock_roles", lambda tx: None)
    monkeypatch.setattr(
        auth.sa_router.sa,
        "active",
        lambda tx, name, owner=None: {"id": account_id, "user_id": None},
    )
    monkeypatch.setattr(auth.sa_router, "_grant", _reached)
    with started() as (_, client):
        return client.patch(
            f"/auth/service-accounts/{SCHEDULER_ACCOUNT}",
            json={"role": "member"},
            headers=callers.headers(ADMIN),
        )


def test_nobody_gives_the_account_another_role(
    started: Callable[..., Any], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    refused = _set_role(started, callers, monkeypatch, scheduler_account()._id)

    assert (refused.status_code, refused.json()["error_id"]) == (
        403,
        "system_service_account",
    )


def test_an_account_minted_earlier_under_the_name_is_not_the_schedulers(
    started: Callable[..., Any], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A member minted ``scheduler-worker`` before the name was reserved: the
    refusal matches the scheduler account's id, so that account's role can
    still be set."""
    reached = _set_role(started, callers, monkeypatch, "minted-earlier")

    assert (reached.status_code, reached.json()["error_id"]) == (418, "reached")


# --------------------------------------------------------------------------
# The role
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "body"),
    [("PATCH", {"scopes": ["agents:read"]}), ("DELETE", None)],
    ids=["edit", "delete"],
)
def test_nobody_edits_or_deletes_the_role(
    build: Callable[..., FastAPI],
    callers: Callers,
    method: str,
    body: dict[str, Any] | None,
) -> None:
    refused = TestClient(build()).request(
        method, "/auth/roles/scheduler", json=body, headers=callers.headers(ADMIN)
    )

    assert (refused.status_code, refused.json()["error_id"]) == (409, "role_locked")


def test_nobody_is_given_the_role() -> None:
    """The check the invite, the role set, ``python -m auth invite`` and the
    mint run once the role exists (their SQL runs against Postgres in the
    integration tier)."""
    from app.errors import ApiError
    from auth.roles import refuse_scheduler_role

    refuse_scheduler_role("member")
    with pytest.raises(ApiError) as refused:
        refuse_scheduler_role(SCHEDULER_ROLE)
    assert (refused.value.status_code, refused.value.error_id) == (
        409,
        "role_reserved",
    )
