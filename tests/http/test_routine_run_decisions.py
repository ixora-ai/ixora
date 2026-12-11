"""Ixora Assistant's ``run_routine`` (agno 3.3.1) on the app
``app.factory.create_agent_os`` builds with Company on. The tool runs a
Routine through the handler agno publishes on the AgentOS
(``_routine_api_trigger``), not over HTTP.

- A member who runs another person's Routine is refused ``not_owner``, and
  the refusal has one denied row for the Routine's trigger route with Ixora
  Assistant's mark.
- A role that runs Ixora Assistant but lacks ``routines:write``: the tool
  refuses before any handler, and that refusal has one denied row naming
  the scopes the tool names.
"""

from __future__ import annotations

from types import SimpleNamespace

from agno.os.authz import Authorization
from fastapi import FastAPI

from app.assistant_decisions import ASSISTANT
from auth.roles import TEMPLATES, role_slug
from tests.fakes.audit_sink import RecordingSink
from tests.http.conftest import Callers
from tests.http.test_company_access import (
    MEMBER,
    OTHER,
    _Company,
    _records,
    _tool_results,
    company,  # noqa: F401 (fixture)
)

TRIGGER = ["routines:write", "schedules:write"]


def _ready(app: FastAPI) -> RecordingSink:
    """A recording sink, and a scheduler that keeps the run ``run_routine``
    starts (the tool answers ``Scheduler is not running`` without one)."""
    sink = RecordingSink()
    app.state.authz_audit = sink
    app.state.scheduler_poller = SimpleNamespace(track=lambda run: None)
    return sink


def _rows(
    sink: RecordingSink,
) -> list[tuple[str, str | None, str, list[str], str | None]]:
    return [row for row in sink.decisions() if row[2].endswith(ASSISTANT)]


def test_a_member_running_another_persons_routine_is_refused_and_recorded(
    company: FastAPI,  # noqa: F811
    callers: Callers,
) -> None:
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["routine"]
    sink = _ready(company)

    [result] = _tool_results(
        company, callers.headers(MEMBER), [("run_routine", {"routine": theirs["id"]})]
    )

    assert result == "Not done: Only this Routine's owner or an admin may change it."
    assert _rows(sink) == [
        (
            "access.denied",
            "devuser",
            f"POST /company/routines/{theirs['id']}/trigger {ASSISTANT}",
            TRIGGER,
            "not_owner",
        )
    ]
    runs = _Company(company, callers, OTHER).call(
        "GET", f"/routines/{theirs['id']}/runs"
    )
    assert runs.json()["data"] == []


def test_run_routine_refused_for_a_missing_scope_is_recorded(
    company: FastAPI,  # noqa: F811
    callers: Callers,
    roles: Authorization,
) -> None:
    mine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]
    template = TEMPLATES["member"]
    roles.set_role_scopes(
        role_slug(template.name),
        [s for s in template.scopes if s != "routines:write"],
        name=template.name,
    )
    sink = _ready(company)

    [result] = _tool_results(
        company, callers.headers(MEMBER), [("run_routine", {"routine": mine["id"]})]
    )

    assert result.startswith("Not done: to run"), result
    assert "routines:write" in result
    assert _rows(sink) == [
        (
            "access.denied",
            "devuser",
            f"POST /company/routines/{mine['id']}/trigger {ASSISTANT}",
            TRIGGER,  # the scopes agno's tool names in its refusal
            None,
        )
    ]
