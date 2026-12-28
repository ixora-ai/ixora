"""``POST /eval-runs`` and ``POST /eval-suites`` may name only a catalog model
(``runtime.guard``)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import runtime.guard as guard_mod
from runtime.guard import RunGuardMiddleware


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(guard_mod, "catalog_model_ids", lambda: ["openai:gpt-4o"])
    app = FastAPI()

    @app.post("/eval-runs")
    @app.post("/eval-suites")
    async def _eval(request: Request) -> dict[str, Any]:
        return await request.json()

    app.add_middleware(RunGuardMiddleware)
    return TestClient(app)


@pytest.mark.parametrize(
    "body",
    [
        {"agent_id": "a", "input": "hi"},
        {"agent_id": "a", "input": "hi", "model_id": "gpt-4o"},
        {
            "agent_id": "a",
            "input": "hi",
            "model_id": "GPT-4o",
            "model_provider": "OpenAI",
        },
    ],
)
def test_a_catalog_model_or_none_passes(
    client: TestClient, body: dict[str, Any]
) -> None:
    response = client.post("/eval-runs", json=body)

    assert response.status_code == 200
    assert response.json() == body


def test_a_model_outside_the_catalog_is_refused(client: TestClient) -> None:
    response = client.post(
        "/eval-runs",
        json={
            "agent_id": "a",
            "input": "hi",
            "model_id": "gpt-5-pro",
            "model_provider": "openai",
        },
    )

    assert response.status_code == 400
    assert response.json()["error_id"] == "model_not_in_catalog"
    assert "openai:gpt-5-pro" in response.json()["detail"]


def _suite(**judge: str) -> dict[str, Any]:
    plain = {"name": "one", "input": "hi", "agent_id": "a", "criteria": "is kind"}
    return {"name": "suite", "cases": [plain, {**plain, "name": "two", **judge}]}


@pytest.mark.parametrize(
    "judge",
    [{}, {"judge_model_id": "gpt-4o", "judge_model_provider": "OpenAI"}],
)
def test_a_suite_with_a_catalog_judge_or_none_passes(
    client: TestClient, judge: dict[str, str]
) -> None:
    response = client.post("/eval-suites", json=_suite(**judge))

    assert response.status_code == 200
    assert response.json() == _suite(**judge)


def test_a_suites_judge_outside_the_catalog_is_refused(client: TestClient) -> None:
    body = _suite(judge_model_id="gpt-5-pro", judge_model_provider="openai")

    response = client.post("/eval-suites", json=body)

    assert response.status_code == 400
    assert response.json()["error_id"] == "model_not_in_catalog"
    assert "openai:gpt-5-pro" in response.json()["detail"]
