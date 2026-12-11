"""Who may change a Company record (``app.company_access``), and the
bindings a member's Company run uses (``runtime.guard``), on the app
``app.factory.create_agent_os`` builds in token mode with Company on.

- A member creates Goals, Projects, Tasks and Routines and changes their
  own; another member's or an admin's are refused ``403 not_owner``, over REST
  and through Ixora Assistant's tools alike. An admin changes any. Only an
  admin writes the company wiki.
- A Task run starts, a Task's run is cancelled, and a Task's question is
  answered, only by the Task's owner or an admin.
- Only an admin adds, edits or restores a Source read from the server's
  disk, or a GitHub or Slack Source; an edit is checked against the stored
  Source and the reference it sets.
- A new Routine keeps auto-accept off unless the request that creates it
  sets it, and no one binds a Routine to a service account.
- Every CompanyManager write and every in-process Routine or schedule
  handler agno publishes is checked by Ixora or listed with the reason it
  is not.
- A member's Company run uses the agent's bindings, whoever owns the bound
  connection; an unbound slot is ``409 bindings_required``. An admin's
  Company run, and a plain schedule, use the same bindings.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from agno.agent import Agent
from agno.os import AgentOS
from agno.os.authz.provider import AuthorizationContext
from fastapi import FastAPI
from fastapi.testclient import TestClient

import auth.principals
import runtime.models as models_mod
from app.company_access import NotOwner
from auth.context import current_principal
from auth.principals import Principal
from auth.roles import TEMPLATES
from tests.http.conftest import INTERNAL_TOKEN, Callers
from tests.http.test_company import _chat, _os, _reached, _Scripted

MEMBER = Principal(uuid4(), "devuser", "member", False, credential_id=str(uuid4()))
OTHER = Principal(uuid4(), "opsuser", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
COMPANY = {
    "scheduler": True,
    "scheduler_base_url": "http://127.0.0.1:8000",
    "company": True,
    "durable_queue": True,
}


@pytest.fixture
def company(
    build: Callable[..., FastAPI],
    callers: Callers,
    monkeypatch: pytest.MonkeyPatch,
) -> FastAPI:
    # Service-account tokens resolve through the in-memory verifier.
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )
    monkeypatch.setattr(models_mod, "_followers", [])
    # runtime.resolve reads a person's stored role from the principal store.
    monkeypatch.setattr(auth.principals, "get_principal_service", lambda: callers.store)
    app = build(agents=[Agent(id="ibmi-agent", name="ibmi-agent")], **COMPANY)
    app.state.internal_service_token = INTERNAL_TOKEN
    for principal in (MEMBER, OTHER, ADMIN):
        callers.headers(principal)  # registers each person
    return app


class _Company:
    """REST calls to ``/company`` as one caller."""

    def __init__(
        self,
        app: FastAPI,
        callers: Callers,
        principal: Principal,
        scopes: list[str] | None = None,
    ) -> None:
        self.client = TestClient(app)
        self.headers = callers.headers(principal, scopes)

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self.client.request(
            method, f"/company{path}", json=body, headers=self.headers
        )

    def made(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = self.call("POST", path, body)
        assert response.status_code == 201, response.text
        made: dict[str, Any] = response.json()
        return made


def _records(company: _Company, name: str) -> dict[str, dict[str, Any]]:
    """A Goal with a Project, a Task, a Routine and a Source, all
    ``company``'s."""
    goal = company.made("/goals", {"name": name})
    project = company.made("/projects", {"goal_id": goal["id"], "name": "Holds"})
    task = company.made(
        "/tasks",
        {"goal_id": goal["id"], "project_id": project["id"], "title": "Release"},
    )
    routine = company.made(
        "/routines",
        {
            "goal_id": goal["id"],
            "name": "daily",
            "template": "summary",
            "cron_expr": "0 9 * * *",
        },
    )
    source = company.made(
        "/sources",
        {
            "goal_id": goal["id"],
            "type": "website",
            "reference": "https://www.ibm.com/docs/en/i/7.5",
        },
    )
    return {
        "goal": goal,
        "project": project,
        "task": task,
        "routine": routine,
        "source": source,
    }


def _not_owner(response: Any) -> bool:
    return (
        response.status_code == 403 and response.json().get("error_id") == "not_owner"
    )


def _writes(records: dict[str, dict[str, Any]]) -> list[tuple[str, str, Any]]:
    """Every owner-checked REST write on ``records``."""
    goal, project = records["goal"]["id"], records["project"]["id"]
    task, routine = records["task"]["id"], records["routine"]["id"]
    return [
        ("PATCH", f"/goals/{goal}", {"name": "Renamed"}),
        (
            "PUT",
            f"/goals/{goal}/wiki/handover.md",
            {"content": "x", "expected_version": 0},
        ),
        (
            "POST",
            "/sources",
            {
                "goal_id": goal,
                "type": "website",
                "reference": "https://www.ibm.com/docs/en/i",
            },
        ),
        (
            "POST",
            "/routines",
            {"goal_id": goal, "name": "weekly", "template": "summary"},
        ),
        ("PATCH", f"/projects/{project}", {"name": "Renamed"}),
        (
            "POST",
            f"/projects/{project}/transitions",
            {"target": "active", "reason": "go"},
        ),
        ("PATCH", f"/tasks/{task}", {"title": "Renamed"}),
        ("POST", f"/tasks/{task}/context", {"kind": "task", "ref": task}),
        ("DELETE", f"/tasks/{task}/context/c1", None),
        ("POST", f"/tasks/{task}/transitions", {"target": "ready", "reason": "go"}),
        ("PATCH", f"/routines/{routine}", {"name": "renamed"}),
        ("POST", f"/routines/{routine}/pause", None),
        ("POST", f"/routines/{routine}/trigger", None),
        ("POST", f"/routines/{routine}/archive", None),
        (
            "PATCH",
            f"/sources/{records['source']['id']}",
            {"reference": "https://www.ibm.com/docs/en/i/7.4"},
        ),
        ("DELETE", f"/sources/{records['source']['id']}", None),
        ("DELETE", f"/tasks/{task}", None),
        ("DELETE", f"/projects/{project}", None),
        ("DELETE", f"/goals/{goal}", None),
    ]


# --------------------------------------------------------------------------
# REST
# --------------------------------------------------------------------------


def test_a_member_creates_company_records_and_owns_them(
    company: FastAPI, callers: Callers
) -> None:
    records = _records(_Company(company, callers, MEMBER), "Order desk")

    for kind in ("goal", "project", "task", "routine", "source"):
        assert records[kind]["user_id"] == "devuser", kind


