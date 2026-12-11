"""Whose share of result memory an unattended run's IBM i results take, through
the real app on Postgres in token mode, with the durable queue.

A schedule's run and a Company Task's run are queued, and the queue worker
runs them with no request around them: ``acting_principal()`` is ``None``.
Their results are charged to the person who owns the schedule or the Task,
the run's ``user_id``, not to one share that every unattended run uses.

The member ``devuser`` owns both. agno's own ``ScheduleExecutor`` fires the
schedule (its HTTP client is the test client), as the scheduler does; an
admin starts the Task. The agent's IBM i calls go to a daemon that answers
each statement with one row estimated at about 40 MiB parsed, so each
result borrows from its owner's share.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agno.agent import Agent
from agno.scheduler.executor import ScheduleExecutor
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve as ws_serve
from websockets.exceptions import ConnectionClosed

import agents.tools.ibmi.backends.mapepire as mp_mod
import app.factory as factory
import mapepire.connection as connection_mod
import runtime.guard as guard_mod
from agents.tools.ibmi.toolkit import IBMiToolkit
from app.packs import Deployment
from connections.service import ConnectionTarget
from mapepire import DaemonServer
from runtime.resolve import Resolved
from tests.integration.test_company_queue import _completed, _join, serve  # noqa: F401
from tests.tools.test_mapepire_agent_budget import WIDE_ROW, _Scripted

LIST_SCHEMAS = ("list_schemas", {})
INTERNAL_TOKEN = "internal-token-for-the-scheduler"
ACCOUNT = "devuser-bot"


class _Daemon:
    """In its own thread and loop: answers every statement with WIDE_ROW."""

    def __init__(self) -> None:
        self.port = 0
        ready = threading.Event()

        async def handler(ws: ServerConnection) -> None:
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    if msg["type"] == "exit":
                        await ws.close()
                        return
                    if msg["type"] in ("sql", "prepare_sql_execute"):
                        out = (
                            '{"id":"%s","success":true,"has_results":true,'
                            '"is_done":true,"data":%s}' % (msg["id"], WIDE_ROW)
                        )
                    else:
                        out = json.dumps({"id": msg["id"], "success": True, "job": "J"})
                    await ws.send(out)
            except ConnectionClosed:
                pass

        async def main() -> None:
            async with ws_serve(handler, "127.0.0.1", 0, compression=None) as srv:
                self.port = next(iter(srv.sockets)).getsockname()[1]
                ready.set()
                await asyncio.Future()

        threading.Thread(target=lambda: asyncio.run(main()), daemon=True).start()
        assert ready.wait(10)


class _Bridge:
    """agno's ScheduleExecutor's HTTP client, as the test client."""

    is_closed = False

    def __init__(self, client: TestClient) -> None:
        self._client = client

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        kwargs.pop("timeout", None)
        return await asyncio.to_thread(self._client.request, method, url, **kwargs)


@pytest.fixture
def charged(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str | None]]:
    """The share (RESULT_OWNER) each result that borrowed was charged to."""
    owners: list[str | None] = []
    real_keep = connection_mod._ResultCharge.keep

    def keep(self: Any) -> Any:
        if self.borrowed:
            owners.append(self.owner)
        return real_keep(self)

    monkeypatch.setattr(connection_mod._ResultCharge, "keep", keep)
    yield owners


@pytest.fixture
def app_with_tools(
    serve: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[SimpleNamespace]:
    """The app, serving the agent ``reader``, whose one model turn makes two
    IBM i calls to the daemon on a connection bound to its profile; and the
    member ``devuser``, with their principal id."""
    daemon = _Daemon()
    target = ConnectionTarget(
        connection_id=UUID(int=43),
        name="alice@dev",
        user="ALICE",
        system_name="DEV",
        server=DaemonServer(
            host="127.0.0.1",
            port=daemon.port,
            user="ALICE",
            password=SecretStr("pw"),
            tls=False,
        ),
        jdbc_options={"access": "read call"},
        access="read call",
        pool_key=f"conn:{UUID(int=43)}:v1",
        owner="test",
    )
    monkeypatch.setattr(
        mp_mod, "resolve_target", lambda *a, **k: Resolved(target, "agent")
    )
    # No built-in connection or source to check: the target above stands in
    # for the agent's connection.
    monkeypatch.setattr(guard_mod, "conversion_refusal", lambda *a, **k: None)
    monkeypatch.setattr(guard_mod, "_conversion_refusal", lambda *a, **k: None)
    monkeypatch.setattr(guard_mod, "_toolbox_refusal", lambda *a, **k: (None, {}))
    reader = Agent(
        id="reader",
        name="reader",
        model=_Scripted([[LIST_SCHEMAS] * 2]),
        tools=[IBMiToolkit()],
    )
    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment([reader], [], [], [], {}, []),
    )
    served: SimpleNamespace = serve()
    _forget_account(served.engine)
    served.client.app.state.internal_service_token = INTERNAL_TOKEN
    served.member = _join(served.client, served.admin, "devuser")
    with served.engine.connect() as conn:
        served.member_id = str(
            conn.execute(
                text("SELECT id FROM ixora.principals WHERE name = 'devuser'")
            ).scalar_one()
        )
    yield served
    _forget_account(served.engine)


def _forget_account(engine: Any) -> None:
    """Remove the service account a test mints: the app fixture leaves agno's
    service-account table alone."""
    with engine.begin() as conn:
        conn.execute(
            text("DELETE FROM ai.agno_service_accounts WHERE name = :name"),
            {"name": ACCOUNT},
        )


@pytest.mark.parametrize("owner", ["devuser", f"sa:{ACCOUNT}"])
def test_a_schedules_run_is_charged_to_the_schedules_owner(
    app_with_tools: SimpleNamespace, charged: list[str | None], owner: str
) -> None:
    """The schedule is the member's, or their service account's: an
    account's runs are charged to its owner, as its requests are."""
    served = app_with_tools
    client: TestClient = served.client
    headers = served.member
    if owner.startswith("sa:"):
        minted = client.post(
            "/auth/service-accounts",
            json={
                "name": owner.removeprefix("sa:"),
                "role": "member",
                "allow_privileged": True,
            },
            headers=served.member,
        )
        assert minted.status_code == 201, minted.text
        headers = {"Authorization": f"Bearer {minted.json()['token']}"}
    created = client.post(
        "/schedules",
        json={
            "name": "nightly-catalog",
            "endpoint": "/agents/reader/runs",
            "payload": {"message": "go"},
        },
        headers=headers,
    )
    assert created.status_code in (200, 201), created.text
    with served.engine.connect() as conn:
        row = dict(
            conn.execute(
                text("SELECT * FROM ai.agno_schedules WHERE id = :id"),
                {"id": created.json()["id"]},
            )
            .mappings()
            .one()
        )
    assert row["user_id"] == owner
    from agno.db.schemas.scheduler import Schedule

    executor = ScheduleExecutor(
        base_url=str(client.base_url),
        internal_service_token=INTERNAL_TOKEN,
        poll_interval=1,
    )
    executor._client = _Bridge(client)  # type: ignore[assignment]
    fired = asyncio.run(executor._call_endpoint(Schedule.from_dict(row)))

    assert fired["status"] == "success", fired
    assert charged == [served.member_id] * 2


