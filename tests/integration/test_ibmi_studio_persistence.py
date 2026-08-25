"""Integration tier — IBMiStudioTools against a real agno PostgresDb.

Proves the keystone contract end-to-end: an agent built by ``create_agent``
persists a DB-backed config (the fixed IBM i CLI toolkit + custom SQL tools in
``dependencies.ibmi_tools``, no on-disk path), rehydrates through
``Agent.from_dict(registry=IxoraRegistry)`` with HITL flags and the run_tool
describe→run pre_hook intact, and stays byte-identical to the declarative
``/agents:apply`` router path.

Uses the tier's own agno DB (``agentos_test``); every component is hard-deleted
on teardown, so no schema-level isolation is needed.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator

import pytest

from agents.tools.ibmi_studio import IBMiStudioTools
from agents.tools.ibmi_studio_shared import _IBMI_CLI_TOOLS

_MODEL_ID = "anthropic:claude-sonnet-4-6"

_TOOL_YAML = """tools:
  active_jobs:
    source: default
    description: List active jobs on the system
    statement: SELECT 1 FROM SYSIBM.SYSDUMMY1
    security:
      readOnly: true
"""


@pytest.fixture
def studio_db(test_engine):  # type: ignore[no-untyped-def]
    """Real agno PostgresDb on the test engine; skip only if Postgres is down.

    Depends on ``test_engine`` so ``get_postgres_db()`` resolves to the test
    database rather than the developer's live stack. The probe catches
    ``OperationalError`` alone — a schema error such as ``MigrationRequiredError``
    means the bootstrap migration did not do its job and must fail, not skip.
    """
    from sqlalchemy.exc import OperationalError

    from db import get_postgres_db

    db = get_postgres_db()
    try:
        db.get_component("__studio_probe__")  # cheap reachability probe
    except OperationalError as exc:  # pragma: no cover — infra gate
        pytest.skip(f"Postgres unavailable: {exc}")
    return db


@pytest.fixture
def studio_registry(monkeypatch):  # type: ignore[no-untyped-def]
    # SlackTools constructs eagerly; a dummy token keeps create_registry() happy
    # in CI without a real Slack workspace (no network at construction).
    monkeypatch.setenv("SLACK_TOKEN", "xoxb-test-dummy")
    from registry import create_registry

    return create_registry()


@pytest.fixture
def studio(studio_registry, studio_db):  # type: ignore[no-untyped-def]
    return IBMiStudioTools(
        registry=studio_registry,
        db=studio_db,
        requires_confirmation_tools=[
            "create_agent",
            "edit_agent",
            "create_tool_yaml",
            "archive_component",
            "delete_version",
        ],
    )


@pytest.fixture
def created(studio_db) -> Iterator[list[str]]:  # type: ignore[no-untyped-def]
    ids: list[str] = []
    yield ids
    for cid in ids:
        try:
            studio_db.delete_component(cid, hard_delete=True)
        except Exception:  # pragma: no cover — best-effort cleanup
            pass


def _toolset() -> str:
    from agents.utils.tools import list_toolsets

    return sorted(list_toolsets())[0]


def test_create_persists_db_backed_config(studio, studio_db, created) -> None:
    res = json.loads(
        studio.create_agent(
            name=f"itest-{uuid.uuid4().hex[:8]}",
            instructions="Test agent.",
            model_id=_MODEL_ID,
            toolsets=[_toolset()],
            ibmi_tools_yaml=_TOOL_YAML,
        )
    )
    assert res["ok"] is True
    cid = res["id"]
    created.append(cid)
    assert res["stage"] == "published"

    cfg = studio_db.get_config(cid)["config"]
    # Fixed IBM i CLI toolkit, stamped verbatim.
    assert [t["name"] for t in cfg["tools"]] == [t["name"] for t in _IBMI_CLI_TOOLS]
    deps = cfg["dependencies"]
    # Custom tools live in the config; no on-disk path, no placeholders.
    assert isinstance(deps["ibmi_tools"], str)
    assert "active_jobs" in deps["ibmi_tools"]
    assert "active_jobs" in deps["ibmi_extra_tools"]
    assert "ibmi_tools_dir" not in deps
    assert "${DB2i_" not in deps["ibmi_tools"]


@pytest.mark.xfail(
    reason="agno 3.0 rehydrates tools via Registry.rehydrate_functions, which never "
    "calls IxoraRegistry.rehydrate_function; name-only tool dicts pass through "
    "unresolved until ibmi-agi/ixora#206 lands",
    strict=True,
)
def test_rehydrates_with_hitl_and_prehook(studio, studio_db, studio_registry, created):
    from agno.agent import Agent

    res = json.loads(
        studio.create_agent(
            name=f"itest-{uuid.uuid4().hex[:8]}",
            instructions="Test agent.",
            model_id=_MODEL_ID,
            toolsets=[_toolset()],
            ibmi_tools_yaml=_TOOL_YAML,
        )
    )
    cid = res["id"]
    created.append(cid)

    cfg = studio_db.get_config(cid)["config"]
    agent = Agent.from_dict(cfg, registry=studio_registry)
    by_name = {getattr(t, "name", None): t for t in (agent.tools or [])}

    # Every fixed CLI tool rehydrates as a live Function.
    for t in _IBMI_CLI_TOOLS:
        assert t["name"] in by_name
    # HITL write-gates survive the round-trip.
    assert by_name["validate_and_run_sql"].requires_confirmation is True
    assert by_name["run_cl"].requires_confirmation is True
    # The describe→run gate (pre_hook) survives.
    assert by_name["run_tool"].pre_hook is not None


def test_edit_drafts_new_version_with_new_tools(studio, studio_db, created) -> None:
    res = json.loads(
        studio.create_agent(
            name=f"itest-{uuid.uuid4().hex[:8]}",
            instructions="Test agent.",
            model_id=_MODEL_ID,
            toolsets=[_toolset()],
            ibmi_tools_yaml=_TOOL_YAML,
        )
    )
    cid = res["id"]
    created.append(cid)

    new_yaml = _TOOL_YAML.replace("active_jobs", "system_status")
    edit = json.loads(studio.edit_agent(cid, ibmi_tools_yaml=new_yaml))
    assert edit["ok"] is True
    # Versioning on → edits draft (published stays live until publish_component).
    assert edit["stage"] == "draft"

    draft = studio_db.get_config(cid, version=edit["version"])["config"]
    assert "system_status" in draft["dependencies"]["ibmi_tools"]
    assert "system_status" in draft["dependencies"]["ibmi_extra_tools"]


def test_golden_config_matches_router(studio, studio_db, created) -> None:
    """The LLM path and the declarative router path produce identical configs."""
    import yaml

    from app.agents_builder_router import ApplyAgentRequest, _build_full_config

    toolset = _toolset()
    # Same display name on both paths — the config carries `name` (the component
    # id, which differs, is not in the config).
    name = f"itest-golden-{uuid.uuid4().hex[:8]}"
    res = json.loads(
        studio.create_agent(
            name=name,
            instructions="Test agent.",
            model_id=_MODEL_ID,
            toolsets=[toolset],
            ibmi_tools_yaml=_TOOL_YAML,
        )
    )
    cid = res["id"]
    created.append(cid)
    studio_cfg = studio_db.get_config(cid)["config"]

    # Equivalent declarative manifest: the same tools as a single file fragment.
    body = ApplyAgentRequest(
        name=name,
        instructions="Test agent.",
        model=_MODEL_ID,
        toolsets=[toolset],
        ibmiTools=[yaml.safe_load(_TOOL_YAML)],
        mode="create",
    )
    router_cfg, _, _ = _build_full_config(body, "router-id")

    # Normalize through JSON (DB round-trip vs in-memory) before comparing.
    assert json.loads(json.dumps(studio_cfg)) == json.loads(json.dumps(router_cfg))
