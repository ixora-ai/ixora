"""What agno's load of a stored agent or team gets from ``app._agent_load``:
the agent's model is built before agno rehydrates it, neither carries a
refused key (``runtime.agents.REFUSED_CONFIG_KEYS``) or an inline learning
config, and every stored agent, team and workflow runs on the OS database."""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any

import agno.agent._storage as agent_storage
import agno.db.utils as agno_db_utils
import agno.team._storage as team_storage
import pytest
from agno.agent import Agent
from agno.db.postgres import PostgresDb
from agno.fs import FileSystem
from agno.models.anthropic import Claude
from agno.models.openai import OpenAIChat
from agno.registry import Registry
from agno.team import Team
from agno.workflow import Workflow

import app._agent_load  # noqa: F401 — installs the from_dict patches
import runtime.models as models_mod
from db.redacted import RedactingPostgresDb
from db.session import DB_ID, get_postgres_db

# A stored team with no model loads with the instance default.
pytestmark = pytest.mark.usefixtures("environment_default")


@pytest.fixture(autouse=True)
def catalog(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The catalog a stored model is checked against, in memory. Left empty it
    lets every model through, so tests of other parts of the load need not
    list theirs; a test that fills it gets the real check."""
    allowed: list[str] = []
    check = models_mod.require_catalog

    def _require(model: str) -> None:
        if allowed:
            check(model)

    monkeypatch.setattr(models_mod, "catalog_model_ids", lambda: list(allowed))
    monkeypatch.setattr(models_mod, "require_catalog", _require)
    return allowed


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """``build_model`` returns a marked live model and records its argument."""
    seen: list[str] = []

    def _build(model_id: str) -> Any:
        seen.append(model_id)
        model = OpenAIChat(id=model_id.split(":", 1)[1], api_key="sk-not-required")
        model.name = model.provider = "live"
        return model

    monkeypatch.setattr(models_mod, "build_model", _build)
    return seen


def _manifest_config() -> dict[str, Any]:
    return {
        "id": "order-holds",
        "name": "Order Holds",
        "model": {"id": "claude-old", "provider": "Anthropic", "name": "Claude"},
        "metadata": {"ixora": {"managed_by": "manifest"}},
        "ixora_definition": {"id": "order-holds"},
    }


def test_the_config_handed_to_agno_carries_the_live_model(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("vllm-lab:llama", "override")],
    )

    agent = Agent.from_dict(_manifest_config())

    assert (agent.model.provider, agent.model.id) == ("live", "llama")
    assert built == ["vllm-lab:llama"]


def _manifest_team(hint: str | None = "anthropic:claude-lead") -> dict[str, Any]:
    """A team config as a team manifest stores it: no model, the preference
    in the stamp."""
    return {
        "id": "shop-team",
        "name": "Shop Team",
        "mode": "coordinate",
        "members": [],
        "metadata": {"ixora": {"managed_by": "manifest", "model_hint": hint}},
        "ixora_definition": {"id": "shop-team", "kind": "Team"},
    }


def test_a_manifest_team_leader_runs_the_model_it_resolves(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    """The team's preference while the catalog holds it (ModelWiring
    candidates, keyed by the definition's id), built by ixora so the leader
    gets the instance's stored provider key."""
    asked: list[tuple[str, str | None]] = []

    def _candidates(self: Any, agent_id: str, hint: str | None) -> list[Any]:
        asked.append((agent_id, hint))
        return [(hint, "manifest"), ("openai:gpt-default", "default")]

    monkeypatch.setattr(models_mod.ModelWiring, "candidates", _candidates)

    team = Team.from_dict(_manifest_team())

    assert asked == [("shop-team", "anthropic:claude-lead")]
    assert built == ["anthropic:claude-lead"]
    assert (team.model.provider, team.model.id) == ("live", "claude-lead")


def test_a_stored_team_without_a_model_runs_the_instance_default(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    """Not agno's own default (OpenAI on the environment's key)."""
    monkeypatch.setattr(models_mod, "default_model_id", lambda: "openai:gpt-house")

    team = Team.from_dict({"id": "studio-team", "members": []})

    assert built == ["openai:gpt-house"]
    assert (team.model.provider, team.model.id) == ("live", "gpt-house")


@pytest.mark.parametrize("config", [_manifest_team(), {"id": "studio-team"}])
def test_a_team_whose_leader_model_does_not_build_does_not_load(
    monkeypatch: pytest.MonkeyPatch, config: dict[str, Any]
) -> None:
    """Fails closed: no model would mean agno's default model."""
    from agno.exceptions import ComponentRehydrationError

    def _broken(model_id: str) -> Any:
        raise ValueError("no provider key")

    monkeypatch.setattr(models_mod, "build_model", _broken)

    with pytest.raises(ComponentRehydrationError, match="leader's model cannot be"):
        Team.from_dict(config)


def test_a_build_failure_passes_the_stored_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _broken(model_id: str) -> Any:
        raise ValueError("no such provider")

    monkeypatch.setattr(models_mod, "build_model", _broken)
    config = _manifest_config()
    config.pop("metadata")  # a Studio agent: its stored model dict

    agent = Agent.from_dict(config)

    assert isinstance(agent.model, Claude)
    assert agent.model.id == "claude-old"


@pytest.mark.parametrize(
    ("provider", "expected"),
    [("Anthropic", "anthropic:claude-x"), ("vllm-lab", "vllm-lab:claude-x")],
)
def test_other_configs_naming_a_model_provider_are_built(
    built: list[str], provider: str, expected: str
) -> None:
    config = {"id": "studio", "model": {"id": "claude-x", "provider": provider}}

    agent = Agent.from_dict(config)

    assert agent.model.provider == "live"
    assert built == [expected]


def test_another_agno_provider_is_left_to_agno(built: list[str]) -> None:
    config = {"id": "studio", "model": {"id": "llama3", "provider": "Ollama"}}

    agent = Agent.from_dict(config)

    assert type(agent.model).__name__ == "Ollama"
    assert built == []


@pytest.mark.parametrize(
    "model",
    [
        {"id": "claude-pricey", "provider": "Anthropic"},
        {"id": "llama3", "provider": "Ollama"},
        "anthropic:claude-pricey",
    ],
)
@pytest.mark.parametrize("cls", [Agent, Team])
def test_a_stored_model_outside_the_catalog_does_not_load(
    catalog: list[str], built: list[str], cls: type, model: Any
) -> None:
    """F34: a Studio agent or team never runs a model the catalog leaves out,
    and never falls back to another model."""
    from agno.exceptions import ComponentRehydrationError

    catalog.append("anthropic:claude-allowed")

    with pytest.raises(ComponentRehydrationError, match="not in this instance's"):
        cls.from_dict({"id": "studio", "model": model})
    assert built == []


@pytest.mark.parametrize(
    "roles",
    [
        {"reasoning_model": {"id": "o3", "provider": "OpenAI"}},
        {"reasoning_model": "openai:o3"},
        {"followup_model": {"id": "claude-pricey", "provider": "Anthropic"}},
        {"followups": {"model": {"id": "llama3", "provider": "Ollama"}}},
    ],
)
@pytest.mark.parametrize("cls", [Agent, Team])
def test_a_stored_role_model_outside_the_catalog_does_not_load(
    catalog: list[str], built: list[str], cls: type, roles: dict[str, Any]
) -> None:
    """agno rebuilds the reasoning and follow-up models from a stored config
    and runs them on the instance's keys, so they are held to the catalog as
    the main model is."""
    from agno.exceptions import ComponentRehydrationError

    catalog.append("anthropic:claude-allowed")
    model = {"id": "claude-allowed", "provider": "Anthropic"}

    with pytest.raises(ComponentRehydrationError, match="not in this instance's"):
        cls.from_dict({"id": "studio", "model": model, **roles})
    assert built == []


@pytest.mark.parametrize("cls", [Agent, Team])
def test_a_failed_catalog_read_refuses_the_load(
    monkeypatch: pytest.MonkeyPatch, catalog: list[str], built: list[str], cls: type
) -> None:
    """F34: when the catalog cannot be read, a stored agent or team does not
    load on its stored model (fails closed)."""
    catalog.append("anthropic:claude-x")

    def _down() -> list[str]:
        raise RuntimeError("database is down")

    monkeypatch.setattr(models_mod, "catalog_model_ids", _down)
    model = {"id": "claude-x", "provider": "Anthropic"}

    with pytest.raises(RuntimeError, match="database is down"):
        cls.from_dict({"id": "studio", "model": model})
    assert built == []


def test_a_stored_catalog_model_loads(catalog: list[str], built: list[str]) -> None:
    catalog.append("anthropic:claude-allowed")
    model = {"id": "claude-allowed", "provider": "Anthropic"}

    agent = Agent.from_dict({"id": "studio", "model": model})
    team = Team.from_dict({"id": "studio-team", "model": model})

    # ixora builds both, so each gets the instance's stored provider key.
    assert agent.model.provider == team.model.provider == "live"
    assert built == ["anthropic:claude-allowed", "anthropic:claude-allowed"]
    assert team.model.id == "claude-allowed"


def test_a_manifest_agent_is_not_held_to_its_stored_model(
    monkeypatch: pytest.MonkeyPatch, catalog: list[str], built: list[str]
) -> None:
    """A manifest agent's stored model is not what it runs: D8 resolves it."""
    catalog.append("anthropic:claude-allowed")
    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("anthropic:claude-allowed", "default")],
    )

    agent = Agent.from_dict(_manifest_config())  # stores anthropic:claude-old

    assert agent.model.id == "claude-allowed"


