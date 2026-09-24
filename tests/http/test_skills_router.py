"""HTTP-tier tests for ``/skills`` with an in-memory stand-in for the store.

The real store is exercised against Postgres in
``tests/integration/test_skills_store.py``; here the routes' identity split
(caller, admin), status codes, error ids and response shapes are the subject.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import skills.router as router_mod
from skills import secret_scan
from skills.router import skills_router
from skills.store import (
    SkillNameReservedError,
    SkillNameTakenError,
    SkillRecord,
    SkillSecretError,
    parse_skill_files,
)

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\nBody\n"
BUILTIN_MD = "---\nname: ibmi\ndescription: Builtin.\n---\nBody\n"
GITHUB_TOKEN = "ghp_" + "a1B2" * 9


class FakeStore:
    """Enough of ``SkillsStore`` for the routes, with the same push rules."""

    def __init__(self) -> None:
        self.rows: list[SkillRecord] = []

    def _named(self, name: str) -> list[SkillRecord]:
        return sorted(
            (r for r in self.rows if r.name == name), key=lambda r: -r.version
        )

    def list_skills(self) -> list[SkillRecord]:
        return sorted(
            (self._named(n)[0] for n in {r.name for r in self.rows}),
            key=lambda r: r.name,
        )

    def get(self, name: str, version: int | None = None) -> SkillRecord | None:
        rows = [r for r in self._named(name) if version in (None, r.version)]
        return rows[0] if rows else None

    def versions(self, name: str) -> list[int]:
        return sorted(r.version for r in self._named(name))

    def version_ids(self, name: str) -> list[str]:
        return [r.id for r in self._named(name)]

    def push(self, files, *, owner, is_admin, fallback_name=None, builtin=False):
        parsed = parse_skill_files(files, fallback_name=fallback_name)
        rows = self._named(parsed.name)
        if not builtin:
            findings = secret_scan.scan(parsed.files)
            if findings:
                raise SkillSecretError(findings)
            if any(r.builtin for r in rows):
                raise SkillNameReservedError(parsed.name)
        if rows:
            if rows[0].owner != owner and not is_admin:
                raise SkillNameTakenError(parsed.name, rows[0].owner)
            owner = rows[0].owner
        latest = rows[0] if rows else None
        if latest and latest.content_hash == parsed.content_hash:
            return latest, "unchanged"
        rec = SkillRecord(
            id=f"id-{len(self.rows) + 1}",
            name=parsed.name,
            version=(latest.version + 1) if latest else 1,
            owner=owner,
            builtin=builtin,
            description=parsed.description,
            instructions=parsed.instructions,
            frontmatter=parsed.frontmatter,
            files=parsed.files,
            content_hash=parsed.content_hash,
            created_at=datetime(2026, 9, 17, tzinfo=timezone.utc),
        )
        self.rows.append(rec)
        return rec, "created"

    referenced: dict[str, list[str]] = {}  # skill id -> component ids pinning it

    def referenced_by(self, skill_ids: list[str]) -> list[dict]:
        by_id = {r.id: r for r in self.rows}
        return sorted(
            (
                {"component_id": c, "name": c.title(), "version": by_id[i].version}
                for i in skill_ids
                for c in self.referenced.get(i, [])
            ),
            key=lambda r: (r["component_id"], r["version"]),
        )

    def delete(self, name: str) -> int:
        before = len(self.rows)
        self.rows = [r for r in self.rows if not (r.name == name and not r.builtin)]
        return before - len(self.rows)


@pytest.fixture
def store(monkeypatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(router_mod, "get_skills_store", lambda: fake)
    return fake


def _client(identity: dict[str, Any] | None) -> TestClient:
    """Mount the router behind a stub middleware that sets request.state like auth does."""
    app = FastAPI()

    @app.middleware("http")
    async def _stamp(request: Request, call_next):  # type: ignore[no-untyped-def]
        for key, val in (identity or {}).items():
            setattr(request.state, key, val)
        return await call_next(request)

    app.include_router(skills_router)
    return TestClient(app)


def _member(name: str) -> TestClient:
    """A member with agno user isolation on (as ``app.factory`` configures it)."""
    return _client(
        {"user_id": name, "scopes": ["agents:run"], "user_isolation_enabled": True}
    )


@pytest.fixture
def anon(store) -> TestClient:
    """The unauthenticated local stack: no identity, unscoped (admin)."""
    return _client(None)


@pytest.fixture
def admin(store) -> TestClient:
    return _client(
        {
            "user_id": "admin",
            "scopes": ["agent_os:admin"],
            "user_isolation_enabled": True,
        }
    )


@pytest.fixture
def alice(store) -> TestClient:
    return _member("alice")


@pytest.fixture
def bob(store) -> TestClient:
    return _member("bob")


def push(client: TestClient, md: str = SKILL_MD, **extra: Any):
    return client.post("/skills", json={"files": {"SKILL.md": md, **extra}})


# --------------------------------------------------------------------------


def test_push_creates_then_reports_unchanged(alice, store):
    resp = push(alice)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert (body["name"], body["version"], body["owner"]) == ("ops-runbook", 1, "alice")
    assert "user_id" not in body
    assert body["scripts"] == [] and body["references"] == []
    assert "files" not in body or body["files"] is None

    again = push(alice)
    assert again.status_code == 201
    assert (again.json()["action"], again.json()["version"]) == ("unchanged", 1)
    assert again.json()["referenced_by"] == []

    changed = push(alice, **{"references/x.md": "ref"}).json()
    assert (changed["action"], changed["version"]) == ("created", 2)
    assert changed["references"] == ["x.md"]


def test_push_reports_components_pinning_older_versions(alice, store):
    first = push(alice).json()
    store.referenced = {first["id"]: ["jobs-agent", "sql-helper"]}

    second = push(alice, **{"references/x.md": "ref"}).json()
    assert second["version"] == 2
    assert second["referenced_by"] == [
        {"component_id": "jobs-agent", "name": "Jobs-Agent", "version": 1},
        {"component_id": "sql-helper", "name": "Sql-Helper", "version": 1},
    ]


def test_service_account_owns_what_it_pushes(store):
    # A service account self-scopes even with isolation off.
    sa = _client({"user_id": "sa:ci-nightly", "scopes": ["agents:run"]})
    assert push(sa).json()["owner"] == "sa:ci-nightly"


def test_name_taken_names_the_owner(alice, bob, store):
    push(alice)
    resp = push(bob, SKILL_MD.replace("Ops triage.", "Bob's."))
    assert resp.status_code == 409
    body = resp.json()
    assert body["error_id"] == "skill_name_taken"
    assert body["owner"] == "alice"
    assert body["detail"] == (
        "Skill 'ops-runbook' belongs to alice; only its owner or an admin may push it."
    )
    assert store.versions("ops-runbook") == [1]


def test_admin_push_appends_under_the_existing_owner(alice, admin, store):
    push(alice)
    resp = push(admin, SKILL_MD.replace("Ops triage.", "Fixed by admin."))
    assert resp.status_code == 201
    assert (resp.json()["version"], resp.json()["owner"]) == (2, "alice")


def test_push_refusals(anon, store):
    bad = anon.post("/skills", json={"files": {"references/a.md": "x"}})
    assert bad.status_code == 400
    assert bad.json()["error_id"] == "skill_invalid"
    assert "SKILL.md" in bad.json()["detail"]

    extra = anon.post("/skills", json={"files": {"SKILL.md": SKILL_MD}, "extra": 1})
    assert extra.status_code == 422
    assert extra.json()["error_id"] == "invalid_request"

    store.push({"SKILL.md": BUILTIN_MD}, owner=None, is_admin=False, builtin=True)
    reserved = push(anon, BUILTIN_MD)
    assert reserved.status_code == 409
    assert reserved.json()["error_id"] == "skill_name_reserved"


def test_push_refuses_a_secret_naming_file_and_line(alice, store):
    resp = push(alice, **{"references/x.md": f"# Setup\n\ntoken: {GITHUB_TOKEN}\n"})
    assert resp.status_code == 400
    body = resp.json()
    assert body["error_id"] == "skill_secret_detected"
    assert body["detail"] == "references/x.md:3 (GitHub token)"
    assert GITHUB_TOKEN not in resp.text
    assert store.rows == []


def test_everyone_sees_every_skill_sorted_with_owner(alice, bob, store):
    push(bob, SKILL_MD.replace("ops-runbook", "zeta"))
    push(alice)
    push(alice, **{"references/x.md": "ref"})
    store.push({"SKILL.md": BUILTIN_MD}, owner=None, is_admin=False, builtin=True)

    listed = bob.get("/skills").json()
    assert [(s["name"], s["version"], s["owner"], s["builtin"]) for s in listed] == [
        ("ibmi", 1, None, True),
        ("ops-runbook", 2, "alice", False),
        ("zeta", 1, "bob", False),
    ]
    got = bob.get("/skills/ops-runbook").json()
    assert (got["version"], got["owner"], got["versions"]) == (2, "alice", [1, 2])
    assert "files" not in got or got["files"] is None
    v1 = bob.get("/skills/ops-runbook", params={"version": 1, "files": "true"}).json()
    assert v1["version"] == 1
    assert v1["files"] == {"SKILL.md": SKILL_MD}

    missing = bob.get("/skills/nope")
    assert missing.status_code == 404
    assert missing.json()["error_id"] == "skill_not_found"


def test_delete_rules(alice, bob, admin, store):
    store.push({"SKILL.md": BUILTIN_MD}, owner=None, is_admin=False, builtin=True)
    builtin = admin.delete("/skills/ibmi")
    assert (builtin.status_code, builtin.json()["error_id"]) == (409, "skill_builtin")

    first = push(alice).json()
    push(alice, **{"references/x.md": "ref"})

    not_owner = bob.delete("/skills/ops-runbook")
    assert not_owner.status_code == 403
    assert not_owner.json()["error_id"] == "not_skill_owner"
    assert not_owner.json()["detail"] == (
        "Skill 'ops-runbook' belongs to alice; only its owner or an admin may "
        "delete it."
    )

    # A pin on any version guards the delete.
    store.referenced = {first["id"]: ["jobs-agent"]}
    in_use = alice.delete("/skills/ops-runbook")
    assert in_use.status_code == 409
    assert in_use.json()["error_id"] == "skill_in_use"
    assert "jobs-agent" in in_use.json()["detail"]
    store.referenced = {}

    assert alice.delete("/skills/ops-runbook").status_code == 204
    gone = alice.delete("/skills/ops-runbook")
    assert (gone.status_code, gone.json()["error_id"]) == (404, "skill_not_found")

    # An admin may delete anyone's skill.
    push(bob)
    assert admin.delete("/skills/ops-runbook").status_code == 204