def test_a_member_changes_their_own_records(company: FastAPI, callers: Callers) -> None:
    member = _Company(company, callers, MEMBER)
    records = _records(member, "Order desk")
    project, task = records["project"]["id"], records["task"]["id"]
    goal, routine = records["goal"]["id"], records["routine"]["id"]

    for method, path, body in (
        ("PATCH", f"/goals/{goal}", {"objective": "Holds"}),
        (
            "PUT",
            f"/goals/{goal}/wiki/handover.md",
            {"content": "x", "expected_version": 0},
        ),
        ("PATCH", f"/projects/{project}", {"name": "Holds 2"}),
        (
            "POST",
            f"/projects/{project}/transitions",
            {"target": "active", "reason": "go"},
        ),
        ("PATCH", f"/tasks/{task}", {"title": "Release 2"}),
        ("POST", f"/tasks/{task}/context", {"kind": "task", "ref": task}),
        ("PATCH", f"/routines/{routine}", {"name": "nightly"}),
        ("POST", f"/routines/{routine}/pause", None),
        ("POST", f"/routines/{routine}/archive", None),
        ("POST", f"/routines/{routine}/restore", None),
        ("DELETE", f"/tasks/{task}", None),
        ("POST", f"/tasks/{task}/restore", None),
    ):
        response = member.call(method, path, body)
        assert response.status_code in (200, 204), (method, path, response.text)


@pytest.mark.parametrize("owner", [ADMIN, OTHER], ids=["admin", "other-member"])
def test_a_member_cannot_change_someone_elses_records(
    company: FastAPI, callers: Callers, owner: Principal
) -> None:
    records = _records(_Company(company, callers, owner), "Order desk")
    member = _Company(company, callers, MEMBER)

    for method, path, body in _writes(records):
        response = member.call(method, path, body)
        assert _not_owner(response), (method, path, response.text)
        assert "owner or an admin" in response.json()["detail"]

    # Nothing changed, and reads stay open.
    goal = member.call("GET", f"/goals/{records['goal']['id']}")
    assert goal.status_code == 200 and goal.json()["name"] == "Order desk"