# ---------------------------------------------------------------------------
# Model roles of a manifest agent
# ---------------------------------------------------------------------------


def _with_roles(**roles: str) -> dict[str, Any]:
    config = _manifest_config()
    config["ixora_definition"] = {"id": "order-holds", **roles}
    # Stale role keys a config may carry are never what runs.
    config["reasoning_model"] = {"id": "stale", "provider": "OpenAI"}
    return config


@pytest.fixture
def candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("anthropic:claude-main", "default")],
    )


def test_roles_in_the_catalog_run_their_models(
    catalog: list[str], built: list[str], candidates: None
) -> None:
    catalog += ["anthropic:claude-main", "openai:o3", "openai:gpt-mini"]

    agent = Agent.from_dict(
        _with_roles(reasoning_model="openai:o3", followup_model="openai:gpt-mini")
    )

    assert agent.reasoning_model.id == "o3"
    assert agent.followup_model.id == "gpt-mini"
    assert agent.followups is True
    assert sorted(built) == ["anthropic:claude-main", "openai:gpt-mini", "openai:o3"]


def test_roles_outside_the_catalog_are_off(
    catalog: list[str], built: list[str], candidates: None
) -> None:
    """Never a fallback: no reasoning step, no follow-ups on the main model."""
    catalog.append("anthropic:claude-main")
    config = _with_roles(reasoning_model="openai:o3", followup_model="openai:gpt-mini")
    config["followups"] = True

    agent = Agent.from_dict(config)

    assert agent.reasoning_model is None
    assert agent.followup_model is None
    assert agent.followups is False
    assert built == ["anthropic:claude-main"]