def test_a_company_tasks_run_is_charged_to_the_tasks_owner(
    app_with_tools: SimpleNamespace, charged: list[str | None]
) -> None:
    """A member writes the Task; an admin readies and starts it (a member
    cannot); the run is the member's."""
    served = app_with_tools
    client: TestClient = served.client
    admin = served.admin
    goal = client.post("/company/goals", json={"name": "Order desk"}, headers=admin)
    assert goal.status_code == 201, goal.text
    project = client.post(
        "/company/projects",
        json={"goal_id": goal.json()["id"], "name": "Holds cleanup"},
        headers=admin,
    )
    assert project.status_code == 201, project.text
    active = client.post(
        f"/company/projects/{project.json()['id']}/transitions",
        json={"target": "active", "reason": "approved"},
        headers=admin,
    )
    assert active.status_code == 200, active.text
    task = client.post(
        "/company/tasks",
        json={
            "goal_id": goal.json()["id"],
            "project_id": project.json()["id"],
            "title": "List the schemas",
            "brief": "List the schemas.",
        },
        headers=served.member,
    )
    assert task.status_code == 201, task.text
    task_id = task.json()["id"]
    ready = client.post(
        f"/company/tasks/{task_id}/transitions",
        json={
            "target": "ready",
            "executor_type": "agent",
            "executor_id": "reader",
            "reason": "go",
        },
        headers=admin,
    )
    assert ready.status_code == 200, ready.text
    started = client.post(
        f"/company/tasks/{task_id}/runs", json={"attempt": 1}, headers=admin
    )
    assert started.status_code == 202, started.text
    job = _completed(served.engine, started.json()["run_id"])

    assert job.status == "completed"
    assert job.user_id == "devuser"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and len(charged) < 2:
        time.sleep(0.05)
    assert charged == [served.member_id] * 2
