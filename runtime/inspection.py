"""``GET /agents/{id}/inspect``: every agno setting of an agent as this
instance builds it, with agno's default and where the value comes from.

The agent is built the way a run builds it. A code-defined agent is the live
object AgentOS serves, a model override already on it. A stored agent goes
through ``Agent.from_dict`` and so through ``app._agent_load``: refused keys
dropped, the model D8 resolves, skills and toolkits attached.

The settings are the parameters of the installed agno's ``Agent.__init__``, so
a setting a new agno adds appears with no change here. Each is compared with
agno's default: a bare ``Agent()`` for a code-defined agent, an empty config
through ``Agent.from_dict`` for a stored one (agno's loader has defaults of its
own, ``filesystem`` False among them). Both hold the defaults agno's
constructor computes (``num_history_runs`` is 3 when neither history count is
set).

A value is shown as JSON: a model as agno stores it (``Model.to_dict``: id,
provider and settings, never a key or a URL), a class by its name, any other
object (toolkit, knowledge, database, manager) by its ``name`` or ``id``, else
by its class name. A manifest agent's ``offload_tool_results`` is shown as the
tools it offloads (``default``, and the agent functions ``tools`` and IBM i
YAML tools ``yaml_tools`` that differ from it) and the store's settings; its source is ``manifest``. ``id`` and ``name`` head the view; ``dependencies`` is left
out, as it holds ixora's wiring (the IBM i tool bundle, the surface and
author stamps), not settings.

``source``:

- ``manifest`` / ``stored``: the key is in the stored config (a manifest
  agent's compiled manifest, a Studio agent's config), or is a model role
  (``reasoning_model``, ``followup_model``) the manifest names and the
  catalog holds;
- ``code``: a code-defined agent's value that is not agno's default;
- ``override``: the model set with ``ixora agents set-model``;
- ``ixora``: not in the stored config and not agno's default, so added when
  the agent loads (skills, toolkits, the platform default model);
- ``default``: agno's default.

``section`` groups the settings most agents tune; every other one is
``other``. The settings come in section order, then in agno's parameter order.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from enum import Enum
from functools import cache
from importlib.metadata import version
from typing import Any, Literal

from agno.agent import Agent
from agno.models.base import Model
from pydantic import BaseModel

from filesystems.offload import ManifestResultStore
from runtime.agents import CodeComponent, StoredAgent
from runtime.models import ModelRule, manifest_role_hints

SettingSource = Literal["manifest", "stored", "code", "override", "ixora", "default"]

SECTIONS: dict[str, tuple[str, ...]] = {
    "model": (
        "model",
        "fallback_models",
        "reasoning_model",
        "followup_model",
        "parser_model",
        "output_model",
    ),
    "history": (
        "add_history_to_context",
        "num_history_runs",
        "num_history_messages",
        "max_tool_calls_from_history",
        "read_chat_history",
        "search_chat_history",
        "read_tool_call_history",
        "search_past_sessions",
        "enable_session_summaries",
        "add_session_summary_to_context",
        "session_state",
    ),
    "memory": (
        "learning",
        "add_learnings_to_context",
        "enable_agentic_memory",
        "update_memory_on_run",
        "add_memories_to_context",
    ),
    "knowledge": (
        "knowledge",
        "search_knowledge",
        "add_knowledge_to_context",
        "knowledge_filters",
        "update_knowledge",
        "skills",
    ),
    "tools": (
        "tools",
        "tool_call_limit",
        "tool_choice",
        "compress_tool_results",
        "offload_tool_results",
    ),
    "context": (
        "description",
        "instructions",
        "expected_output",
        "additional_context",
        "markdown",
        "add_name_to_context",
        "add_datetime_to_context",
        "add_location_to_context",
        "timezone_identifier",
    ),
    "response": (
        "retries",
        "delay_between_retries",
        "exponential_backoff",
        "output_schema",
        "followups",
        "num_followups",
    ),
    "streaming": ("stream", "stream_events", "store_events"),
}
_SECTION_OF = {key: section for section, keys in SECTIONS.items() for key in keys}
_ORDER = {key: i for i, key in enumerate(_SECTION_OF)}
_LEFT_OUT = frozenset({"id", "name", "dependencies"})


class Setting(BaseModel):
    name: str
    section: str
    value: Any
    default: Any
    source: SettingSource


class InspectView(BaseModel):
    id: str
    name: str | None
    source: Literal["manifest", "code", "stored"]
    version: int | None
    agno_version: str
    settings: list[Setting]


@cache
def _baseline(stored: bool) -> Agent:
    return Agent.from_dict({}) if stored else Agent()


def _shown(value: Any) -> Any:
    """``value`` as JSON (see the module docstring)."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Enum):
        return _shown(value.value)
    if isinstance(value, Model):
        return value.to_dict()
    if isinstance(value, ManifestResultStore):
        return value.view()
    if isinstance(value, Mapping):
        return {str(k): _shown(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_shown(v) for v in value]
    if isinstance(value, type):
        return value.__name__
    for attr in ("name", "id", "__name__"):
        named = getattr(value, attr, None)
        if isinstance(named, str):
            return named
    return type(value).__name__


def _model_source(kind: str, rule: ModelRule) -> SettingSource:
    if rule == "override":
        return "override"
    if kind == "manifest":
        return "manifest" if rule == "manifest" else "ixora"
    return "code" if kind == "code" else "stored"


def build_agent(
    agent_id: str, definition: list[CodeComponent] | StoredAgent, registry: Any
) -> Agent | None:
    """The agent as a run gets it, or ``None`` when ``agent_id`` names only a
    code-defined team. A stored agent that cannot be rebuilt in full raises
    agno's ``ComponentRehydrationError``, as agno's ``GET /agents/{id}`` does."""
    if isinstance(definition, StoredAgent):
        agent = Agent.from_dict(definition.config, registry=registry, strict=True)
        agent.id = agent_id
        return agent
    return next((c.obj for c in definition if isinstance(c.obj, Agent)), None)


def inspect_view(
    agent_id: str,
    agent: Agent,
    definition: list[CodeComponent] | StoredAgent,
    model_rule: ModelRule,
) -> InspectView:
    if isinstance(definition, StoredAgent):
        kind: Literal["manifest", "code", "stored"] = (
            "manifest" if definition.from_manifest else "stored"
        )
        stored: Mapping[str, Any] = definition.config
        version_ = definition.version
    else:
        kind, stored, version_ = "code", {}, None
    baseline = _baseline(kind != "code")
    roles = manifest_role_hints(stored)
    settings: list[Setting] = []
    for key in inspect.signature(Agent.__init__).parameters:
        if key == "self" or key in _LEFT_OUT:
            continue
        value = _shown(getattr(agent, key, None))
        default = _shown(getattr(baseline, key, None))
        source: SettingSource
        if key == "model":
            source = _model_source(kind, model_rule)
        elif key == "offload_tool_results" and isinstance(
            getattr(agent, key, None), ManifestResultStore
        ):
            source = "manifest"
        elif key in stored or (key in roles and value is not None):
            source = "manifest" if kind == "manifest" else "stored"
        elif value == default:
            source = "default"
        else:
            source = "code" if kind == "code" else "ixora"
        settings.append(
            Setting(
                name=key,
                section=_SECTION_OF.get(key, "other"),
                value=value,
                default=default,
                source=source,
            )
        )
    settings.sort(key=lambda setting: _ORDER.get(setting.name, len(_ORDER)))
    return InspectView(
        id=agent_id,
        name=agent.name,
        source=kind,
        version=version_,
        agno_version=version("agno"),
        settings=settings,
    )
