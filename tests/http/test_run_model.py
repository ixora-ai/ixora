"""A run's own model, through agno's real run route (``POST /agents/{id}/runs``).

The run guard reads the form field ``model``, takes it out of the body, and
``app._agent_load`` puts the model on the agent copy agno builds for the
request. A pre-hook on the agent records what the run sees, then stops it
before any model call.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from agno.agent import Agent
from agno.exceptions import InputCheckError
from agno.models.openai import OpenAIChat
from agno.os import AgentOS
from fastapi.testclient import TestClient

import app._agent_load  # noqa: F401  — installs the run-model patch
import runtime.guard as guard_mod
import runtime.models as models_mod
from runtime.guard import RunGuardMiddleware


@pytest.fixture
def seen() -> list[tuple[str, list[str]]]:
    """Per run: the model id the agent ran with, and the extra run kwargs."""
    return []


@pytest.fixture
def agent(seen: list[tuple[str, list[str]]]) -> Agent:
    def record(agent: Agent, **kwargs: Any) -> None:
        seen.append((agent.model.id, sorted(kwargs)))  # type: ignore[union-attr]
        raise InputCheckError("stopped before the model call")

    return Agent(
        id="probe",
        name="probe",
        model=OpenAIChat(id="agents-own"),
        pre_hooks=[record],
        telemetry=False,
    )


@pytest.fixture
def client(agent: Agent, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("IXORA_AUTH", "none")
    # No ixora wiring for the probe: the guard leaves the run to agno.
    monkeypatch.setattr(
        guard_mod,
        "get_bindings_service",
        lambda: SimpleNamespace(for_caller=lambda agent_id, caller, user_id: None),
    )
    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: ["openai:per-run"])
    monkeypatch.setattr(
        models_mod, "build_model", lambda model_id: OpenAIChat(id="per-run")
    )
    app = AgentOS(agents=[agent], telemetry=False).get_app()
    app.add_middleware(RunGuardMiddleware)
    return TestClient(app)


def test_the_run_uses_its_model_and_the_agent_keeps_its_own(
    client: TestClient, agent: Agent, seen: list[tuple[str, list[str]]]
) -> None:
    form = {"message": "hi", "stream": "false", "extra": "x"}

    picked = client.post("/agents/probe/runs", data={**form, "model": "openai:per-run"})
    plain = client.post("/agents/probe/runs", data=form)

    assert (picked.status_code, picked.json()["model"]) == (200, "per-run")
    assert (plain.status_code, plain.json()["model"]) == (200, "agents-own")
    # agno hands every extra form field to the run (``extra``); ``model`` is
    # taken out before it reads the form.
    assert [model for model, _ in seen] == ["per-run", "agents-own"]
    assert all("extra" in kwargs and "model" not in kwargs for _, kwargs in seen)
    assert agent.model.id == "agents-own"  # type: ignore[union-attr]


def test_a_model_outside_the_catalog_never_reaches_agno(
    client: TestClient, seen: list[tuple[str, list[str]]]
) -> None:
    resp = client.post(
        "/agents/probe/runs",
        data={"message": "hi", "stream": "false", "model": "openai:gpt-x"},
    )
    assert resp.status_code == 400
    assert resp.json()["error_id"] == "model_not_in_catalog"
    assert seen == []
