"""Company OS and the durable run queue, end to end on Postgres.

The app is the one ``app.factory.create_agent_os`` builds for ``app.main`` in
token mode, with Company and the durable queue on (the scheduler off, so no
schedule fires during a test), over the test database, with its lifespan
running: the queue worker claims jobs from ``ai.agno_jobs``. One code agent,
``catalog``, and one code team, ``crew``, whose member ``crew-member`` it
delegates to, run on stand-in models, as does Mini Agent, so runs complete
without a provider; the agents' pre-hook records the caller a tool call
would resolve its connection for (:func:`runtime.resolve.run_caller`).

- A member's background run is accepted as a committed job, claimed and run
  by the worker, and the worker sees the member as its caller; so does the
  member agent a queued team run delegates to.
- A job carries the instance id (``IXORA_SYSTEM_ID``), which a worker of
  another instance on the same database does not claim.
- ``POST /company/setup`` creates the Product with its Routine, which lists
  as a Company Routine and as a schedule on Mini Agent.
- A ready Task started through ``POST /company/tasks/{id}/runs`` is a job on
  Mini Agent that the worker runs to ``in_review``, in token mode (an
  admin's start; a member's is refused) and in none mode.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.registry import Registry
from agno.registry._reserved import MINI_AGENT_ID
from agno.team import Team
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, Table, text
from sqlalchemy.engine import Engine

PASSWORD = "correct horse battery"
_AGNO_TABLES = (
    "agno_sessions",
    "agno_runs",
    "agno_jobs",
    "agno_schedules",
    "agno_schedule_runs",
    "agno_company_products",
    "agno_company_products_details",
    "agno_company_sources",
    "agno_company_projects",
    "agno_company_tasks",
)


class _Echo(Model):
    """Answers every call with ``ECHO`` and calls no tool."""

    def __init__(self) -> None:
        super().__init__(id="echo", name="Echo", provider="Echo")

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


class _Delegate(Model):
    """Delegates the first turn to ``crew-member``, then answers ``DONE``."""

    def __init__(self) -> None:
        super().__init__(id="delegate", name="Delegate", provider="Delegate")

    def _next(self, messages: Any) -> ModelResponse:
        if any(getattr(m, "role", None) == "tool" for m in messages or []):
            return ModelResponse(role="assistant", content="DONE")
        call = {"member_id": "crew-member", "task": "list the catalog"}
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": "call_delegate",
                    "type": "function",
                    "function": {
                        "name": "delegate_task_to_member",
                        "arguments": json.dumps(call),
                    },
                }
            ],
        )

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next(kwargs.get("messages", args[0] if args else None))

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next(kwargs.get("messages", args[0] if args else None))

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _forget(engine: Engine) -> None:
    with engine.begin() as conn:
        for table in _AGNO_TABLES:
            name = f"ai.{table}"
            if conn.execute(
                text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}
            ).scalar_one():
                conn.execute(text(f"DELETE FROM {name}"))


@pytest.fixture
def serve(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Callable[..., SimpleNamespace]]:
    """``serve(mode="token", system_id="")``: the app.main app over the test
    database in that auth mode, a client inside its lifespan, its admin's
    headers (none in none mode), and what the agents' pre-hook recorded."""
    import app.factory as factory
    import auth.caller as caller
    import auth.principals as principals_mod
    import auth.router as router_mod
    import config
    import runtime.agents as agents_mod
    import runtime.models as models_mod
    from app.manifest.guard import DefinitionGuardMiddleware
    from app.packs import Deployment
    from auth import issuer
    from auth.principals import PrincipalService, generate_token, hash_token
    from auth.rate_limit import RateLimiter
    from db.migrate import ensure_company_tables
    from runtime.guard import RunGuardMiddleware
    from runtime.resolve import run_caller
    from vault.keyring import create_key_file

    create_key_file(tmp_path / "vault.key")
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(tmp_path / "vault.key"))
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
    monkeypatch.setattr(agents_mod, "_code_components", {})
    monkeypatch.setattr(models_mod, "_followers", [])
    echo = _Echo()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[echo]))
    callers: list[Any] = []

    def record(agent: Any, run_context: Any) -> None:
        callers.append((agent.id, run_caller(run_context.user_id)))

    crew = Team(
        id="crew",
        name="crew",
        model=_Delegate(),
        members=[
            Agent(id="crew-member", name="crew-member", model=echo, pre_hooks=[record])
        ],
    )
    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment(
            [Agent(id="catalog", name="catalog", model=echo, pre_hooks=[record])],
            [crew],
            [],
            [],
            {},
            [],
        ),
    )
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    # The worker rebuilds a queued run's caller outside the caller middleware.
    monkeypatch.setattr(principals_mod, "get_principal_service", lambda: service)
    _forget(bound_engine)
    ensure_company_tables()  # what the boot creates
    issuer.signing_keys.cache_clear()

    def _serve(mode: str = "token", system_id: str = "") -> SimpleNamespace:
        monkeypatch.setenv("IXORA_AUTH", mode)
        monkeypatch.setenv("IXORA_SYSTEM_ID", system_id)
        config.reload()
        base = factory.ixora_base_app()
        base.add_middleware(RunGuardMiddleware)
        base.add_middleware(DefinitionGuardMiddleware)
        base.add_middleware(caller.CallerMiddleware)
        agent_os, _ = factory.create_agent_os(
            name="AgentOS",
            deployment_config_path=None,
            tracing=False,
            company=True,
            durable_queue=True,
            base_app=base,
        )
        assert agent_os._mini_agent is not None
        agent_os._mini_agent.model = echo
        app = agent_os.get_app()
        factory.ungate_disabled_paths(app)
        client = stack.enter_context(TestClient(app, base_url="http://localhost:8000"))
        admin: dict[str, str] = {}
        if mode == "token":
            key = generate_token()
            service.ensure_bootstrap_admin(hash_token(key))
            signed = client.post("/auth/token", headers=_bearer(key))
            assert signed.status_code == 200, signed.text
            admin = _bearer(signed.json()["access_token"])
        return SimpleNamespace(
            client=client, admin=admin, callers=callers, engine=bound_engine
        )

    with ExitStack() as stack:
        try:
            yield _serve
        finally:
            issuer.signing_keys.cache_clear()
    _forget(bound_engine)


