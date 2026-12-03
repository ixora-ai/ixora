"""HTTP-tier tests for ``/skills`` with an in-memory stand-in for the store.

The real store is exercised against Postgres in
``tests/integration/test_skills_store.py``; here the routes' scope rules
(who pushes and deletes where, what a name resolves to for each caller, what
``?scope`` and ``?owner`` address), status codes, error ids and response
shapes are the subject. Each request authenticates as in token mode
(the ``callers`` fixture).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import skills.router as router_mod
from auth.principals import Principal
from skills import secret_scan
from skills.router import skills_router
from skills.store import (
    PERSONAL,
    SCOPES,
    SkillRecord,
    SkillSecretError,
    parse_skill_files,
)
from tests.http.conftest import Callers

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\nBody\n"
IBMI_MD = "---\nname: ibmi\ndescription: {who}.\n---\nBody\n"
GITHUB_TOKEN = "ghp_" + "a1B2" * 9

ALICE = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
BOB = Principal(uuid4(), "bob", "member", False, credential_id=str(uuid4()))
CAROL = Principal(uuid4(), "carol", "member", False, credential_id=str(uuid4()))
ADMIN = Principal(uuid4(), "admin", "admin", True, credential_id=str(uuid4()))
# A service account alice minted: it acts for her.
ALICE_SA = Principal(
    ALICE.id, "alice", "member", False, via="sa:ci-nightly", credential_id=str(uuid4())
)


class FakeStore:
    """Enough of ``SkillsStore`` for the routes: one list of rows, each in a
    namespace ``(scope, owner)``."""

    def __init__(self) -> None:
        self.rows: list[SkillRecord] = []
        self.referenced: dict[str, list[str]] = {}  # skill id -> component ids

    def _named(self, name: str, scope: str, owner: str | None) -> list[SkillRecord]:
        return sorted(
            (
                r
                for r in self.rows
                if (r.name, r.scope, r.owner) == (name, scope, owner)
            ),
            key=lambda r: -r.version,
        )

    def list_skills(self, *, owner=None, scope=None):
        latest: dict[tuple[str, str, str | None], SkillRecord] = {}
        for r in self.rows:
            if owner is not None and (r.scope, r.owner) != (PERSONAL, owner):
                continue
            if scope is not None and r.scope != scope:
                continue
            key = (r.name, r.scope, r.owner)
            if key not in latest or latest[key].version < r.version:
                latest[key] = r
        return sorted(
            latest.values(),
            key=lambda r: (r.name, SCOPES.index(r.scope), r.owner or ""),
        )

    def resolve(self, name, *, person, scope=None):
        for candidate in SCOPES:
            if scope is not None and candidate != scope:
                continue
            owner = person if candidate == PERSONAL else None
            if candidate == PERSONAL and person is None:
                continue
            if self._named(name, candidate, owner):
                return candidate, owner
        return None

    def get(self, name, *, scope, owner=None, version=None):
        rows = [
            r for r in self._named(name, scope, owner) if version in (None, r.version)
        ]
        return rows[0] if rows else None

    def versions(self, name, *, scope, owner=None):
        return sorted(r.version for r in self._named(name, scope, owner))

    def version_ids(self, name, *, scope, owner=None):
        return [r.id for r in self._named(name, scope, owner)]

    def push(self, files, *, scope, owner=None, pushed_by=None, fallback_name=None):
        parsed = parse_skill_files(files, fallback_name=fallback_name)
        if scope != "builtin":
            findings = secret_scan.scan(parsed.files)
            if findings:
                raise SkillSecretError(findings)
        owner = owner if scope == PERSONAL else None
        rows = self._named(parsed.name, scope, owner)
        latest = rows[0] if rows else None
        if latest and latest.content_hash == parsed.content_hash:
            return latest, "unchanged"
        rec = SkillRecord(
            id=f"id-{len(self.rows) + 1}",
            name=parsed.name,
            version=(latest.version + 1) if latest else 1,
            scope=scope,
            owner=owner,
            description=parsed.description,
            instructions=parsed.instructions,
            frontmatter=parsed.frontmatter,
            files=parsed.files,
            content_hash=parsed.content_hash,
            created_at=datetime(2026, 9, 17, tzinfo=UTC),
        )
        self.rows.append(rec)
        return rec, "created"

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

    def delete(self, name, *, scope, owner=None):
        before = len(self.rows)
        self.rows = [
            r for r in self.rows if (r.name, r.scope, r.owner) != (name, scope, owner)
        ]
        return before - len(self.rows)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    fake = FakeStore()
    monkeypatch.setattr(router_mod, "get_skills_store", lambda: fake)
    return fake


@pytest.fixture
def as_(callers: Callers, store: FakeStore) -> Callable[..., TestClient]:
    def _client(principal: Principal, scopes: list[str] | None = None) -> TestClient:
        app = FastAPI()
        app.include_router(skills_router)
        return callers.client(app, principal, scopes)

    return _client


def push(client: TestClient, md: str = SKILL_MD, scope: str | None = None, **extra):
    body: dict[str, Any] = {"files": {"SKILL.md": md, **extra}}
    if scope is not None:
        body["scope"] = scope
    return client.post("/skills", json=body)


def _seed_ibmi_everywhere(store: FakeStore) -> None:
    """``ibmi`` in every namespace: builtin, instance, alice's and bob's."""
    store.push({"SKILL.md": IBMI_MD.format(who="Builtin")}, scope="builtin")
    store.push({"SKILL.md": IBMI_MD.format(who="Shop")}, scope="instance")
    store.push({"SKILL.md": IBMI_MD.format(who="Alice")}, scope=PERSONAL, owner="alice")
    store.push({"SKILL.md": IBMI_MD.format(who="Bob")}, scope=PERSONAL, owner="bob")


# --------------------------------------------------------------------------
# push
# --------------------------------------------------------------------------


def test_push_creates_a_personal_skill_then_reports_unchanged(as_, store):
    alice = as_(ALICE)
    resp = push(alice)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["action"] == "created"
    assert (body["name"], body["version"], body["scope"], body["owner"]) == (
        "ops-runbook",
        1,
        "personal",
        "alice",
    )
    assert body["builtin"] is False
    assert "user_id" not in body
    assert body["files"] is None

    again = push(alice).json()
    assert (again["action"], again["version"], again["referenced_by"]) == (
        "unchanged",
        1,
        [],
    )
    changed = push(alice, **{"references/x.md": "ref"}).json()
    assert (changed["action"], changed["version"]) == ("created", 2)
    assert changed["references"] == ["x.md"]


def test_push_reports_components_pinning_older_versions(as_, store):
    alice = as_(ALICE)
    first = push(alice).json()
    store.referenced = {first["id"]: ["jobs-agent", "sql-helper"]}

    second = push(alice, **{"references/x.md": "ref"}).json()
    assert second["version"] == 2
    assert second["referenced_by"] == [
        {"component_id": "jobs-agent", "name": "Jobs-Agent", "version": 1},
        {"component_id": "sql-helper", "name": "Sql-Helper", "version": 1},
    ]


def test_a_service_account_pushes_into_its_persons_scope(as_, store):
    body = push(as_(ALICE_SA, ["skills:read", "skills:write"])).json()
    assert (body["scope"], body["owner"]) == ("personal", "alice")


def test_two_people_push_the_same_name_into_their_own_scopes(as_, store):
    assert push(as_(ALICE)).json()["owner"] == "alice"
    bob = push(as_(BOB), SKILL_MD.replace("Ops triage.", "Bob's.")).json()
    assert (bob["action"], bob["version"], bob["owner"]) == ("created", 1, "bob")


def test_instance_pushes_need_an_admin(as_, store):
    refused = push(as_(ALICE), scope="instance")
    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "Only an admin may push an instance skill.",
        "error_id": "admin_required",
    }
    assert store.rows == []

    body = push(as_(ADMIN), scope="instance").json()
    assert (body["scope"], body["owner"], body["version"]) == ("instance", None, 1)


def test_an_instance_skill_may_take_a_builtin_name(as_, store):
    store.push({"SKILL.md": IBMI_MD.format(who="Builtin")}, scope="builtin")
    resp = push(as_(ADMIN), IBMI_MD.format(who="Shop"), scope="instance")
    assert resp.status_code == 201
    assert (resp.json()["scope"], resp.json()["version"]) == ("instance", 1)


def test_push_refusals(as_, store):
    admin = as_(ADMIN)
    bad = admin.post("/skills", json={"files": {"references/a.md": "x"}})
    assert (bad.status_code, bad.json()["error_id"]) == (400, "skill_invalid")
    assert "SKILL.md" in bad.json()["detail"]

    extra = admin.post("/skills", json={"files": {"SKILL.md": SKILL_MD}, "extra": 1})
    assert (extra.status_code, extra.json()["error_id"]) == (422, "invalid_request")

    builtin = push(admin, scope="builtin")
    assert (builtin.status_code, builtin.json()["error_id"]) == (422, "invalid_request")


def test_push_refuses_a_skill_md_of_blank_lines_at_once(as_, store):
    # The frontmatter regex retried from every blank line and scanned to the
    # end from each: 32,000 took about 4 s, the 1 MiB bundle cap about an hour,
    # all on the single API worker.
    started = time.monotonic()
    resp = push(as_(ALICE), "---" + "\n" * 32_000)
    elapsed = time.monotonic() - started

    assert (resp.status_code, resp.json()["error_id"]) == (400, "skill_invalid")
    assert resp.json()["detail"] == "SKILL.md must start with YAML frontmatter (---)"
    assert elapsed < 0.5
    assert store.rows == []


def test_push_refuses_yaml_aliases_in_the_frontmatter(as_, store):
    # safe_load returns an alias as a shared reference, and storing the
    # frontmatter (JSONB) or returning it writes each one out in full: nine
    # levels of nine fit in about 400 bytes and make about 390 million values.
    levels = "".join(
        f"  l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 4)}]\n" for n in range(1, 4)
    )
    md = (
        "---\nname: bomb\ndescription: A skill.\nmetadata:\n"
        "  l0: &l0 [x, x, x, x]\n" + levels + "---\n# Body\n"
    )
    resp = push(as_(ALICE), md)

    assert (resp.status_code, resp.json()["error_id"]) == (400, "skill_invalid")
    assert resp.json()["detail"].startswith(
        "SKILL.md frontmatter is not valid YAML: anchors and aliases "
        "(&name, *name) are not allowed"
    )
    assert store.rows == []


def test_push_refuses_frontmatter_nested_too_deeply(as_, store):
    # 2,000 nested lists exceed Python's recursion limit while YAML composes.
    md = (
        "---\nname: deep\ndescription: A skill.\nmetadata:\n  a: "
        + "[" * 2000
        + "]" * 2000
        + "\n---\n# Body\n"
    )
    resp = push(as_(ALICE), md)

    assert (resp.status_code, resp.json()["error_id"]) == (400, "skill_invalid")
    assert resp.json()["detail"].startswith("SKILL.md frontmatter is not valid YAML")
    assert store.rows == []


def test_push_refuses_a_secret_naming_file_and_line(as_, store):
    resp = push(
        as_(ALICE), **{"references/x.md": f"# Setup\n\ntoken: {GITHUB_TOKEN}\n"}
    )
    assert resp.status_code == 400
    body = resp.json()
    assert body["error_id"] == "skill_secret_detected"
    assert body["detail"] == "references/x.md:3 (GitHub token)"
    assert GITHUB_TOKEN not in resp.text
    assert store.rows == []


# --------------------------------------------------------------------------
# list and get: what a name resolves to for each caller
# --------------------------------------------------------------------------


def test_every_member_lists_every_scope(as_, store):
    _seed_ibmi_everywhere(store)
    everything = [
        ("ibmi", "personal", "alice", False),
        ("ibmi", "personal", "bob", False),
        ("ibmi", "instance", None, False),
        ("ibmi", "builtin", None, True),
    ]
    for caller in (ALICE, CAROL, ADMIN):
        rows = as_(caller).get("/skills").json()
        assert [
            (s["name"], s["scope"], s["owner"], s["builtin"]) for s in rows
        ] == everything

    carol = as_(CAROL)
    instance = carol.get("/skills", params={"scope": "instance"}).json()
    assert [s["scope"] for s in instance] == ["instance"]
    personal = carol.get("/skills", params={"scope": "personal"}).json()
    assert [s["owner"] for s in personal] == ["alice", "bob"]
    bobs = carol.get("/skills", params={"owner": "bob"}).json()
    assert [(s["scope"], s["owner"]) for s in bobs] == [("personal", "bob")]
    wrong = carol.get("/skills", params={"owner": "bob", "scope": "instance"})
    assert (wrong.status_code, wrong.json()["error_id"]) == (422, "invalid_request")


@pytest.mark.parametrize(
    ("caller", "expected"),
    [
        (ALICE, ("personal", "alice")),
        (BOB, ("personal", "bob")),
        (CAROL, ("instance", None)),
    ],
    ids=["alice", "bob", "carol"],
)
def test_a_name_resolves_personal_then_instance_then_builtin(
    as_, store, caller, expected
):
    _seed_ibmi_everywhere(store)
    got = as_(caller).get("/skills/ibmi").json()
    assert (got["scope"], got["owner"]) == expected
    assert got["versions"] == [1]

    builtin = as_(caller).get("/skills/ibmi", params={"scope": "builtin"}).json()
    assert (builtin["scope"], builtin["description"]) == ("builtin", "Builtin.")


def test_without_an_instance_skill_carol_gets_the_builtin(as_, store):
    _seed_ibmi_everywhere(store)
    assert (
        as_(ADMIN).delete("/skills/ibmi", params={"scope": "instance"}).status_code
        == 204
    )
    assert as_(CAROL).get("/skills/ibmi").json()["scope"] == "builtin"
    assert as_(ALICE).get("/skills/ibmi").json()["scope"] == "personal"


def test_get_versions_and_files(as_, store):
    alice = as_(ALICE)
    push(alice)
    push(alice, **{"references/x.md": "ref"})
    got = alice.get("/skills/ops-runbook").json()
    assert (got["version"], got["versions"]) == (2, [1, 2])
    v1 = alice.get("/skills/ops-runbook", params={"version": 1, "files": "true"}).json()
    assert v1["version"] == 1
    assert v1["files"] == {"SKILL.md": SKILL_MD}

    no_version = alice.get("/skills/ops-runbook", params={"version": 9})
    assert (no_version.status_code, no_version.json()["error_id"]) == (
        404,
        "skill_not_found",
    )


def test_a_bare_name_never_reaches_another_members_skill(as_, store):
    push(as_(BOB))
    alice = as_(ALICE)
    for resp in (
        alice.get("/skills/ops-runbook"),
        alice.get("/skills/ops-runbook", params={"scope": "personal"}),
        alice.delete("/skills/ops-runbook"),
    ):
        assert resp.status_code == 404
        assert resp.json()["error_id"] == "skill_not_found"


def test_any_member_reads_another_members_skill_by_owner(as_, store):
    _seed_ibmi_everywhere(store)
    for caller in (CAROL, ADMIN):
        got = as_(caller).get(
            "/skills/ibmi", params={"scope": "personal", "owner": "bob"}
        )
        assert got.status_code == 200, got.text
        body = got.json()
        assert (body["owner"], body["description"], body["versions"]) == (
            "bob",
            "Bob.",
            [1],
        )
    files = as_(CAROL).get("/skills/ibmi", params={"owner": "bob", "files": "true"})
    assert files.json()["files"] == {"SKILL.md": IBMI_MD.format(who="Bob")}

    wrong = as_(CAROL).get("/skills/ibmi", params={"owner": "bob", "scope": "instance"})
    assert (wrong.status_code, wrong.json()["error_id"]) == (422, "invalid_request")
    missing = as_(CAROL).get("/skills/ibmi", params={"owner": "carol"})
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Skill 'ibmi' (personal: carol) not found"


def test_only_the_owner_or_an_admin_deletes_a_personal_skill(as_, store):
    _seed_ibmi_everywhere(store)
    refused = as_(CAROL).delete("/skills/ibmi", params={"owner": "bob"})
    assert refused.status_code == 403
    assert refused.json() == {
        "detail": "Skill 'ibmi' (personal: bob) — only its owner or an admin can "
        "delete it.",
        "error_id": "not_skill_owner",
    }
    assert store.versions("ibmi", scope="personal", owner="bob") == [1]

    # Naming yourself as the owner is your own skill.
    assert as_(BOB).delete("/skills/ibmi", params={"owner": "bob"}).status_code == 204
    assert store.versions("ibmi", scope="personal", owner="bob") == []


# --------------------------------------------------------------------------
# delete
# --------------------------------------------------------------------------


def test_delete_rules(as_, store):
    _seed_ibmi_everywhere(store)
    alice, admin = as_(ALICE), as_(ADMIN)

    builtin = admin.delete("/skills/ibmi", params={"scope": "builtin"})
    assert builtin.status_code == 409
    assert builtin.json() == {
        "detail": "Skill 'ibmi' (builtin) is builtin and cannot be deleted",
        "error_id": "skill_builtin",
    }
    instance = alice.delete("/skills/ibmi", params={"scope": "instance"})
    assert instance.status_code == 403
    assert instance.json() == {
        "detail": "Skill 'ibmi' (instance) — only an admin can delete it.",
        "error_id": "admin_required",
    }

    # A bare name deletes the caller's own skill, not the instance one.
    assert alice.delete("/skills/ibmi").status_code == 204
    assert store.versions("ibmi", scope="personal", owner="alice") == []
    assert store.versions("ibmi", scope="instance") == [1]

    # An admin removes someone's personal skill by naming them.
    assert admin.delete("/skills/ibmi", params={"owner": "bob"}).status_code == 204
    assert store.versions("ibmi", scope="personal", owner="bob") == []

    # A pin on any version guards the delete.
    [instance_row] = [r for r in store.rows if r.scope == "instance"]
    store.referenced = {instance_row.id: ["jobs-agent"]}
    in_use = admin.delete("/skills/ibmi", params={"scope": "instance"})
    assert in_use.status_code == 409
    assert in_use.json()["error_id"] == "skill_in_use"
    assert in_use.json()["detail"].startswith(
        "Skill 'ibmi' (instance) is referenced by the current config of: jobs-agent."
    )
    store.referenced = {}
    assert admin.delete("/skills/ibmi", params={"scope": "instance"}).status_code == 204
    gone = alice.delete("/skills/ibmi", params={"scope": "instance"})
    assert gone.json() == {
        "detail": "Skill 'ibmi' (instance) not found",
        "error_id": "skill_not_found",
    }
