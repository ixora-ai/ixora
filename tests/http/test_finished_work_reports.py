"""agno 3.3's finished-work report (``agno.os.manager.finished_work``), on
the app ``app.factory.create_agent_os`` builds in token mode with Company on,
through agno's ``AuthMiddleware``, the caller middleware and the run guard.

When a background run Ixora Assistant started (``start_background_run``)
ends, AgentOS posts a run of Ixora Assistant to its own run route, with its
internal token, the person's saved authority and the person as the owner.
That run reports the result in the person's conversation.

agno sends a report only when the manager model's exact class is one it
lists (``agno.os.manager.linked_work._DELIVERED_TO``). The scripted model is
not, so each test adds the scripted class to that list: the model then gets
the linked-work block and the report exactly as a listed provider would.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import QueueConfig
from agno.team import Team
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runtime.models as models_mod
from app.assistant_approvals import APPROVAL_TOOLS
from auth.principals import Principal
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_assistant_approvals import _Driven
from tests.http.test_company import COMPANY, _os

MEMBER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))


@pytest.mark.parametrize("person", [MEMBER, ADMIN], ids=["member", "admin"])
def test_a_finished_background_run_gets_a_report_in_the_same_conversation(
    build: Callable[..., FastAPI],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
    person: Principal,
) -> None:
    """The report run enters as the person through the scheduler loopback,
    passes the caller middleware and the run guard (202), runs in agno's
    queue worker under the person's own authority, and completes in the
    conversation that started the work, owned by the person."""
    import agno.os.utils as os_utils
    import app.factory as factory
    import auth.principals as principals_mod
    import runtime.guard as guard
    from agno.db.schemas.scheduler import FINISHED_WORK_REPORT_METADATA_KEY
    from agno.job_queue.store import InMemoryQueueStore
    from agno.os.manager import finished_work, linked_work

    from runtime.resolve import run_caller

    monkeypatch.setattr(principals_mod, "get_principal_service", lambda: callers.store)
    store = InMemoryQueueStore()
    monkeypatch.setattr(
        factory, "QueueConfig", lambda **kwargs: QueueConfig(**kwargs, db=store)
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    # The scripted model counts as a listed provider (see module docs).
    monkeypatch.setattr(
        linked_work,
        "_DELIVERED_TO",
        linked_work._DELIVERED_TO | {(_Driven.__module__, _Driven.__qualname__)},
    )
    monkeypatch.setattr(finished_work, "SETTLE_SECONDS", 0.0)

    # Every answer AgentOS's own run routes gave the report.
    answers: list[tuple[str, int, str]] = []
    enter = os_utils.enter_run_route

    async def entered(
        app: Any, authority: Any, method: str, path: str, **kw: Any
    ) -> Any:
        response = await enter(app, authority, method, path, **kw)
        answers.append((path, response.status_code, response.text))
        return response

    monkeypatch.setattr(os_utils, "enter_run_route", entered)
    # Who the run guard saw for each run of Ixora Assistant, and its answer.
    guarded: list[tuple[Principal | None, Any]] = []
    refusal = guard._run_refusal

    def seen(kind: str, component_id: str, principal: Any, request: Any) -> Any:
        answer = refusal(kind, component_id, principal, request)
        if component_id == "superagent":
            guarded.append((principal, answer))
        return answer

    monkeypatch.setattr(guard, "_run_refusal", seen)

    team = Team(
        id="order-desk",
        name="order-desk",
        members=[Agent(id="clerk", name="clerk", model=_Driven([]))],
        model=_Driven([]),
    )
    app = build(teams=[team], **{**COMPANY, "scheduler": False})
    app.state.internal_service_token = INTERNAL_TOKEN
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Driven(
        [
            [
                (
                    "start_background_run",
                    {
                        "component_type": "team",
                        "component_id": "order-desk",
                        "message": "go",
                    },
                )
            ]
        ]
    )
    # (is a report, the run's user_id, the run's caller for a default
    # connection, the tools and members it is offered)
    reports: list[tuple[bool, Any, Any, set[str], Any]] = []

    def record(run_context: Any) -> None:
        metadata = run_context.metadata or {}
        reports.append(
            (
                FINISHED_WORK_REPORT_METADATA_KEY in metadata,
                run_context.user_id,
                run_caller(run_context.user_id, metadata),
                {f.name for f in run_context.tools or []},
                run_context.members,
            )
        )

    manager.team.pre_hooks = [*(manager.team.pre_hooks or []), record]
    headers = callers.headers(person)
    db = manager.team.db

    def report_rows(session_id: str) -> list[dict[str, Any]]:
        rows = db.get_runs(session_id=session_id, deserialize=False)
        rows = rows[0] if isinstance(rows, tuple) else rows
        return [
            r
            for r in rows or []
            if FINISHED_WORK_REPORT_METADATA_KEY
            in ((r.get("run_data") or {}).get("metadata") or {})
        ]

    with TestClient(app) as client:
        assert app.state.queue_worker is not None
        ran = client.post(
            "/teams/superagent/runs",
            data={"message": "go", "stream": "false"},
            headers=headers,
        )
        assert ran.status_code == 200, ran.text
        session_id = ran.json()["session_id"]
        receipt = model.last("start_background_run")
        assert receipt["started"] is True, receipt
        # The report reads the work it reports on.
        model.script = [[("check_background_run", {"run_id": receipt["run_id"]})]]

        done: list[dict[str, Any]] = []
        for _ in range(1200):
            done = [
                r
                for r in report_rows(session_id)
                if str(r.get("status")).upper().endswith("COMPLETED")
            ]
            if done:
                break
            time.sleep(0.05)
        assert done, f"no finished-work report completed: {answers}"

        # AgentOS posted the report to Ixora Assistant's run route, and
        # nothing in Ixora refused it.
        assert [a[:2] for a in answers if a[0] == "/teams/superagent/runs"] == [
            ("/teams/superagent/runs", 202)
        ], answers
        # The person's chat turn, then the report: the report entered as the
        # person through the scheduler loopback, never as an admin.
        (_, chat_answer), (entered_as, report_answer) = guarded
        assert chat_answer is None and report_answer is None
        assert entered_as is not None
        assert (entered_as.name, entered_as.via, entered_as.is_admin) == (
            person.name,
            "__scheduler__",
            False,
        )
        [row] = done
        assert row["session_id"] == session_id
        assert row["team_id"] == "superagent"
        assert row["user_id"] == person.name
        # The chat turn and the report, each the person's own run of Ixora
        # Assistant: the report's caller is the same as the chat turn's.
        assert [r[:2] for r in reports] == [
            (False, person.name),
            (True, person.name),
        ]
        callers_of = [(c.id, c.name, c.via) for _, _, c, _, _ in reports]
        assert callers_of == [(person.id, person.name, None)] * 2
        # What keeps the report harmless is agno's read-only boundary: no
        # member, only tools that read, none of Ixora's approval tools.
        _, _, _, tools, members = reports[1]
        assert members == []
        assert "check_background_run" in tools
        assert tools <= finished_work.READ_TOOLS
        assert not tools & {t.name for t in APPROVAL_TOOLS}
        # The report's read of the run passed Ixora's checks.
        shown = model.last("check_background_run")
        assert shown["status"] == "COMPLETED", shown

        # The person reads the report in their own conversation.
        listed = client.get(
            f"/sessions/{session_id}/runs", params={"type": "team"}, headers=headers
        )
        assert listed.status_code == 200, listed.text
        assert row["run_id"] in [r["run_id"] for r in listed.json()]
