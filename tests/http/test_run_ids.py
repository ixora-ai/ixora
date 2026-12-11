"""A caller cannot choose a run's id (N4).

agno passes every undeclared form field of ``POST /{agents|teams|workflows}/
{id}/runs`` to the run (``get_request_kwargs``), ``run_id`` included, and keeps
it (``run_id = run_id or uuid4()``). A run row is stored on its ``run_id``
alone, so a chosen id overwrote another user's run row, or a Company Task's
predictable next one. ``runtime.guard`` adds ``run_id`` to the options agno
drops from a caller's form.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth.principals import Principal
from tests.http.conftest import Callers

ORDERS = "order-status"
MEMBER = Principal(uuid4(), "mallory", "member", False, credential_id=str(uuid4()))


@pytest.fixture
def client(
    build: Callable[..., FastAPI], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> TestClient:
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )
    return TestClient(build(agents=[Agent(id=ORDERS, name=ORDERS)]))


def test_a_members_run_id_form_field_does_not_reach_the_run(
    client: TestClient, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    async def arun(self: Agent, *args: Any, **kwargs: Any) -> RunOutput:
        seen.update(kwargs)
        return RunOutput(
            run_id=kwargs.get("run_id") or "server-chosen",
            session_id=kwargs.get("session_id"),
            status=RunStatus.completed,
            content="ok",
        )

    import runtime.guard

    # ixora's slot-binding check reads Postgres; a code agent has no slots.
    monkeypatch.setattr(runtime.guard, "_conversion_refusal", lambda *a, **k: None)
    monkeypatch.setattr(Agent, "arun", arun)
    victims_run = str(uuid4())

    response = client.post(
        f"/agents/{ORDERS}/runs",
        data={"message": "guesses", "stream": "false", "run_id": victims_run},
        headers=callers.headers(MEMBER),
    )

    assert response.status_code == 200, response.text
    assert seen.get("run_id") != victims_run