@pytest.fixture
def served(serve: Callable[..., SimpleNamespace]) -> SimpleNamespace:
    """The app in token mode."""
    return serve()


def _join(client: TestClient, admin: dict[str, str], name: str) -> dict[str, str]:
    code = client.post(
        "/auth/users", json={"name": name, "role": "member"}, headers=admin
    ).json()["code"]
    signed = client.post("/auth/login", json={"code": code, "password": PASSWORD})
    assert signed.status_code == 200, signed.text
    return _bearer(signed.json()["access_token"])


def test_a_background_run_is_a_job_the_worker_runs_as_its_submitter(
    served: SimpleNamespace,
) -> None:
    client: TestClient = served.client
    devuser = _join(client, served.admin, "devuser")

    accepted = client.post(
        "/agents/catalog/runs",
        data={"message": "list the catalog", "stream": "false", "background": "true"},
        headers=devuser,
    )
    assert accepted.status_code == 202, accepted.text
    run_id, session_id = accepted.json()["run_id"], accepted.json()["session_id"]

    with served.engine.connect() as conn:
        job = conn.execute(
            text("SELECT user_id FROM ai.agno_jobs WHERE id = :id"), {"id": run_id}
        ).one()
    assert job.user_id == "devuser"

    status = None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        run = client.get(
            f"/agents/catalog/runs/{run_id}",
            params={"session_id": session_id},
            headers=devuser,
        )
        status = run.json().get("status") if run.status_code == 200 else None
        if status in ("COMPLETED", "ERROR"):
            break
        time.sleep(0.2)
    assert status == "COMPLETED", run.text

    # The worker marks the job done after the run row.
    job_status = None
    while time.monotonic() < deadline and job_status != "completed":
        with served.engine.connect() as conn:
            job_status, attempt = conn.execute(
                text("SELECT status, attempt FROM ai.agno_jobs WHERE id = :id"),
                {"id": run_id},
            ).one()
        time.sleep(0.1)
    assert (job_status, attempt) == ("completed", 1)
    [(agent_id, caller)] = served.callers
    assert agent_id == "catalog"
    assert caller is not None and (caller.name, caller.via) == ("devuser", None)


def test_setup_creates_a_routine_on_mini_agent(served: SimpleNamespace) -> None:
    client: TestClient = served.client
    devuser = _join(client, served.admin, "devuser")
    body = {
        "name": "ACMEDEV operations",
        "purpose": "Watch the ACMEDEV system.",
        "sources": [{"type": "website", "reference": "https://www.ibm.com/docs/en/i"}],
        "routines": [
            {"name": "daily-summary", "template": "summary", "cron_expr": "0 9 * * *"}
        ],
    }

    refused = client.post("/company/setup", json=body, headers=devuser)
    assert refused.status_code == 403, refused.text
    created = client.post("/company/setup", json=body, headers=served.admin)
    assert created.status_code == 201, created.text

    routines = client.get("/company/routines", headers=devuser)
    assert routines.status_code == 200, routines.text
    [routine] = routines.json()["data"]
    assert routine["endpoint"] == f"/agents/{MINI_AGENT_ID}/runs"
    schedules = client.get("/schedules", headers=served.admin).json()["data"]
    assert [s["id"] for s in schedules if s.get("managed_by") == "company"] == [
        routine["id"]
    ]


def _job(engine: Engine, job_id: str) -> Any:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT status, attempt, user_id, component_type, component_id, "
                "deployment_id FROM ai.agno_jobs WHERE id = :id"
            ),
            {"id": job_id},
        ).one()


def _completed(engine: Engine, job_id: str) -> Any:
    """The job's row once the worker marks it completed (or the deadline
    passes)."""
    deadline = time.monotonic() + 30
    job = _job(engine, job_id)
    while job.status != "completed" and time.monotonic() < deadline:
        time.sleep(0.1)
        job = _job(engine, job_id)
    return job