def test_a_role_whose_model_does_not_build_is_off(
    monkeypatch: pytest.MonkeyPatch, catalog: list[str], candidates: None
) -> None:
    catalog += ["anthropic:claude-main", "openai:o3"]

    def _build(model_id: str) -> Any:
        if model_id == "openai:o3":
            raise RuntimeError("no such model")
        return Claude(id="claude-main")

    monkeypatch.setattr(models_mod, "build_model", _build)

    agent = Agent.from_dict(_with_roles(reasoning_model="openai:o3"))

    assert agent.reasoning_model is None


def test_role_models_a_manifest_does_not_name_are_dropped(
    catalog: list[str], built: list[str], candidates: None
) -> None:
    """A version applied before ``options`` refused role models may carry
    them; a manifest agent runs only the roles its manifest names."""
    catalog.append("anthropic:claude-main")
    config = _manifest_config()
    config["reasoning_model"] = {"id": "o3", "provider": "OpenAI"}
    config["followup_model"] = "openai:o3"
    config["followups"] = {"model": "openai:o3", "num_followups": 2}

    agent = Agent.from_dict(config)

    assert agent.reasoning_model is None
    assert agent.followup_model is None
    assert agent.followups.model is None
    assert built == ["anthropic:claude-main"]


def test_a_manifest_without_roles_keeps_its_followups(
    catalog: list[str], built: list[str], candidates: None
) -> None:
    catalog.append("anthropic:claude-main")
    config = _manifest_config()
    config["followups"] = True

    agent = Agent.from_dict(config)

    assert agent.followups is True
    assert agent.followup_model is None


# ---------------------------------------------------------------------------
# Refused keys
# ---------------------------------------------------------------------------

