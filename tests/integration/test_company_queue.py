"""Company OS and the durable run queue, end to end on Postgres.

The app is the one ``app.factory.create_agent_os`` builds for ``app.main`` in
token mode, with Company and the durable queue on (the scheduler off, so no
schedule fires during a test), over the test database, with its lifespan
running: the queue worker claims jobs from ``ai.agno_jobs``. One code agent,
``catalog``, runs on a stand-in model, so runs complete without a provider;
its pre-hook records the caller a tool call would resolve its connection
for (:func:`runtime.resolve.run_caller`).

- A member's background run is accepted as a committed job, claimed and run
  by the worker, and the worker sees the member as its caller.
- ``POST /company/setup`` creates the Product with its Routine, which lists
  as a Company Routine and as a schedule on Mini Agent.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.registry import Registry
from agno.registry._reserved import MINI_AGENT_ID
from fastapi.testclient import TestClient
from sqlalchemy import text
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
def served(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[SimpleNamespace]:
    """The app.main app over the test database, its admin's access token,
    and what the code agent's pre-hook recorded."""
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
    from db.migrate import ensure_company_tables
    from runtime.guard import RunGuardMiddleware
    from runtime.resolve import run_caller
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
    monkeypatch.setattr(agents_mod, "_code_components", {})
    monkeypatch.setattr(models_mod, "_followers", [])
    echo = _Echo()
    monkeypatch.setattr(factory, "create_registry", lambda: Registry(models=[echo]))
    callers: list[Any] = []

    def record(run_context: Any) -> None:
        callers.append(run_caller(run_context.user_id, run_context.run_id))

    monkeypatch.setattr(
        factory,
        "load_deployment",
        lambda path: Deployment(
            [Agent(id="catalog", name="catalog", model=echo, pre_hooks=[record])],
            [],
            [],
            [],
            {},
            [],
        ),
    )
    service = PrincipalService(bound_engine)
    monkeypatch.setattr(caller, "get_principal_service", lambda: service)
    _forget(bound_engine)
    ensure_company_tables()  # what the boot creates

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
    app = agent_os.get_app()
    factory.ungate_disabled_paths(app)
    key = generate_token()
    service.ensure_bootstrap_admin(hash_token(key))
    try:
        with TestClient(app, base_url="http://localhost:8000") as client:
            signed = client.post("/auth/token", headers=_bearer(key))
            assert signed.status_code == 200, signed.text
            yield SimpleNamespace(
                client=client,
                admin=_bearer(signed.json()["access_token"]),
                callers=callers,
                engine=bound_engine,
            )
    finally:
        issuer.signing_keys.cache_clear()
        _forget(bound_engine)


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
    [caller] = served.callers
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
