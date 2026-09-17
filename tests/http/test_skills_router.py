"""HTTP-tier tests for ``/skills`` with an in-memory stand-in for the store.

The real store is exercised against Postgres in
``tests/integration/test_skills_store.py``; here the routes' identity split,
status codes and response shapes are the subject.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import skills.router as router_mod
from skills.router import skills_router
from skills.store import (
    SkillNameReservedError,
    SkillRecord,
    parse_skill_files,
)

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\nBody\n"
BUILTIN_MD = "---\nname: ibmi\ndescription: Builtin.\n---\nBody\n"


class FakeStore:
    """Enough of ``SkillsStore`` for the routes: versions per (name, owner)."""

    def __init__(self) -> None:
        self.rows: list[SkillRecord] = []

    def _visible(self, scoped: str | None) -> list[SkillRecord]:
        if scoped is None:
            return list(self.rows)
        return [r for r in self.rows if r.user_id is None or r.user_id == scoped]

    def list_skills(self, *, scoped_user_id: str | None = None) -> list[SkillRecord]:
        out: dict[str, SkillRecord] = {}
        rows = sorted(
            self._visible(scoped_user_id),
            key=lambda r: (r.name, r.user_id is None, -r.version),
        )
        for r in rows:
            out.setdefault(r.name, r)
        return list(out.values())

    def get(self, name: str, *, scoped_user_id=None, version=None):
        rows = [
            r
            for r in self._visible(scoped_user_id)
            if r.name == name and (version is None or r.version == version)
        ]
        rows.sort(key=lambda r: (r.user_id is None, -r.version))
        return rows[0] if rows else None

    def versions(self, name: str, *, user_id: str | None) -> list[int]:
        return sorted(
            r.version for r in self.rows if r.name == name and r.user_id == user_id
        )

    def is_builtin_name(self, name: str) -> bool:
        return any(r.name == name and r.builtin for r in self.rows)

    def push(self, files, *, user_id=None, fallback_name=None, builtin=False):
        parsed = parse_skill_files(files, fallback_name=fallback_name)
        if not builtin and self.is_builtin_name(parsed.name):
            raise SkillNameReservedError(parsed.name)
        owned = [r for r in self.rows if r.name == parsed.name and r.user_id == user_id]
        latest = max(owned, key=lambda r: r.version, default=None)
        if latest and latest.content_hash == parsed.content_hash:
            return latest, "unchanged"
        rec = SkillRecord(
            id=f"id-{len(self.rows) + 1}",
            name=parsed.name,
            version=(latest.version + 1) if latest else 1,
            user_id=user_id,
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

    def version_ids(self, name: str, *, user_id: str | None) -> list[str]:
        return [r.id for r in self.rows if r.name == name and r.user_id == user_id]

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

    def delete(self, name: str, *, user_id: str | None) -> int:
        before = len(self.rows)
        self.rows = [
            r
            for r in self.rows
            if not (r.name == name and r.user_id == user_id and not r.builtin)
        ]
        return before - len(self.rows)


@pytest.fixture
def store(monkeypatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(router_mod, "get_skills_store", lambda: fake)
    return fake


def _app(identity: dict[str, Any] | None) -> FastAPI:
    """Mount the router behind a stub middleware that sets request.state like auth does."""
    app = FastAPI()

    @app.middleware("http")
    async def _stamp(request: Request, call_next):  # type: ignore[no-untyped-def]
        for key, val in (identity or {}).items():
            setattr(request.state, key, val)
        return await call_next(request)

    app.include_router(skills_router)
    return app


@pytest.fixture
def anon(store) -> TestClient:
    """The unauthenticated local stack: no identity at all."""
    return TestClient(_app(None))


@pytest.fixture
def alice(store) -> TestClient:
    """An API-key caller with isolation OFF (today's stacks): creates are stamped,
    reads stay unscoped — exactly agno's components behavior."""
    return TestClient(_app({"user_id": "alice", "scopes": ["agents:run"]}))


@pytest.fixture
def alice_isolated(store) -> TestClient:
    """The same caller once agno user isolation is on (#209)."""
    return TestClient(
        _app(
            {
                "user_id": "alice",
                "scopes": ["agents:run"],
                "user_isolation_enabled": True,
            }
        )
    )


def push(client: TestClient, md: str = SKILL_MD, **extra: Any):
    return client.post("/skills", json={"files": {"SKILL.md": md, **extra}})


# --------------------------------------------------------------------------


def test_push_creates_then_reports_unchanged(anon, store):
    resp = push(anon)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert body["name"] == "ops-runbook"
    assert body["version"] == 1
    assert body["user_id"] is None
    assert body["scripts"] == [] and body["references"] == []
    assert "files" not in body or body["files"] is None

    again = push(anon)
    assert again.status_code == 201
    assert again.json()["action"] == "unchanged"
    assert again.json()["version"] == 1

    assert again.json()["referenced_by"] == []

    changed = push(anon, **{"references/x.md": "ref"}).json()
    assert (changed["action"], changed["version"]) == ("created", 2)
    assert changed["references"] == ["x.md"]


def test_push_reports_components_pinning_older_versions(anon, store):
    first = push(anon).json()
    store.referenced = {first["id"]: ["jobs-agent", "sql-helper"]}

    second = push(anon, **{"references/x.md": "ref"}).json()
    assert second["version"] == 2
    assert second["referenced_by"] == [
        {"component_id": "jobs-agent", "name": "Jobs-Agent", "version": 1},
        {"component_id": "sql-helper", "name": "Sql-Helper", "version": 1},
    ]


def test_push_stamps_creator_even_without_isolation(alice):
    resp = push(alice)
    assert resp.status_code == 201
    assert resp.json()["user_id"] == "alice"


def test_push_rejects_bad_bundle_and_reserved_name(anon, store):
    resp = anon.post("/skills", json={"files": {"references/a.md": "x"}})
    assert resp.status_code == 400
    assert any("SKILL.md" in e for e in resp.json()["detail"])
    resp = anon.post("/skills", json={"files": {"SKILL.md": SKILL_MD}, "extra": 1})
    assert resp.status_code == 422

    store.push({"SKILL.md": BUILTIN_MD}, builtin=True)
    resp = push(anon, BUILTIN_MD)
    assert resp.status_code == 409
    assert "reserved" in resp.json()["detail"]


def test_list_and_get_show_latest_with_versions(anon):
    push(anon)
    push(anon, **{"references/x.md": "ref"})
    listed = anon.get("/skills").json()
    assert [(s["name"], s["version"]) for s in listed] == [("ops-runbook", 2)]
    got = anon.get("/skills/ops-runbook").json()
    assert got["version"] == 2
    assert got["versions"] == [1, 2]
    assert "files" not in got or got["files"] is None
    v1 = anon.get("/skills/ops-runbook", params={"version": 1, "files": "true"}).json()
    assert v1["version"] == 1
    assert v1["files"] == {"SKILL.md": SKILL_MD}
    assert anon.get("/skills/nope").status_code == 404


def test_scoped_visibility_owned_shadows_shared(anon, alice_isolated, store):
    push(anon)  # shared row
    store.push({"SKILL.md": BUILTIN_MD}, builtin=True)
    store.push({"SKILL.md": SKILL_MD.replace("Ops triage.", "Bob's.")}, user_id="bob")
    mine = push(alice_isolated, SKILL_MD.replace("Ops triage.", "Alice's."))
    assert mine.json()["user_id"] == "alice"

    names = {s["name"]: s for s in alice_isolated.get("/skills").json()}
    assert set(names) == {"ops-runbook", "ibmi"}
    assert names["ops-runbook"]["description"] == "Alice's."  # owned wins over shared
    # Unscoped sees one row per name too, owned rows first.
    assert {s["name"] for s in anon.get("/skills").json()} == {"ops-runbook", "ibmi"}


def test_delete_rules(anon, alice_isolated, store):
    store.push({"SKILL.md": BUILTIN_MD}, builtin=True)
    assert anon.delete("/skills/ibmi").status_code == 409
    shared = push(anon).json()  # shared
    store.referenced = {shared["id"]: ["jobs-agent"]}
    guarded = anon.delete("/skills/ops-runbook")
    assert guarded.status_code == 409
    assert "jobs-agent" in guarded.json()["detail"]
    store.referenced = {}
    assert alice_isolated.delete("/skills/ops-runbook").status_code == 403
    push(alice_isolated, SKILL_MD.replace("Ops triage.", "Alice's."))
    assert alice_isolated.delete("/skills/ops-runbook").status_code == 204
    # Alice's row is gone; the shared one survives and is visible again.
    assert alice_isolated.get("/skills/ops-runbook").json()["user_id"] is None
    assert anon.delete("/skills/ops-runbook").status_code == 204
    assert anon.delete("/skills/ops-runbook").status_code == 404