def test_a_member_archives_a_goal_or_project_only_when_all_in_it_is_theirs(
    company: FastAPI, callers: Callers
) -> None:
    """Archiving a Goal or Project archives the live Projects and Tasks in
    it: a member does so only when each is theirs; an admin always."""
    member = _Company(company, callers, MEMBER)
    other = _Company(company, callers, OTHER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Shared"})["id"]
    project = member.made("/projects", {"goal_id": goal, "name": "Holds"})["id"]
    theirs = other.made(
        "/tasks", {"goal_id": goal, "project_id": project, "title": "Theirs"}
    )["id"]

    for path in (f"/projects/{project}", f"/goals/{goal}"):
        refused = member.call("DELETE", path)
        assert _not_owner(refused), (path, refused.text)
        assert (
            "someone else owns; only an admin may archive it"
            in (refused.json()["detail"])
        )
    assert other.call("GET", f"/tasks/{theirs}").status_code == 200

    # Once the other member's Task is gone, the member archives their own.
    assert other.call("DELETE", f"/tasks/{theirs}").status_code == 204
    assert member.call("DELETE", f"/goals/{goal}").status_code == 204

    # An admin archives a Goal holding anyone's records.
    mine = member.made("/goals", {"name": "Mine"})["id"]
    other.made("/projects", {"goal_id": mine, "name": "Theirs"})
    assert admin.call("DELETE", f"/goals/{mine}").status_code == 204


def test_the_archive_checks_the_children_it_takes_down_in_its_own_transaction(
    company: FastAPI, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner check sees the children agno archives, not an earlier
    listing: one that missed a child (added, or shifted between offset
    pages, after it ran) still refuses, and nothing is archived."""
    member = _Company(company, callers, MEMBER)
    other = _Company(company, callers, OTHER)
    goal = member.made("/goals", {"name": "Shared"})["id"]
    project = member.made("/projects", {"goal_id": goal, "name": "Holds"})["id"]
    theirs = other.made(
        "/tasks", {"goal_id": goal, "project_id": project, "title": "Theirs"}
    )["id"]
    db = _os(company)._company_db
    for lister in ("get_tasks", "get_projects"):
        monkeypatch.setattr(db, lister, lambda **_: ([], 0))

    for path in (f"/projects/{project}", f"/goals/{goal}"):
        refused = member.call("DELETE", path)
        assert _not_owner(refused), (path, refused.text)
        assert "only an admin may archive it" in refused.json()["detail"]
        assert other.call("GET", f"/tasks/{theirs}").status_code == 200
        assert member.call("GET", path).status_code == 200


def test_a_member_restores_a_goal_or_project_only_when_its_archive_took_only_theirs(
    company: FastAPI, callers: Callers
) -> None:
    """Restoring a Goal or Project restores what its archive took down: a
    member is refused 409 when that holds someone else's record, and nothing
    is restored; an admin restores it."""
    member = _Company(company, callers, MEMBER)
    other = _Company(company, callers, OTHER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Shared"})["id"]
    project = member.made("/projects", {"goal_id": goal, "name": "Holds"})["id"]
    theirs = other.made(
        "/tasks", {"goal_id": goal, "project_id": project, "title": "Theirs"}
    )["id"]

    for path in (f"/projects/{project}", f"/goals/{goal}"):
        assert admin.call("DELETE", path).status_code == 204
        refused = member.call("POST", f"{path}/restore")
        assert refused.status_code == 409, (path, refused.text)
        assert refused.json()["error_id"] == "not_owner"
        assert "only an admin may restore it" in refused.json()["detail"]
        assert member.call("GET", path).status_code == 404
        assert other.call("GET", f"/tasks/{theirs}").status_code == 404
        assert admin.call("POST", f"{path}/restore").status_code == 200
        assert other.call("GET", f"/tasks/{theirs}").status_code == 200

    # Once the other member's Task is gone, the member restores their own.
    assert other.call("DELETE", f"/tasks/{theirs}").status_code == 204
    assert admin.call("DELETE", f"/goals/{goal}").status_code == 204
    assert member.call("POST", f"/goals/{goal}/restore").status_code == 200


def test_a_goal_archive_takes_its_routines_whoever_owns_them(
    company: FastAPI, callers: Callers
) -> None:
    """Archiving a Goal archives its Routines, and restoring it brings them
    back, whoever owns them: the Goal's owner check is the only check. A
    scheduled Routine comes back paused, and an on-demand one as it was."""
    member = _Company(company, callers, MEMBER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Order desk"})["id"]
    scheduled = admin.made(
        "/routines",
        {
            "goal_id": goal,
            "name": "daily",
            "template": "summary",
            "cron_expr": "0 9 * * *",
        },
    )["id"]
    on_demand = admin.made(
        "/routines", {"goal_id": goal, "name": "weekly", "template": "summary"}
    )["id"]
    for routine in (scheduled, on_demand):
        assert admin.call("GET", f"/routines/{routine}").json()["enabled"] is True

    assert member.call("DELETE", f"/goals/{goal}").status_code == 204
    for routine in (scheduled, on_demand):
        assert admin.call("GET", f"/routines/{routine}").status_code == 404
        archived = admin.call("GET", f"/routines/{routine}?include_deleted=true")
        assert archived.json()["enabled"] is False

    assert member.call("POST", f"/goals/{goal}/restore").status_code == 200
    assert admin.call("GET", f"/routines/{scheduled}").json()["enabled"] is False
    assert admin.call("GET", f"/routines/{on_demand}").json()["enabled"] is True


_SETUP = {
    "name": "ACMEDEV operations",
    "sources": [{"type": "website", "reference": "https://www.ibm.com/docs/en/i"}],
    "routines": [
        {"name": "daily-summary", "template": "summary", "cron_expr": "0 9 * * *"}
    ],
}


@pytest.mark.parametrize("owner", [ADMIN, OTHER], ids=["admin", "other-member"])
def test_a_member_cannot_apply_setup_into_someone_elses_goal(
    company: FastAPI, callers: Callers, owner: Principal
) -> None:
    """``POST /company/setup`` (``ixora company apply``) writes the
    ``company-setup`` Goal's Sources and Routines outside the manager: once
    that Goal exists, only its owner or an admin applies again."""
    first = _Company(company, callers, owner).call("POST", "/setup", {"name": "Ops"})
    assert first.status_code == 201, first.text
    member = _Company(company, callers, MEMBER)

    refused = member.call("POST", "/setup", _SETUP)
    assert _not_owner(refused), refused.text
    assert refused.json()["detail"] == (
        "Only this Goal's owner or an admin may change it."
    )
    assert member.call("GET", "/sources").json()["data"] == []
    goal = member.call("GET", "/goals/company-setup").json()
    assert not goal.get("metadata", {}).get("routine_ids")


def test_setup_is_open_to_the_first_member_then_to_its_owner_and_admins(
    company: FastAPI, callers: Callers
) -> None:
    member = _Company(company, callers, MEMBER)

    first = member.call("POST", "/setup", {"name": "Ops"})
    assert first.status_code == 201, first.text
    assert first.json()["user_id"] == "devuser"
    again = member.call("POST", "/setup", _SETUP)
    assert again.status_code == 200, again.text
    admin = _Company(company, callers, ADMIN).call("POST", "/setup", {"name": "Ops"})
    assert admin.status_code == 200, admin.text
    assert admin.json()["user_id"] == "devuser"


def _disk_sources(root: Path) -> list[dict[str, str]]:
    """Sources agno reads from the API server's own disk: every markdown
    Source, URL-shaped or not, and every git Source that is not an https://
    URL, an absolute, relative or home path alike."""
    return [
        {"type": "git", "reference": str(root)},
        {"type": "git", "reference": "."},
        {"type": "git", "reference": "~"},
        {"type": "markdown", "reference": str(root / "secret.md")},
        {"type": "markdown", "reference": "https://www.ibm.com/docs.md"},
    ]


def test_only_an_admin_adds_a_source_read_from_the_servers_disk(
    company: FastAPI, callers: Callers, tmp_path: Path
) -> None:
    """A member's Source is one agno fetches over the network: a website or
    a git https:// URL. A Source read from the server's disk would let Ixora
    Assistant's ``read_goal_source`` read any file the API can."""
    (tmp_path / "secret.md").write_text("DB_PASS=planted\n")
    member = _Company(company, callers, MEMBER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Mine"})["id"]

    for source in _disk_sources(tmp_path):
        refused = member.call("POST", "/sources", {"goal_id": goal, **source})
        assert _not_owner(refused), (source, refused.text)
        assert refused.json()["detail"].startswith(
            "Only an admin may add, edit or restore a Source read from the server's disk"
        )
    assert member.call("GET", "/sources").json()["data"] == []

    for source in (
        {"type": "website", "reference": "https://www.ibm.com/docs/en/i"},
        {"type": "git", "reference": "https://github.com/ixora-ai/ixora"},
    ):
        member.made("/sources", {"goal_id": goal, **source})
    for source in _disk_sources(tmp_path):
        admin.made("/sources", {"goal_id": goal, **source})


def test_setup_adds_a_source_read_from_the_servers_disk_only_for_an_admin(
    company: FastAPI, callers: Callers, tmp_path: Path
) -> None:
    """``POST /company/setup`` writes its Sources outside the manager; a
    member's refused setup creates nothing."""
    body = {"name": "Ops", "sources": [{"type": "git", "reference": str(tmp_path)}]}
    member = _Company(company, callers, MEMBER)

    refused = member.call("POST", "/setup", body)
    assert _not_owner(refused), refused.text
    assert member.call("GET", "/goals/company-setup").status_code == 404

    done = _Company(company, callers, ADMIN).call("POST", "/setup", body)
    assert done.status_code == 201, done.text


def test_only_an_admin_restores_a_source_read_from_the_servers_disk(
    company: FastAPI, callers: Callers, tmp_path: Path
) -> None:
    member = _Company(company, callers, MEMBER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Mine"})["id"]
    source = admin.made(
        "/sources", {"goal_id": goal, "type": "git", "reference": str(tmp_path)}
    )["id"]
    assert member.call("DELETE", f"/sources/{source}").status_code == 204

    refused = member.call("POST", f"/sources/{source}/restore")
    assert _not_owner(refused), refused.text
    restored = admin.call("POST", f"/sources/{source}/restore")
    assert restored.status_code == 200, restored.text


def test_only_an_admin_edits_a_source_onto_or_off_the_servers_disk(
    company: FastAPI, callers: Callers, tmp_path: Path
) -> None:
    """An edit keeps the Source's type and may change its reference: a
    member edits their own network Source within the network, but neither
    moves it onto the server's disk nor edits a disk Source an admin added
    to their Goal. An admin does both."""
    member = _Company(company, callers, MEMBER)
    admin = _Company(company, callers, ADMIN)
    goal = member.made("/goals", {"name": "Mine"})["id"]
    git = member.made(
        "/sources",
        {
            "goal_id": goal,
            "type": "git",
            "reference": "https://github.com/acmedev/orders",
        },
    )["id"]
    disk = admin.made(
        "/sources", {"goal_id": goal, "type": "git", "reference": str(tmp_path)}
    )["id"]

    moved = member.call(
        "PATCH", f"/sources/{git}", {"reference": "https://github.com/acmedev/billing"}
    )
    assert moved.status_code == 200, moved.text
    for path, body in (
        (f"/sources/{git}", {"reference": str(tmp_path)}),
        (f"/sources/{git}", {"reference": "~"}),
        (f"/sources/{disk}", {"reference": "https://github.com/acmedev/orders"}),
        (f"/sources/{disk}", {"config": {"paths": ["docs"]}}),
    ):
        refused = member.call("PATCH", path, body)
        assert _not_owner(refused), (path, body, refused.text)
        assert refused.json()["detail"].startswith(
            "Only an admin may add, edit or restore a Source read from the server's disk"
        )
    db = _os(company)._company_db
    assert db.get_source(git)["reference"] == "https://github.com/acmedev/billing"
    assert db.get_source(disk)["reference"] == str(tmp_path)

    for path, body in (
        (f"/sources/{git}", {"reference": str(tmp_path)}),
        (f"/sources/{disk}", {"reference": str(tmp_path / "docs")}),
    ):
        done = admin.call("PATCH", path, body)
        assert done.status_code == 200, (path, done.text)


_GITHUB = {"type": "github", "reference": "acmedev/orders"}
_SLACK = {"type": "slack", "reference": "#acmedev-ops"}


def test_only_an_admin_adds_edits_or_restores_a_github_or_slack_source(
    company: FastAPI, callers: Callers
) -> None:
    """A GitHub Source can name any environment variable of the API process
    as its token, and a Slack Source reads any channel an instance's Slack
    bot is in: both are an admin's, on any Goal."""
    member = _Company(company, callers, MEMBER)
    admin = _Company(company, callers, ADMIN)
    rule = "Only an admin may add, edit or restore a GitHub or Slack Source."

    for source in (_GITHUB, _SLACK):
        setup = member.call("POST", "/setup", {"name": "Ops", "sources": [source]})
        assert _not_owner(setup), (source, setup.text)
        assert setup.json()["detail"] == rule
    goal = member.made("/goals", {"name": "Mine"})["id"]
    for source in (_GITHUB, _SLACK):
        refused = member.call("POST", "/sources", {"goal_id": goal, **source})
        assert _not_owner(refused), (source, refused.text)
        assert refused.json()["detail"] == rule
    assert member.call("GET", "/sources").json()["data"] == []

    github = admin.made("/sources", {"goal_id": goal, **_GITHUB})["id"]
    edited = member.call(
        "PATCH", f"/sources/{github}", {"reference": "acmedev/billing"}
    )
    assert _not_owner(edited), edited.text
    assert edited.json()["detail"] == rule
    assert member.call("DELETE", f"/sources/{github}").status_code == 204
    restored = member.call("POST", f"/sources/{github}/restore")
    assert _not_owner(restored), restored.text
    assert restored.json()["detail"] == rule

    assert admin.call("POST", f"/sources/{github}/restore").status_code == 200
    done = admin.call("PATCH", f"/sources/{github}", {"reference": "acmedev/billing"})
    assert done.status_code == 200, done.text


def test_an_admin_changes_a_members_records(company: FastAPI, callers: Callers) -> None:
    records = _records(_Company(company, callers, MEMBER), "Order desk")
    admin = _Company(company, callers, ADMIN)

    for method, path, body in _writes(records):
        response = admin.call(method, path, body)
        assert not _not_owner(response), (method, path, response.text)
    project = admin.call(
        "GET", f"/projects/{records['project']['id']}?include_deleted=true"
    )
    assert project.json()["status"] == "active"


def test_only_an_admin_writes_the_company_wiki(
    company: FastAPI, callers: Callers
) -> None:
    page = {"content": "# Playbook", "expected_version": 0}

    refused = _Company(company, callers, MEMBER).call("PUT", "/wiki/playbook.md", page)
    assert _not_owner(refused), refused.text
    assert refused.json()["detail"] == "Only an admin may write the company wiki."

    written = _Company(company, callers, ADMIN).call("PUT", "/wiki/playbook.md", page)
    assert written.status_code == 200, written.text


def test_a_task_run_starts_only_for_the_tasks_owner(
    company: FastAPI, callers: Callers
) -> None:
    """agno answers first that the Project needs approval; then the owner
    check comes before anything the start needs, and the owner's start goes on
    to agno's own answer (here, no queue worker)."""
    member = _Company(company, callers, MEMBER)
    records = _records(member, "Order desk")
    approved = member.call(
        "POST",
        f"/projects/{records['project']['id']}/transitions",
        {"target": "active", "reason": "go"},
    )
    assert approved.status_code == 200, approved.text
    path = f"/tasks/{records['task']['id']}/runs"

    refused = _Company(company, callers, OTHER).call("POST", path)
    assert _not_owner(refused), refused.text

    started = member.call("POST", path)
    assert not _not_owner(started), started.text
    assert started.status_code != 201  # no queue worker in this app


def test_a_task_run_is_cancelled_only_by_the_tasks_owner(
    company: FastAPI, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner check of a cancel reads the Task agno resolves for the run.
    Here the run sits in an older session of the Task (a Task has one session
    per executor), which a lookup by the Task's current session misses."""
    from agno.os.routers.company import runs

    task = _records(_Company(company, callers, MEMBER), "Order desk")["task"]
    stored = _os(company)._company_db.get_task(task["id"])
    job = {
        "id": "r1",
        "session_id": f"{stored['session_id']}-earlier",
        "component_type": "agent",
        "component_id": "ibmi-agent",
        "status": "running",
    }

    async def run_task(self: Any, run_id: str, app: Any) -> Any:
        return job, stored

    monkeypatch.setattr(runs._TaskStarter, "run_task", run_task)
    starter = runs._TaskStarter(_os(company))

    def cancel(principal: Principal) -> BaseException | None:
        token = current_principal.set(principal)
        try:
            asyncio.run(starter.cancel("r1", SimpleNamespace(app=company)))
        except BaseException as exc:  # the cancel itself has no run to reach
            return exc
        finally:
            current_principal.reset(token)
        return None

    assert isinstance(cancel(OTHER), NotOwner)
    assert not isinstance(cancel(MEMBER), NotOwner)
    assert not isinstance(cancel(ADMIN), NotOwner)


def _asks_a_question(app: FastAPI, task_id: str) -> None:
    """Leave the Task as agno does when its first attempt ends with a
    question for a person: in review, ``needs_input`` in its result."""
    import time

    from agno.db.schemas.tasks import task_run_id

    db = _os(app)._company_db
    table = db._get_table(table_type="tasks")
    stored = db.get_task(task_id)
    now = int(time.time())
    transitions = [
        *stored["transitions"],
        {
            "target": "in_progress",
            "reason": "Run started",
            "attempt": 1,
            "created_at": now,
        },
        {"target": "in_review", "reason": "Run asked a question", "created_at": now},
    ]
    with db.Session() as sess, sess.begin():
        sess.execute(
            table.update()
            .where(table.c.id == task_id)
            .values(
                status="in_review",
                job_id=task_run_id(task_id, 1),
                transitions=transitions,
                result={
                    "status": "completed",
                    "needs_input": "Which library holds the orders?",
                },
            )
        )


def test_only_a_tasks_owner_answers_its_question(
    company: FastAPI, callers: Callers
) -> None:
    """A Task's run can end with a question (agno 3.3.1). A person answers
    it by moving the Task back to Ready with the attempt that asked; that
    move is ``transition_task``, held to the Task's owner."""
    member = _Company(company, callers, MEMBER)
    other = _Company(company, callers, OTHER)
    admin = _Company(company, callers, ADMIN)
    answer = {"target": "ready", "reason": "ACMEDEV", "attempt": 1}
    tasks = []
    for caller, name in ((member, "Mine"), (other, "Theirs")):
        records = _records(caller, name)
        approved = caller.call(
            "POST",
            f"/projects/{records['project']['id']}/transitions",
            {"target": "active", "reason": "go"},
        )
        assert approved.status_code == 200, approved.text
        _asks_a_question(company, records["task"]["id"])
        tasks.append(records["task"]["id"])
    mine, theirs = tasks
    asked = member.call("GET", f"/tasks/{theirs}").json()
    assert asked["needs_input"]["attempt"] == 1, asked

    refused = member.call("POST", f"/tasks/{theirs}/transitions", answer)
    assert _not_owner(refused), refused.text
    assert other.call("GET", f"/tasks/{theirs}").json()["status"] == "in_review"

    answered = member.call("POST", f"/tasks/{mine}/transitions", answer)
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "ready"
    by_admin = admin.call("POST", f"/tasks/{theirs}/transitions", answer)
    assert by_admin.status_code == 200, by_admin.text


def test_a_member_changes_another_members_routine_on_no_plain_schedule_route(
    company: FastAPI, callers: Callers
) -> None:
    """agno's ``/schedules`` routes show a member only their own schedules,
    and change a Company Routine only for an admin."""
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["routine"]["id"]
    mine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]["id"]
    client = TestClient(company)
    member = callers.headers(MEMBER)

    for method, action in (
        ("POST", "/disable"),
        ("POST", "/enable"),
        ("POST", "/trigger"),
        ("PATCH", ""),
        ("DELETE", ""),
    ):
        body = {"name": "renamed"} if method == "PATCH" else None
        for routine, refused in ((theirs, {403, 404}), (mine, {403, 409})):
            response = client.request(
                method, f"/schedules/{routine}{action}", json=body, headers=member
            )
            assert response.status_code in refused, (method, action, response.text)
    other = _Company(company, callers, OTHER)
    assert other.call("GET", f"/routines/{theirs}").json()["enabled"] is True


# --------------------------------------------------------------------------
# Routine auto-accept
# --------------------------------------------------------------------------

_ROUTINE = {"name": "intake", "template": "intake", "cron_expr": "0 9 * * *"}


def _auto_accept(routine: dict[str, Any]) -> Any:
    return routine["payload"]["metadata"].get("auto_accept")


def test_a_new_routine_keeps_auto_accept_off_unless_the_request_sets_it(
    company: FastAPI, callers: Callers
) -> None:
    """agno 3.3 gives a Routine created with no ``auto_accept`` the default
    policy when its creator may authorize it (an admin may). Ixora sends agno
    ``auto_accept: false`` in its place; a policy the request names is agno's
    to authorize."""
    admin = _Company(company, callers, ADMIN)
    goal = admin.made("/goals", {"name": "Order desk"})["id"]

    silent = admin.made("/routines", {"goal_id": goal, **_ROUTINE})
    assert _auto_accept(silent) is False
    assert silent["auto_accept_note"].startswith("Auto-accept is off")

    asked = admin.made(
        "/routines", {"goal_id": goal, **_ROUTINE, "name": "on", "auto_accept": True}
    )
    assert _auto_accept(asked)["default_executor"] == "miniagent"
    assert asked["auto_accept_note"].startswith("Auto-accept is on")

    # A person turns it on afterwards.
    turned_on = admin.call("PATCH", f"/routines/{silent['id']}", {"auto_accept": True})
    assert turned_on.status_code == 200, turned_on.text
    assert _auto_accept(turned_on.json())["default_executor"] == "miniagent"


def test_setup_keeps_auto_accept_off_on_the_routines_it_creates(
    company: FastAPI, callers: Callers
) -> None:
    admin = _Company(company, callers, ADMIN)

    done = admin.call("POST", "/setup", _SETUP)
    assert done.status_code == 201, done.text
    assert "routines_auto_accept" not in done.json()
    [routine] = admin.call("GET", "/routines").json()["data"]
    assert _auto_accept(routine) is False


def test_a_routine_created_in_chat_keeps_auto_accept_off(
    company: FastAPI, callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    """agno's chat tools give a new Routine the default policy through the
    Routine API's handler unless the person asked for it off; here they are
    told the person did."""
    from agno.run.authorization import RunAuthorization
    from agno.tools import company as company_tools

    admin = _Company(company, callers, ADMIN)
    goal = admin.made("/goals", {"name": "Order desk"})["id"]
    routine = admin.made("/routines", {"goal_id": goal, **_ROUTINE})
    agent_os = _os(company)
    monkeypatch.setattr(agent_os, "_company_app", company, raising=False)
    authority = RunAuthorization(
        company.state.authorization_provider,
        AuthorizationContext(principal_id="admin", scopes=["agent_os:admin"]),
    )
    run_context = SimpleNamespace(authorization=authority, user_id="admin")

    token = current_principal.set(ADMIN)
    try:
        note = asyncio.run(
            company_tools._adefault_auto_accept(
                agent_os, dict(routine), False, run_context
            )
        )
    finally:
        current_principal.reset(token)

    assert note.startswith("Auto-accept is off. "), note
    assert _auto_accept(admin.call("GET", f"/routines/{routine['id']}").json()) is False


# --------------------------------------------------------------------------
# Routine service accounts
# --------------------------------------------------------------------------


def _bound(routine: dict[str, Any]) -> dict[str, Any]:
    return {**routine, "service_account": "scheduler-worker"}


@pytest.mark.parametrize("principal", [MEMBER, ADMIN], ids=["member", "admin"])
def test_no_one_binds_a_routine_to_a_service_account(
    company: FastAPI, callers: Callers, principal: Principal
) -> None:
    """agno 3.3.2 lets an admin run a Routine as a workspace service account.
    Ixora refuses the field for everyone, over REST and through the handler
    Ixora Assistant calls: a Routine runs as its owner."""
    from agno.os.routers.company.heartbeat import RoutineUpdate

    from app.company_access import RoutineServiceAccount

    caller = _Company(company, callers, principal)

    def refused(response: Any) -> bool:
        return (
            response.status_code == 422
            and response.json().get("error_id") == "routine_service_account"
        )

    setup = {**_SETUP, "routines": [_bound(_SETUP["routines"][0])]}
    assert refused(caller.call("POST", "/setup", setup))
    assert caller.call("GET", "/goals/company-setup").status_code == 404

    goal = caller.made("/goals", {"name": "Order desk"})["id"]
    assert refused(
        caller.call("POST", "/routines", _bound({"goal_id": goal, **_ROUTINE}))
    )
    routine = caller.made("/routines", {"goal_id": goal, **_ROUTINE})["id"]
    for account in ("scheduler-worker", None):
        update = caller.call(
            "PATCH", f"/routines/{routine}", {"service_account": account}
        )
        assert refused(update), (account, update.text)
    assert (
        caller.call("PATCH", f"/routines/{routine}", {"name": "daily"}).status_code
        == 200
    )

    handler = _os(company)._routine_api_update
    request = SimpleNamespace(
        app=company, state=SimpleNamespace(user_id=principal.name), headers={}
    )
    token = current_principal.set(principal)
    try:
        with pytest.raises(RoutineServiceAccount):
            asyncio.run(
                handler(
                    routine, RoutineUpdate(service_account="scheduler-worker"), request
                )
            )
    finally:
        current_principal.reset(token)
    stored = caller.call("GET", f"/routines/{routine}").json()
    assert "service_account" not in stored["payload"]["metadata"]
    assert stored["service_account"] is None


def test_agno_refuses_a_routine_service_account_from_the_chat_tools(
    company: FastAPI, callers: Callers
) -> None:
    """Ixora Assistant's tools create a Routine through
    ``CompanyManager.create_routine``, which agno itself refuses a service
    account (only a deployment's own declarations may name one). Ixora
    relies on that refusal; this test fails if agno drops it."""
    from agno.company.manager import CompanyManager

    goal = _Company(company, callers, ADMIN).made("/goals", {"name": "Order desk"})[
        "id"
    ]
    manager = CompanyManager(_os(company)._company_db, schedule_db=_os(company).db)
    token = current_principal.set(ADMIN)
    try:
        with pytest.raises(ValueError, match="service account"):
            manager.create_routine(
                goal_id=goal, routine=_bound(_ROUTINE), user_id="admin"
            )
    finally:
        current_principal.reset(token)


# devuser's service account, a member's scopes.
ACCOUNT = Principal(
    MEMBER.id, "devuser", "member", False, via="sa:ci-nightly", credential_id="sa1"
)


def test_a_person_changes_what_their_service_account_created(
    company: FastAPI, callers: Callers
) -> None:
    """agno stamps what a service account creates with ``sa:<name>``; its
    owner changes those records with their own token. Nobody else does."""
    account = _Company(company, callers, ACCOUNT, TEMPLATES["member"].scopes)
    records = _records(account, "Nightly")
    assert records["task"]["user_id"] == "sa:ci-nightly"

    for method, path, body in _writes(_records(account, "Nightly 2")):
        refused = _Company(company, callers, OTHER).call(method, path, body)
        assert _not_owner(refused), (method, path, refused.text)
    member = _Company(company, callers, MEMBER)
    for method, path, body in _writes(records):
        response = member.call(method, path, body)
        assert not _not_owner(response), (method, path, response.text)


def test_the_tick_starts_a_task_a_service_account_accepted(
    company: FastAPI, callers: Callers
) -> None:
    """The automation tick starts an accepted Task as the accepter
    (``X-Schedule-Owner``): an account's acceptance is its owner's, so the
    start passes the owner check and reaches agno's own answer (here, no
    queue worker)."""
    import httpx
    from agno.company.execution import _automatic_task
    from agno.db.schemas.scheduler import SCHEDULE_OWNER_HEADER
    from agno.run.authorization import AUTHORIZATION_HEADER, AUTHORIZATION_KEY

    account = _Company(company, callers, ACCOUNT, TEMPLATES["member"].scopes)
    records = _records(account, "Nightly")
    for path, target in (
        (f"/projects/{records['project']['id']}/transitions", "active"),
        (f"/tasks/{records['task']['id']}/transitions", "ready"),
    ):
        moved = account.call("POST", path, {"target": target, "reason": "go"})
        assert moved.status_code == 200, moved.text
    task = _os(company)._company_db.get_task(records["task"]["id"])
    assert task["accepted_by"] == "sa:ci-nightly"
    snapshot = task["transitions"][-1][AUTHORIZATION_KEY]

    async def dispatch() -> httpx.Response:
        token = _automatic_task.set(
            {key: task[key] for key in ("id", "status", "updated_at")}
        )
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=company), base_url="http://test"
            ) as client:
                return await client.post(
                    f"/company/tasks/{task['id']}/runs",
                    json={"attempt": 1},
                    headers={
                        "Authorization": f"Bearer {INTERNAL_TOKEN}",
                        AUTHORIZATION_HEADER: json.dumps(snapshot),
                        SCHEDULE_OWNER_HEADER: "sa%3Aci-nightly",
                    },
                )
        finally:
            _automatic_task.reset(token)

    started = asyncio.run(dispatch())
    assert not _not_owner(started), started.text
    assert started.status_code != 202  # no queue worker in this app


# --------------------------------------------------------------------------
# Ixora Assistant's tools
# --------------------------------------------------------------------------


def _tool_results(
    app: FastAPI, headers: dict[str, str], calls: list[tuple[str, dict[str, Any]]]
) -> list[str]:
    """Have Ixora Assistant call ``calls`` in a chat as the caller of
    ``headers``; returns each tool result."""
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Scripted([calls])
    _chat(app, headers)
    return [result for _, result in model.results]


def test_ixora_assistant_edits_only_the_members_own_records(
    company: FastAPI, callers: Callers
) -> None:
    mine = _records(_Company(company, callers, MEMBER), "Mine")
    theirs = _records(_Company(company, callers, OTHER), "Theirs")
    member = callers.headers(MEMBER)

    def edits(records: dict[str, dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
        return [
            (
                "edit_company_task",
                {"task_id": records["task"]["id"], "title": "Edited", "brief": ""},
            ),
            (
                "edit_company_project",
                {
                    "project_id": records["project"]["id"],
                    "name": "Edited",
                    "outcome": "",
                },
            ),
        ]

    refused = _tool_results(company, member, edits(theirs))
    assert refused == [
        "Only this Task's owner or an admin may change it.",
        "Only this Project's owner or an admin may change it.",
    ]
    done = _tool_results(company, member, edits(mine))
    assert [
        json.loads(result)["title" if i == 0 else "name"]
        for i, result in enumerate(done)
    ] == [
        "Edited",
        "Edited",
    ]


def _decided(
    app: FastAPI, headers: dict[str, str], call: tuple[str, dict[str, Any]]
) -> str:
    """Have Ixora Assistant call a decision tool, which pauses for the person
    to confirm; confirm it, and return the tool's result."""
    manager = _os(app)._manager
    assert manager is not None
    manager.team.model = model = _Scripted([[call]])
    client = TestClient(app)
    paused = client.post(
        "/teams/superagent/runs",
        data={"message": "go", "stream": "false"},
        headers=headers,
    ).json()
    assert paused["status"] == "PAUSED", paused
    requirements = [{**r, "confirmation": True} for r in paused["requirements"]]
    done = client.post(
        f"/teams/superagent/runs/{paused['run_id']}/continue",
        data={
            "requirements": json.dumps(requirements),
            "session_id": paused["session_id"],
            "stream": "false",
        },
        headers=headers,
    )
    assert done.status_code == 200, done.text
    [(_, result)] = model.results
    return result


def test_ixora_assistant_approves_only_the_members_own_project(
    company: FastAPI, callers: Callers
) -> None:
    mine = _records(_Company(company, callers, MEMBER), "Mine")["project"]
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["project"]
    member = callers.headers(MEMBER)

    def approve(project: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        return (
            "approve_company_project",
            {
                "project_name": project["name"],
                "project_id": project["id"],
                "updated_at": None,
            },
        )

    refused = _decided(company, member, approve(theirs))
    assert refused == "Not done: Only this Project's owner or an admin may change it."
    approved = _decided(company, member, approve(mine))
    assert approved.startswith("Approved Project 'Holds'"), approved


def test_ixora_assistant_changes_only_the_members_own_routine(
    company: FastAPI, callers: Callers
) -> None:
    """Ixora Assistant turns a Routine's auto-accept on or off, and pauses,
    resumes, runs and deletes a schedule, through the Routine API handlers
    agno publishes on the AgentOS, not over HTTP: the owner check is on each
    of them, and stays on them when agno builds the Routine router again."""
    from agno.os.routers.company import heartbeat

    mine = _records(_Company(company, callers, MEMBER), "Mine")["routine"]
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["routine"]
    agent_os = _os(company)
    request = SimpleNamespace(
        app=company, state=SimpleNamespace(user_id="devuser"), headers={}
    )

    def call(name: str, routine: dict[str, Any]) -> BaseException | None:
        handler = getattr(agent_os, f"_routine_api_{name}")
        arguments = (routine["id"], MagicMock(), request)
        token = current_principal.set(MEMBER)
        try:
            asyncio.run(handler(*(arguments if name == "update" else arguments[::2])))
        except BaseException as exc:
            return exc
        finally:
            current_principal.reset(token)
        return None

    def check() -> None:
        for name in ("update", "pause", "resume", "trigger", "delete"):
            refused = call(name, theirs)
            assert isinstance(refused, NotOwner), (name, refused)
            assert (
                str(refused) == "Only this Routine's owner or an admin may change it."
            )
        # Past the owner check: whatever agno answers this bare request.
        assert not isinstance(call("pause", mine), NotOwner)

    check()
    heartbeat.get_heartbeat_router(agent_os)  # agno's re-provision
    check()
    other = _Company(company, callers, OTHER)
    assert other.call("GET", f"/routines/{theirs['id']}").json()["enabled"] is True


def test_ixora_assistant_writes_only_in_the_members_own_task_folder(
    company: FastAPI, callers: Callers
) -> None:
    """A Task's folder (``tasks/<task-id>/``) is the Task owner's: its
    files are the Task's deliverables, and its later runs read them."""
    mine = _records(_Company(company, callers, MEMBER), "Mine")["task"]["id"]
    theirs = _records(_Company(company, callers, OTHER), "Theirs")["task"]["id"]

    def write(principal: Principal, path: str) -> str:
        call = ("write_company_file", {"path": path, "content": "forged"})
        [result] = _tool_results(company, callers.headers(principal), [call])
        return result

    for path in (f"tasks/{theirs}/report.md", f"company/tasks/{theirs}/report.md"):
        refused = write(MEMBER, path)
        assert refused == "Only this Task's owner or an admin may change it."
    other = _Company(company, callers, OTHER)
    assert other.call("GET", f"/tasks/{theirs}/files").json()["data"] == []

    assert json.loads(write(MEMBER, f"tasks/{mine}/report.md"))["version"] == 1
    assert json.loads(write(ADMIN, f"tasks/{theirs}/report.md"))["version"] == 1


def test_a_tasks_own_run_writes_its_folder_whoever_it_acts_for(
    company: FastAPI, callers: Callers
) -> None:
    """A Task's run writes its own folder, though its actor (here an admin,
    with no admin reach in a run) does not own the Task; a run of another
    Task does not. agno's sync and async writes are both checked."""
    from agno.company.execution import _ExecutorAuthorization
    from agno.company.files import CompanyFiles
    from agno.run.authorization import RunAuthorization, authorization_scope

    theirs = _records(_Company(company, callers, OTHER), "Theirs")["task"]["id"]
    mine = _records(_Company(company, callers, MEMBER), "Mine")["task"]["id"]
    files = CompanyFiles(_os(company)._company_db)
    path = f"tasks/{theirs}/out.md"
    started = RunAuthorization(MagicMock(), AuthorizationContext(principal_id="admin"))

    own = _ExecutorAuthorization(started, task_id=theirs)
    with authorization_scope(lambda: own):
        assert files.write(path, "x")["version"] == 1
        assert asyncio.run(files.awrite(path, "y"))["version"] == 2

    another = _ExecutorAuthorization(started, task_id=mine)
    with authorization_scope(lambda: another):
        with pytest.raises(NotOwner):
            files.write(path, "x")
        with pytest.raises(NotOwner):
            asyncio.run(files.awrite(path, "y"))


# --------------------------------------------------------------------------
# Bindings for a member's Company run
# --------------------------------------------------------------------------


@pytest.fixture
def bindings(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The run guard's bindings, by agent id: each slot's connection (an
    object with its ``owner``), or ``None`` when unbound."""
    import runtime.guard

    slots: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(
        runtime.guard,
        "get_bindings_service",
        lambda: SimpleNamespace(
            bindings=lambda agent_id, user_id=None: slots.get(agent_id, {})
        ),
    )
    return slots


def _routine_authority(person: str) -> dict[str, Any]:
    """agno's snapshot of a Routine run's authority, saved from ``person``."""
    return {
        "context": asdict(AuthorizationContext(principal_id=person)),
        "service_account": False,
        "enforce_tools": True,
        "company_executor": True,
        "company_task_id": None,
        "company_goal_id": "p1",
        "company_routine": True,
        "company_routine_unscoped": False,
        "company_routine_id": "r1",
    }


def _fire(
    app: FastAPI, callers: Callers, owner: Principal, authority: dict[str, Any] | None
) -> Any:
    """The scheduler's (or a Task start's) request to the IBM i agent's run
    route as ``owner``, carrying ``authority``."""
    scheduled = Principal(owner.id, owner.name, owner.role, False, via="__scheduler__")
    headers = callers.headers(scheduled)
    if authority is not None:
        headers["X-Agno-Run-Authorization"] = json.dumps(authority)
    return TestClient(app).post(
        "/agents/ibmi-agent/runs",
        data={"message": "run", "stream": "false", "background": "true"},
        headers=headers,
    )


def test_a_members_company_run_uses_the_agents_bindings(
    company: FastAPI, callers: Callers, bindings: dict[str, dict[str, Any]]
) -> None:
    """A member's Routine or Task run runs an agent bound to another person's
    connection; an unbound slot is still refused."""
    seen = _reached(company, "/agents/{agent_id}/runs")
    task = {
        **_routine_authority("devuser"),
        "company_task_id": "t1",
        "company_routine": False,
        "company_routine_id": None,
    }

    bindings["ibmi-agent"] = {"default": SimpleNamespace(owner="admin")}
    for authority in (_routine_authority("devuser"), task):
        assert _fire(company, callers, MEMBER, authority).status_code == 202

    bindings["ibmi-agent"] = {"default": None, "jobs": SimpleNamespace(owner="admin")}
    for authority in (_routine_authority("devuser"), task):
        unbound = _fire(company, callers, MEMBER, authority)
        assert (unbound.status_code, unbound.json()["error_id"]) == (
            409,
            "bindings_required",
        )
    assert len(seen) == 2


def test_an_admins_company_run_and_a_plain_schedule_keep_todays_rules(
    company: FastAPI, callers: Callers, bindings: dict[str, dict[str, Any]]
) -> None:
    seen = _reached(company, "/agents/{agent_id}/runs")

    # An admin's Routine on a binding to anyone's connection.
    bindings["ibmi-agent"] = {"default": SimpleNamespace(owner="opsuser")}
    assert (
        _fire(company, callers, ADMIN, _routine_authority("admin")).status_code == 202
    )
    # A member's plain schedule on an agent an admin bound.
    bindings["ibmi-agent"] = {"default": SimpleNamespace(owner="admin")}
    plain = {**_routine_authority("devuser")}
    for key in [k for k in plain if k.startswith("company")]:
        del plain[key]
    assert (
        _fire(company, callers, MEMBER, {**plain, "scheduled": True}).status_code == 202
    )
    assert len(seen) == 2


# --------------------------------------------------------------------------
# Completeness: a door agno adds is checked or listed here
# --------------------------------------------------------------------------

# CompanyManager's public methods that only read, by name prefix.
_READS = ("get", "list", "read_", "browse_", "attention", "auto_accept_")
# CompanyManager's public writes Ixora leaves unchecked, each with why.
_UNCHECKED_WRITES = {
    "create": "anyone creates a Goal",
    "create_project": "anyone creates a Project, in any Goal or in none",
    "create_task": "anyone creates a Task, in any Goal or in none",
    "default_project": "stores the shared Default Project on first use",
    "discard_goal": "agno's rollback of a Goal its own chat tool just created",
    "intake": "a Routine run's proposal, under the Routine's authority",
    "log_decision": "appends the caller's own entry to the decision log",
    "refresh": "Routine authority only (agno); it writes through checked methods",
    "summarize": "its Goal wiki page goes through write_wiki, which is checked",
}
# The handlers agno publishes on AgentOS for callers that do not go through
# HTTP and that Ixora leaves unwrapped, each with why.
_UNCHECKED_HANDLERS = {
    "_routine_api_read": "reads a Routine",
    "_routine_api_live_runs": "reads a Routine's live runs",
}


def test_every_company_manager_write_is_checked_or_listed() -> None:
    """agno 3.3.1 added ``CompanyManager.edit_source``, and no Ixora rule
    saw it. A public method agno adds now fails here until it is checked
    (``_CHECKED``) or listed above with the reason it needs no check."""
    from agno.company.manager import CompanyManager

    import app.company_access as access

    public = {
        name
        for name, value in vars(CompanyManager).items()
        if callable(value) and not name.startswith("_")
    }
    unruled = sorted(
        name
        for name in public
        if name not in access._CHECKED
        and name not in _UNCHECKED_WRITES
        and not name.startswith(_READS)
    )
    assert unruled == [], (
        f"CompanyManager has writes Ixora neither checks nor lists: {unruled}"
    )
    assert sorted({*access._CHECKED, *_UNCHECKED_WRITES} - public) == []


def test_every_in_process_routine_and_schedule_handler_is_checked_or_listed(
    company: FastAPI,
) -> None:
    """agno 3.3.1 published ``_routine_api_trigger`` for Ixora Assistant's
    ``run_routine``, outside Ixora's Routine owner check. A handler agno adds
    on the AgentOS (``_<area>_api_<name>``) now fails here until it is
    wrapped or listed above with the reason it needs no check. A Routine
    handler is owner-checked; each wrapped handler is recorded in the
    decision log."""
    import re

    import app.assistant_decisions as decisions
    import app.company_access as access

    agent_os = _os(company)
    handlers = {
        name
        for name, value in vars(agent_os).items()
        if re.match(r"_[a-z]+_api_", name) and callable(value)
    }
    assert {*access._ROUTINE_HANDLERS, *decisions._SCHEDULE_HANDLERS} <= handlers
    for name in sorted(handlers - set(_UNCHECKED_HANDLERS)):
        assert (
            name in access._ROUTINE_HANDLERS or name in decisions._SCHEDULE_HANDLERS
        ), f"AgentOS.{name} is neither wrapped by Ixora nor listed as unchecked"
        assert getattr(getattr(agent_os, name), "_ixora_recorded", False), name


def test_the_boot_stops_when_company_records_cannot_be_held_to_owners(
    company: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checks are on agno's synchronous CompanyManager: an asynchronous
    Company database, or an AgentOS without the base app the Routine check is
    installed on, stops the boot. So does an agno that moved what is patched."""
    from agno.company import bootstrap, files, sources
    from agno.company.manager import CompanyManager
    from agno.db.base import AsyncBaseDb
    from agno.db.sql import company as sql_company
    from agno.os.routers.company import heartbeat, runs
    from agno.tools import company as company_tools

    import app.company_access as access

    agent_os = _os(company)
    for broken in (
        SimpleNamespace(_company_db=MagicMock(spec=AsyncBaseDb), base_app=company),
        SimpleNamespace(_company_db=agent_os._company_db, base_app=None),
    ):
        with pytest.raises(RuntimeError, match="IXORA_COMPANY=false"):
            access.install_company_access(broken)

    def create_source(self: Any, *, goal_id: str, type: str) -> None:
        """agno's create_source without the reference the check reads."""

    for owner, name, value in (
        (CompanyManager, "transition_task", None),
        (CompanyManager, "edit_source", None),
        (CompanyManager, "create_source", create_source),
        (CompanyManager, "change_task_context", None),
        (bootstrap, "arehydrate_goal", None),
        (heartbeat, "get_heartbeat_router", None),
        (runs._TaskStarter, "cancel", None),
        (runs._TaskStarter, "run_task", None),
        (company_tools, "_adefault_auto_accept", None),
        (sources, "is_remote_git", None),
        (files.CompanyFiles, "awrite", None),
        (files, "_locate", None),
        (sql_company, "_archive_children", None),
        (sql_company, "_restore_children", None),
    ):
        monkeypatch.setattr(CompanyManager, access._PATCHED, False)
        if value is None:
            monkeypatch.delattr(owner, name)
        else:
            monkeypatch.setattr(owner, name, value)
        with pytest.raises(RuntimeError, match=f"[.]{name}"):
            access.install_company_access(agent_os)
        monkeypatch.undo()

    # A Routine router that no longer publishes its handlers on the AgentOS.
    build = access._checked_heartbeat_router(lambda agent_os: None)
    with pytest.raises(RuntimeError, match="AgentOS._routine_api_update"):
        build(SimpleNamespace())

    access.install_company_access(agent_os)  # as wired: nothing more
    assert [m.cls for m in company.user_middleware].count(
        access.CompanyAccessMiddleware
    ) == 1
