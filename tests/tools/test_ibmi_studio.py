"""Unit tests for IBMiStudioTools surface + the DB-stored-tools plumbing.

No infra: a minimal stand-in registry is enough to assert the registered
tool-name set, and the canonicalization / dependency / materialization helpers
are pure. The DB round-trip + router byte-equality live in the integration tier.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from agents.tools.ibmi_studio import IBMiStudioTools
from agents.tools.ibmi_studio_shared import (
    _apply_learning,
    _build_dependencies,
    _canonicalize_tools_yaml,
)

_VALID_TOOL_YAML = """
tools:
  active_jobs:
    description: "List active jobs"
    statement: |
      SELECT JOB_NAME FROM TABLE(QSYS2.ACTIVE_JOB_INFO()) X
      FETCH FIRST :limit ROWS ONLY
    parameters:
      - name: limit
        type: integer
        default: 10
        min: 1
        max: 100
    security:
      readOnly: true
"""


def _registry() -> Any:
    """Minimal registry: StudioTools.__init__ only reads ``.dbs``."""
    return SimpleNamespace(
        dbs=[], models=[], tools=[], agents=[], functions=[], teams=[], workflows=[]
    )


@pytest.fixture
def studio() -> IBMiStudioTools:
    return IBMiStudioTools(
        registry=_registry(),
        requires_confirmation_tools=[
            "create_agent",
            "edit_agent",
            "create_tool_yaml",
            "archive_component",
            "delete_version",
        ],
    )


# --------------------------------------------------------------------------
# Tool surface — the §9 #3 guard: a future agno bump that changes registration
# (or re-adds a dropped tool) fails loudly here.
# --------------------------------------------------------------------------

_EXPECTED_SYNC_TOOLS = {
    # inherited from StudioTools (agents-only + versioning)
    "list_learning",
    "list_components",
    "get_component",
    "create_agent",
    "edit_agent",
    "run_agent",
    "validate_component",
    "archive_component",
    "restore_component",
    "list_versions",
    "publish_component",
    "set_current_version",
    "delete_version",
    # IBM i additions
    "get_tool_yaml_schema",
    "create_tool_yaml",
    "get_agent_tools",
    "list_available_toolsets",
    "list_available_models",
    "list_available_databases",
}

_DROPPED = {
    "list_tools",
    "list_functions",
    "list_models",
    "list_knowledge",
    "list_schemas",
}


def test_registered_tool_set_is_exact(studio: IBMiStudioTools) -> None:
    assert set(studio.functions.keys()) == _EXPECTED_SYNC_TOOLS


def test_dropped_studio_tools_absent(studio: IBMiStudioTools) -> None:
    for name in _DROPPED:
        assert name not in studio.functions
        assert name not in studio.async_functions


def test_sync_overrides_not_shadowed_by_async(studio: IBMiStudioTools) -> None:
    # AgentOS runs async; the parent async create/edit variants (different
    # signature) must not survive to shadow our sync overrides.
    assert "create_agent" not in studio.async_functions
    assert "edit_agent" not in studio.async_functions


def test_create_agent_override_args(studio: IBMiStudioTools) -> None:
    import inspect

    params = list(
        inspect.signature(studio.functions["create_agent"].entrypoint).parameters
    )
    assert "toolsets" in params
    assert "ibmi_tools_yaml" in params


def test_create_and_edit_agent_take_the_learning_knobs(studio: IBMiStudioTools) -> None:
    """The Studio learning surface (mirrors agno StudioTools) is on both overrides."""
    import inspect

    for name in ("create_agent", "edit_agent"):
        params = inspect.signature(studio.functions[name].entrypoint).parameters
        assert {"learning_name", "enable_learning"} <= set(params), name


def test_check_learning_name_resolves_against_the_registry(
    studio: IBMiStudioTools,
) -> None:
    machine = object()
    studio.registry = SimpleNamespace(
        learning=[machine],
        get_learning=lambda name: machine if name == "ixora" else None,
        learning_name_is_ambiguous=lambda name: False,
    )
    # Omitted and "" (detach) need no lookup.
    assert studio._check_learning_name(None) is None
    assert studio._check_learning_name("") is None
    assert studio._check_learning_name("ixora") is None
    err = studio._check_learning_name("shared-brain")
    assert err is not None
    assert "shared-brain" in err
    assert "list_learning" in err


@pytest.mark.parametrize(
    ("learning_name", "enable_learning", "expected"),
    [
        (None, None, "keep"),
        ("ixora", None, {"name": "ixora"}),
        ("ixora", False, {"name": "ixora"}),  # a non-empty name wins
        (None, True, {"name": "ixora"}),  # default = the shared machine
        ("", True, {"name": "ixora"}),  # detach, then the default
        ("", None, None),
        (None, False, None),
    ],
)
def test_apply_learning_authors_a_registry_reference(
    learning_name: str | None, enable_learning: bool | None, expected: Any
) -> None:
    cfg: dict[str, Any] = {"learning": {"name": "old"}, "enable_agentic_memory": True}
    _apply_learning(cfg, learning_name, enable_learning)
    if expected == "keep":
        assert cfg == {"learning": {"name": "old"}, "enable_agentic_memory": True}
    elif expected is None:
        # Detaching leaves the legacy pair alone — nothing to shadow.
        assert "learning" not in cfg
        assert cfg["enable_agentic_memory"] is True
    else:
        assert cfg["learning"] == expected
        # Wired learning drops the legacy pair (both register update_user_memory).
        assert "enable_agentic_memory" not in cfg


def test_mutating_tools_require_confirmation(studio: IBMiStudioTools) -> None:
    for name in (
        "create_agent",
        "edit_agent",
        "create_tool_yaml",
        "archive_component",
        "delete_version",
    ):
        assert studio.functions[name].requires_confirmation is True
    # Running a built agent reads through to its own HITL — not gated here.
    assert studio.functions["run_agent"].requires_confirmation is False


# --------------------------------------------------------------------------
# Canonicalization + dependency building (pure)
# --------------------------------------------------------------------------


def test_canonicalize_valid_yaml_roundtrips() -> None:
    canonical, errors = _canonicalize_tools_yaml(_VALID_TOOL_YAML)
    assert errors == []
    assert canonical is not None
    data = yaml.safe_load(canonical)
    assert "active_jobs" in data["tools"]
    # No default sources injected at storage time — placeholders stay out of DB.
    assert "sources" not in data


def test_canonicalize_invalid_yaml_returns_errors() -> None:
    canonical, errors = _canonicalize_tools_yaml("tools:\n  bad:\n    statement: x")
    assert canonical is None
    assert errors  # missing required description


def test_canonicalize_refuses_yaml_aliases() -> None:
    # yaml.dump would keep the alias, and the stored YAML would expand later.
    aliased = (
        _VALID_TOOL_YAML.rstrip("\n")
        + "\n    metadata:\n      a: &a [x, x]\n      b: [*a, *a]\n"
    )
    canonical, errors = _canonicalize_tools_yaml(aliased)
    assert canonical is None
    assert len(errors) == 1
    assert errors[0].startswith("Invalid YAML: ")
    assert "anchors and aliases (&name, *name) are not allowed" in errors[0]


def test_canonicalize_refuses_deeply_nested_yaml() -> None:
    nested = _VALID_TOOL_YAML.rstrip("\n") + (
        "\n    metadata: " + "[" * 2000 + "]" * 2000 + "\n"
    )
    canonical, errors = _canonicalize_tools_yaml(nested)
    assert canonical is None
    assert len(errors) == 1 and errors[0].startswith("Invalid YAML: ")


def test_build_dependencies_stores_yaml_string() -> None:
    canonical, _ = _canonicalize_tools_yaml(_VALID_TOOL_YAML)
    deps = _build_dependencies("jobs", ["daily_health"], ibmi_tools_yaml=canonical)
    assert deps["ibmi_toolsets"] == ["daily_health"]
    assert "active_jobs" in deps["ibmi_extra_tools"]
    assert deps["ibmi_tools"] == canonical
    assert "ibmi_tools_dir" not in deps


def test_build_dependencies_toolset_only_has_no_tools_key() -> None:
    deps = _build_dependencies("jobs", ["daily_health"])
    assert deps["ibmi_toolsets"] == ["daily_health"]
    assert deps["ibmi_extra_tools"] == []
    assert "ibmi_tools" not in deps
    assert "ibmi_tools_dir" not in deps


# --------------------------------------------------------------------------
# The platform default model (PUT /models/default) is Studio's default.
# --------------------------------------------------------------------------

_STORED = "openai:gpt-4o"


def test_create_agent_without_a_model_uses_the_platform_default(
    studio: IBMiStudioTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agents.tools.ibmi_studio as studio_mod

    resolved: list[str] = []

    def _resolve(model_id: str) -> tuple[None, str]:
        resolved.append(model_id)
        return None, "stop here"

    monkeypatch.setattr(studio_mod, "default_model_id", lambda: _STORED)
    monkeypatch.setattr(studio_mod, "_resolve_model_dict", _resolve)
    monkeypatch.setattr(studio, "_find_db", lambda db_id: SimpleNamespace(id="db"))

    studio.create_agent(name="Orders", instructions="Answer order questions.")

    assert resolved == [_STORED]


@pytest.mark.parametrize(
    ("pinned", "team_default"),
    [(None, _STORED), ("anthropic:claude-pin", "anthropic:claude-pin")],
)
def test_list_available_models_reports_the_platform_default(
    studio: IBMiStudioTools,
    monkeypatch: pytest.MonkeyPatch,
    pinned: str | None,
    team_default: str,
) -> None:
    import json

    import agents.config as agent_config
    import agents.tools.ibmi_studio as studio_mod

    monkeypatch.setattr(studio_mod, "default_model_id", lambda: _STORED)
    monkeypatch.setattr(studio_mod, "_resolve_model_dict", lambda mid: ({}, None))
    monkeypatch.setattr(agent_config, "PINNED_TEAM_MODEL_ID", pinned)

    listed = json.loads(studio.list_available_models())

    assert listed["default"] == _STORED
    assert listed["team_default"] == team_default
    assert {"id": _STORED, "available": True, "source": "default"} in listed["models"]