def test_a_queued_team_runs_its_members_as_its_submitter(
    served: SimpleNamespace,
) -> None:
    """The member agent a queued team run delegates to has its own run id,
    and inherits the submitter as its caller from agno's saved authority."""
    client: TestClient = served.client
    devuser = _join(client, served.admin, "devuser")

    accepted = client.post(
        "/teams/crew/runs",
        data={"message": "go", "stream": "false", "background": "true"},
        headers=devuser,
    )
    assert accepted.status_code == 202, accepted.text
    job = _completed(served.engine, accepted.json()["run_id"])

    assert (job.status, job.component_type, job.component_id) == (
        "completed",
        "team",
        "crew",
    )
    [(agent_id, caller)] = served.callers
    assert agent_id == "crew-member"
    assert caller is not None and (caller.name, caller.via) == ("devuser", None)


def test_a_job_carries_its_instance_and_other_instances_leave_it(
    serve: Callable[..., SimpleNamespace],
) -> None:
    """Under IXORA_DB_ISOLATION=shared several instances share ai.agno_jobs:
    each instance's worker claims only the jobs submitted to it."""
    served = serve(system_id="prod")
    client: TestClient = served.client
    accepted = client.post(
        "/agents/catalog/runs",
        data={"message": "go", "stream": "false", "background": "true"},
        headers=served.admin,
    )
    assert accepted.status_code == 202, accepted.text
    job = _completed(served.engine, accepted.json()["run_id"])
    assert (job.status, job.deployment_id) == ("completed", "prod")

    # A job another instance submitted waits for that instance's worker.
    foreign = "00000000-0000-0000-0000-00000000f00d"
    jobs = Table("agno_jobs", MetaData(), schema="ai", autoload_with=served.engine)
    with served.engine.begin() as conn:
        row = dict(
            conn.execute(jobs.select().where(jobs.c.id == accepted.json()["run_id"]))
            .mappings()
            .one()
        )
        row.update(
            id=foreign,
            session_id=foreign,
            status="queued",
            attempt=0,
            deployment_id="default",
        )
        conn.execute(
            jobs.insert().values(**{k: v for k, v in row.items() if v is not None})
        )
    time.sleep(2.5)  # the worker polls every second
    assert _job(served.engine, foreign).status == "queued"


def _ready_task(client: TestClient, headers: dict[str, str]) -> str:
    """A ready Task in an active Project of a new Product."""
    product = client.post(
        "/company/products", json={"name": "Order desk"}, headers=headers
    )
    assert product.status_code == 201, product.text
    product_id = product.json()["id"]
    project = client.post(
        "/company/projects",
        json={"product_id": product_id, "name": "Holds cleanup"},
        headers=headers,
    )
    assert project.status_code == 201, project.text
    project_id = project.json()["id"]
    active = client.post(
        f"/company/projects/{project_id}/transitions",
        json={"target": "active", "reason": "approved"},
        headers=headers,
    )
    assert active.status_code == 200, active.text
    task = client.post(
        "/company/tasks",
        json={
            "product_id": product_id,
            "project_id": project_id,
            "title": "List held orders",
            "brief": "List the held orders.",
            "status": "ready",
        },
        headers=headers,
    )
    assert task.status_code == 201, task.text
    task_id: str = task.json()["id"]
    return task_id


def _runs_to_review(served: SimpleNamespace, headers: dict[str, str]) -> Any:
    """Start the ready Task; the job the worker runs, once done, and the
    Task's status."""
    client: TestClient = served.client
    task_id = _ready_task(client, headers)
    started = client.post(
        f"/company/tasks/{task_id}/runs", json={"attempt": 1}, headers=headers
    )
    assert started.status_code == 202, started.text
    job = _completed(served.engine, started.json()["run_id"])
    status = None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and status != "in_review":
        status = client.get(f"/company/tasks/{task_id}", headers=headers).json()[
            "status"
        ]
        time.sleep(0.2)
    return job, status


def test_a_task_runs_in_the_queue_on_mini_agent(served: SimpleNamespace) -> None:
    """Token mode: agno's in-process request carries the internal token past
    the caller middleware and the run guard; the worker runs Mini Agent and
    the Task waits for review. A member cannot start a Task."""
    client: TestClient = served.client
    devuser = _join(client, served.admin, "devuser")
    task_id = _ready_task(client, served.admin)
    refused = client.post(
        f"/company/tasks/{task_id}/runs", json={"attempt": 1}, headers=devuser
    )
    assert refused.status_code == 403, refused.text

    job, status = _runs_to_review(served, served.admin)

    assert (job.status, job.component_id) == ("completed", MINI_AGENT_ID)
    assert status == "in_review"


def test_a_task_runs_in_the_queue_without_auth(
    serve: Callable[..., SimpleNamespace],
) -> None:
    """None mode: agno's in-process request has the ASGI transport's Host,
    which the internal token exempts from the loopback check."""
    served = serve(mode="none")

    job, status = _runs_to_review(served, {})

    assert (job.status, job.component_id) == ("completed", MINI_AGENT_ID)
    assert status == "in_review"