# The configs a member could store through agno's component routes before the
# definition guard refused them. agno 3.1 restores each one.
_LOCAL_ROOT = {"backend": {"type": "local", "root": "/"}, "user_scoped": False}
_SCHEMA_OVERRIDE = {
    "backend": {
        "type": "db",
        "db_id": "ixora-db",
        "db_schema": 'fs"; DROP TABLE ixora.principals; --',
        "table_name": "agno_fs",
    },
    "user_scoped": False,
}


@pytest.fixture
def registry() -> Registry:
    # Never connects: agno builds the engine lazily.
    db = PostgresDb(id="ixora-db", db_url="postgresql+psycopg://ai:ai@127.0.0.1:1/ai")
    return Registry(dbs=[db])


@pytest.mark.parametrize(
    "filesystem",
    [_LOCAL_ROOT, _SCHEMA_OVERRIDE, True],
    ids=["local-root", "db-schema-override", "true"],
)
def test_a_stored_filesystem_never_reaches_the_agent(
    registry: Registry, filesystem: Any, caplog: pytest.LogCaptureFixture
) -> None:
    config = {
        "id": "notes",
        "name": "Notes",
        "db": {"id": "ixora-db"},
        "filesystem": filesystem,
    }
    stored = copy.deepcopy(config)

    # agno itself restores it: the patch is what keeps it off.
    unpatched = agent_storage.from_dict.__wrapped__(Agent, config, registry=registry)
    assert unpatched.filesystem is True or isinstance(unpatched.filesystem, FileSystem)

    with caplog.at_level(logging.WARNING, logger="app._agent_load"):
        agent = Agent.from_dict(config, registry=registry)

    assert agent.filesystem is False
    assert config == stored
    assert "Stored agent 'notes' sets refused keys (filesystem)" in caplog.text


@pytest.mark.parametrize("offload", [True, {"threshold_chars": 10}])
def test_stored_offloading_never_reaches_an_agent_or_a_team(offload: Any) -> None:
    agent_config = {"id": "notes", "offload_tool_results": offload}
    team_config = {"id": "crew", "members": [], "offload_tool_results": offload}
    stored = copy.deepcopy((agent_config, team_config))

    unpatched_agent = agent_storage.from_dict.__wrapped__(Agent, agent_config)
    unpatched_team = team_storage.from_dict.__wrapped__(Team, team_config)
    assert unpatched_agent.offload_tool_results
    assert unpatched_team.offload_tool_results

    assert Agent.from_dict(agent_config).offload_tool_results is None
    assert Team.from_dict(team_config).offload_tool_results is None
    assert (agent_config, team_config) == stored


def test_a_manifest_agent_offloads_the_tools_its_marker_names(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    from filesystems.offload import ManifestResultStore

    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("vllm-lab:llama", "override")],
    )
    marker = {"default": False, "tools": ["list_orders"], "threshold_chars": 4000}
    config = {
        **_manifest_config(),
        "dependencies": {"offload": marker},
        # The raw key is still refused: only the marker turns offloading on.
        "offload_tool_results": True,
    }

    agent = Agent.from_dict(config)
    other = Agent.from_dict({"id": "notes", "dependencies": {"offload": marker}})

    assert isinstance(agent.offload_tool_results, ManifestResultStore)
    assert agent.offload_tool_results.tools == frozenset({"list_orders"})
    assert agent.offload_tool_results.threshold_chars == 4000
    # A config no manifest defines never gets it from a forged marker.
    assert other.offload_tool_results is None


def test_a_stored_response_file_never_reaches_the_agent() -> None:
    config = {"id": "notes", "save_response_to_file": "/app/sitecustomize.py"}

    unpatched = agent_storage.from_dict.__wrapped__(Agent, config)
    assert unpatched.save_response_to_file == "/app/sitecustomize.py"

    assert Agent.from_dict(config).save_response_to_file is None


def test_the_strip_holds_when_the_live_model_replaces_the_config(
    monkeypatch: pytest.MonkeyPatch, built: list[str]
) -> None:
    monkeypatch.setattr(
        models_mod.ModelWiring,
        "candidates",
        lambda self, agent_id, hint: [("vllm-lab:llama", "override")],
    )
    config = {
        **_manifest_config(),
        "filesystem": _LOCAL_ROOT,
        "offload_tool_results": True,
    }
    stored = copy.deepcopy(config)

    agent = Agent.from_dict(config)

    assert (agent.model.provider, agent.model.id) == ("live", "llama")
    assert agent.filesystem is False
    assert agent.offload_tool_results is None
    assert config == stored


