"""End-to-end over HTTP on real Postgres: the CLI write path.

Mounts agno's *real* components router next to Ixora's compile and skills
routers on the test database and drives exactly what ``ixora agents
create|apply|update`` does:

1. ``POST /skills`` (a platform skill the manifest names)
2. ``POST /components:compile``
3. ``POST /components`` with the compiled body (agno mints the id when the
   manifest has none)
4. ``GET /components/{id}/configs/current`` → diff → ``POST
   /components/{id}/configs`` with ``guard.latest_version``; a stale guard is
   a 409
5. the stored agent loads through agno's own ``get_agent_by_id`` with the
   skill attached
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from agno.agent.agent import get_agent_by_id
from agno.os.routers.components import get_components_router
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app._skills_attach  # noqa: F401  — installs the from_dict patch
import skills.loader as loader_mod
from app.manifest import manifest_router
from skills.loader import clear_cache
from skills.router import skills_router

SKILL_MD = "---\nname: ops-runbook\ndescription: Ops triage.\n---\n# Runbook\n"
MODEL = "anthropic:claude-sonnet-4-6"


@pytest.fixture
def agno_db(test_engine, bound_engine):  # type: ignore[no-untyped-def]
    from db import get_postgres_db

    return get_postgres_db()


@pytest.fixture
def created(agno_db) -> Iterator[list[str]]:  # type: ignore[no-untyped-def]
    ids: list[str] = []
    yield ids
    for cid in ids:
        try:
            agno_db.delete_component(cid, hard_delete=True)
        except Exception:  # pragma: no cover — best-effort cleanup
            pass


@pytest.fixture
def client(agno_db, monkeypatch, tmp_path: Path) -> TestClient:  # type: ignore[no-untyped-def]
    from registry import create_registry

    monkeypatch.setattr(loader_mod, "SKILLS_RAMDIR", tmp_path)
    clear_cache()
    app = FastAPI()
    app.include_router(manifest_router)
    app.include_router(skills_router)
    app.include_router(get_components_router(os_db=agno_db, registry=create_registry()))
    return TestClient(app)


def _compile(client: TestClient, manifest: dict, base: dict | None = None) -> dict:
    resp = client.post("/components:compile", json={"manifest": manifest, "base": base})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_cli_write_path_end_to_end(client, agno_db, created):
    # 1. platform skill
    resp = client.post("/skills", json={"files": {"SKILL.md": SKILL_MD}})
    assert resp.status_code == 201, resp.text
    skill = resp.json()

    # 2. compile — no id, so agno mints one from the name
    manifest = {
        "name": "E2E Jobs Monitor",
        "model": MODEL,
        "instructions": "Prefer named SQL tools.",
        "tools": {"toolsets": ["daily_health"]},
        "skills": ["ops-runbook"],
        "metadata": {"owner": "e2e"},
    }
    compiled = _compile(client, manifest)
    component = compiled["component"]
    assert component["component_id"] is None
    assert component["config"]["dependencies"]["skills"] == [
        {"id": skill["id"], "name": "ops-runbook", "version": 1}
    ]

    # 3. create through agno's native route with the compiled body verbatim
    resp = client.post("/components", json=component)
    assert resp.status_code == 201, resp.text
    row = resp.json()
    cid = row["component_id"]
    created.append(cid)
    assert cid == "e2e-jobs-monitor"
    assert row["current_version"] == 1
    assert row["metadata"] == {
        "owner": "e2e",
        "ixora": {"manifest_version": "ixora/v1"},
    }

    # 4a. apply with no change: the current config equals the compiled one
    current = client.get(f"/components/{cid}/configs/current").json()
    assert current["stage"] == "published"
    assert current["config"] == component["config"]

    # 4b. apply with a change, guarded on the version just read
    changed = _compile(client, {**manifest, "instructions": "Be terse."})
    resp = client.post(
        f"/components/{cid}/configs",
        json={
            "config": changed["component"]["config"],
            "stage": "published",
            "guard": {"latest_version": current["version"]},
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["version"] == 2

    # 4c. a stale guard (someone else wrote first) is a first-class 409
    resp = client.post(
        f"/components/{cid}/configs",
        json={
            "config": changed["component"]["config"],
            "stage": "published",
            "guard": {"latest_version": current["version"]},
        },
    )
    assert resp.status_code == 409, resp.text

    # 4d. update = compile with base, then the same guarded write
    current = client.get(f"/components/{cid}/configs/current").json()
    merged = _compile(client, {"skills": []}, base=current["config"])
    assert "skills" not in merged["component"]["config"]["dependencies"]
    assert merged["component"]["config"]["instructions"] == "Be terse."

    # 5. the stored agent loads with the skill attached (version 2 still has it)
    from registry import create_registry

    agent = get_agent_by_id(agno_db, cid, registry=create_registry())
    assert agent is not None
    assert agent.instructions == "Be terse."
    assert agent.skills is not None
    assert agent.skills.get_skill_names() == ["ops-runbook"]

    # The skill cannot be deleted while a current config references it.
    resp = client.delete("/skills/ops-runbook")
    assert resp.status_code == 409
    assert cid in resp.json()["detail"]


def test_explicit_id_is_validated_by_agno_too(client, agno_db, created):
    compiled = _compile(
        client, {"id": "explicit-id", "name": "Explicit", "model": MODEL}
    )
    resp = client.post("/components", json=compiled["component"])
    assert resp.status_code == 201, resp.text
    created.append("explicit-id")
    assert resp.json()["component_id"] == "explicit-id"
    # create semantics: agno 3.0 answers a taken id with 400 "not available"
    # (a ValueError from the db layer), never a duplicate row — the CLI maps
    # that to its "already exists, use apply/update" message.
    resp = client.post("/components", json=compiled["component"])
    assert resp.status_code == 400, resp.text
    assert "not available" in resp.json()["detail"]
