"""An approval does not change the arguments of the call it approves
(``runtime.guard``)."""

from __future__ import annotations

from typing import Any

import pytest
from agno.run.approval import EDITED_TOOL_ARGS_KEY
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from runtime.guard import RunGuardMiddleware


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()

    @app.post("/approvals/{approval_id}/resolve")
    async def _resolve(approval_id: str, request: Request) -> dict[str, Any]:
        return await request.json()

    app.add_middleware(RunGuardMiddleware)
    return TestClient(app)


@pytest.mark.parametrize(
    "body",
    [
        {"status": "approved"},
        {"status": "rejected", "resolution_data": {"note": "use QGPL"}},
        {"status": "approved", "resolution_data": {"values": {"library": "QGPL"}}},
    ],
)
def test_a_decision_and_its_answers_pass(
    client: TestClient, body: dict[str, Any]
) -> None:
    response = client.post("/approvals/a1/resolve", json=body)

    assert (response.status_code, response.json()) == (200, body)


def test_edited_arguments_are_refused(client: TestClient) -> None:
    edits = {"call-1": {"sql": "DROP TABLE ORDERS"}}

    response = client.post(
        "/approvals/a1/resolve",
        json={
            "status": "approved",
            "resolution_data": {EDITED_TOOL_ARGS_KEY: edits},
        },
    )

    assert response.status_code == 400
    assert response.json()["error_id"] == "tool_args_not_editable"