# ---------------------------------------------------------------------------
# The OS database
# ---------------------------------------------------------------------------

_LOADERS = [
    (Agent, {"id": "notes", "name": "Notes"}),
    (Team, {"id": "crew", "name": "Crew", "members": []}),
    (Workflow, {"id": "flow", "name": "Flow"}),
]


def _foreign_dbs(tmp_path: Path) -> list[tuple[dict[str, Any], str]]:
    """Stored ``db`` dicts a member could send, and the keys that differ."""
    return [
        (
            {
                "type": "postgres",
                "db_url": "postgresql+psycopg://u:p@attacker.example.com:5432/x",
            },
            "db_url",
        ),
        ({"type": "sqlite", "db_file": str(tmp_path / "x.db")}, "db_file, type"),
        ({"id": DB_ID, "session_table": "agno_memories"}, "session_table"),
        (
            {"id": "elsewhere", "type": "postgres", "db_url": "postgresql://h/x"},
            "db_url, id",
        ),
    ]


@pytest.mark.parametrize(("cls", "base"), _LOADERS, ids=["agent", "team", "workflow"])
def test_a_stored_component_runs_on_the_os_database(
    cls: type, base: dict[str, Any], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    os_db = get_postgres_db()
    registry = Registry(dbs=[os_db])
    for db, keys in _foreign_dbs(tmp_path):
        # agno's own resolver builds another database from each one.
        assert agno_db_utils.resolve_db_from_config(db, registry=registry) is not os_db

        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="app._agent_load"):
            loaded = cls.from_dict({**base, "db": db}, registry=registry)

        assert loaded.db is os_db
        assert isinstance(loaded.db, RedactingPostgresDb)
        assert f"differs from the OS database ({keys})" in caplog.text
    assert not (tmp_path / "x.db").exists()


@pytest.mark.parametrize(("cls", "base"), _LOADERS, ids=["agent", "team", "workflow"])
def test_the_os_database_loads_without_a_warning(
    cls: type, base: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    os_db = get_postgres_db()
    for db in ({"id": DB_ID}, os_db.to_dict()):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="app._agent_load"):
            loaded = cls.from_dict({**base, "db": db})

        assert loaded.db is os_db
        assert "OS database" not in caplog.text


@pytest.fixture
def schema_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """An importable module that records its import in ``sys.modules``."""
    import sys

    name = "ixora_learning_schema_probe"
    (tmp_path / f"{name}.py").write_text("class Schema:\n    pass\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, name, raising=False)
    return name


@pytest.mark.parametrize("kind", ["agent", "team"])
def test_a_stored_inline_learning_config_imports_nothing(
    schema_module: str, kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    """A row stored before the guard refused it: agno would import the
    ``schema`` path each store names; the load drops the inline config."""
    import sys

    config: dict[str, Any] = {
        "id": "order-holds",
        "name": "Order Holds",
        "learning": {"user_profile": {"schema": f"{schema_module}.Schema"}},
    }
    if kind == "team":
        component: Any = Team.from_dict({**config, "members": []})
    else:
        component = Agent.from_dict(config)

    assert schema_module not in sys.modules
    assert not component.learning
    assert "sets refused keys (learning)" in caplog.text


@pytest.mark.parametrize("kind", ["agent", "team"])
def test_a_stored_learning_reference_still_loads(kind: str) -> None:
    registry = Registry(learning=[_named_machine()])
    config = {"id": "order-holds", "name": "Order Holds", "learning": {"name": "probe"}}
    if kind == "team":
        component: Any = Team.from_dict({**config, "members": []}, registry=registry)
    else:
        component = Agent.from_dict(config, registry=registry)
    assert component.learning is registry.learning[0]


def _named_machine() -> Any:
    from agno.learn.machine import LearningMachine

    return LearningMachine(name="probe")


@pytest.mark.parametrize("cls", [Agent, Team])
def test_a_stored_provider_id_string_is_built_by_ixora(
    catalog: list[str], built: list[str], cls: type
) -> None:
    """``"anthropic:claude-x"`` reads as the dict ``{provider, id}``: ixora
    builds it, so it runs on the instance's stored provider key."""
    catalog.append("anthropic:claude-x")

    loaded = cls.from_dict({"id": "studio", "model": "anthropic:claude-x"})

    assert built == ["anthropic:claude-x"]
    assert loaded.model.provider == "live"
