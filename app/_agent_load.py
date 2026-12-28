"""Finish DB-backed agents when agno loads them: refused keys, skills, model,
file systems, toolkits, Company tools, surface, author; drop refused keys from DB-backed teams and mark them stored; run every stored
component on the OS database; and give one agent run the model it picked.

This patch wraps ``agno.agent._storage.from_dict``: ``Agent.from_dict`` calls
it through a late module-attribute lookup, so one rebinding covers every load
path (the agents router, team member rehydration, Studio, listings). A second
wraps ``agno.team._storage.from_dict`` the same way for ``Team.from_dict``
(the teams router, nested teams, workflow steps).

Before the original runs:

- **Refused keys.** A copy of the config without the keys of
  :data:`runtime.agents.REFUSED_CONFIG_KEYS` (``filesystem`` among them), and
  without an inline ``learning`` config, whose stores agno would import by the
  ``schema`` path they name (:func:`runtime.agents.learning_refused`), goes
  to agno, with a warning naming the component, for agents and teams alike.
  The write routes refuse those keys (``app.manifest.guard``,
  ``app.manifest.compile``); this covers a row stored before the refusal, or
  by any other path. The caller's dict is never changed.
- **Model.** The config's model is replaced by the live model it runs with
  (:func:`runtime.models.stored_model`), and agno keeps a model instance as
  it is. A manifest agent runs the model D8 resolves — override, else its
  manifest's preference when the catalog holds it, else the instance
  default — not the one frozen into its config at apply time; the first of
  those that builds wins. Another stored config's models (``model``,
  ``reasoning_model``, ``followup_model``, ``followups.model``) must be in the
  catalog: one outside it raises agno's ``ComponentRehydrationError`` (422
  with the catalog message), for agents and teams alike, and the component
  drops out of listings. One that names a model provider, an
  ``IXORA_ENDPOINTS`` name, or a name agno does not know is built through
  ixora's resolver, so it gets its URL and key without agno's registry; other
  agno providers stay with agno.
- **Model roles.** A manifest agent's ``reasoning_model`` and
  ``followup_model`` run the manifest's preference, built through ixora's
  resolver, only while the catalog holds it; otherwise the role is off (no
  reasoning step, no follow-ups), never filled by another model. Stored role
  keys are dropped first, so the catalog of the moment decides, not the one
  at apply time (:func:`runtime.models.role_model`).

After the original builds the agent:

- **Skills.** agno 3.0's ``Agent.from_dict`` never restores ``skills`` (the
  constructor call in ``agno/agent/_storage.py`` has no ``skills=``), so every
  DB-backed agent rehydrates with ``skills=None``. The ``dependencies`` dict
  does round-trip, and the manifest compiler stores the skills an agent
  references there as ``dependencies.skills: [{id, name, version}]``; the
  patch sets ``agent.skills`` to the cached ``PlatformSkills`` from
  ``skills.loader``. agno reads ``agent.skills`` lazily on every run
  (system-prompt snippet and the ``get_skill_*`` tools). Remove once agno
  resolves ``skills`` in ``from_dict`` through the registry the way it
  resolves ``learning`` (upstream follow-up in ixora#275).
- **Toolkits.** A manifest agent's ``dependencies.toolkits`` marker names the
  stored toolkits (external MCP servers) it uses; each instance toolkit, and
  each personal one of the version's applier while they are enabled, is
  appended to ``agent.tools`` as a fresh ``IxoraMCPTools``
  (``builtin:web``: the web provider's tools; ``builtin:slack``: agno's
  ``SlackTools``, while ``SLACK_TOKEN`` is set). agno connects them when a run
  starts and closes them when it ends (:mod:`toolkits.runtime`). Only
  manifest-managed configs are read: apply alone writes the marker, and the
  definition guard refuses a forged ``metadata.ixora``. The agent id comes
  from the config (the compiler writes it), because agno sets ``agent.id``
  only after ``from_dict`` returns.
- **File systems.** A manifest agent's ``dependencies.filesystem`` (the
  manifest's ``filesystem``) gives it agno's Company file tools and an agno
  ``FileSystem`` store's tools (:mod:`filesystems.attach`), before its
  toolkits, so the store keeps its tool names. A shared store private to
  another owner is left off. With Company file tools it also gets agno's
  Routine result guardrail, as agno's AgentOS gives the agents it serves.
- **Toolbox.** A manifest agent whose ``dependencies.toolbox`` names a
  non-ibmi source gets one :class:`toolbox.runtime.ToolboxMCPTools`, served
  by the agent's own Toolbox child process (:mod:`toolbox.supervisor`).
- **Company.** While ``IXORA_COMPANY`` is on, a manifest agent gets a fresh
  :class:`app.company_tools.IxoraCompanyTools` appended to ``agent.tools``
  (read Goals, Projects and Tasks; propose a Project or Task), unless its
  ``dependencies.company`` is ``false`` (the manifest's ``company: false``).
  Only manifest-managed configs get it here; pack agents get theirs at boot
  (``app.factory``), and Ixora Assistant and Mini Agent never load through
  here. It makes no IBM i call, so it is
  not part of the surface: the surface is taken from the stored config before
  anything is attached.
- **Surface.** ``dependencies[runtime.agents.SURFACE_KEY]`` is set to the
  surface of the config the agent was built from, replacing any value the
  config carries; its presence marks an agent agno loaded from the store
  (:mod:`app._approval_mode`). ``dependencies`` survives agno's
  ``deep_copy``; the caller's run ``dependencies`` never reach the agent
  object.
- **Manifest.** ``dependencies[runtime.agents.MANIFEST_KEY]`` is set to
  ``True`` when a manifest defines the config (``metadata.ixora``, which the
  definition guard refuses to forge), and removed otherwise. A tool call
  refuses a stored agent with IBM i tools that no manifest defines
  (:mod:`runtime.resolve`).
- **Learning.** A manifest agent whose ``dependencies.learning`` is ``own``
  (the manifest's ``learning: true``, its default) or ``isolated`` runs the learning
  machine of its own namespace (:func:`learning.factory.learning_for`) in place
  of the shared one agno resolved from ``{"name": "ixora"}``; ``shared``, or no
  marker, keeps the shared one. An unknown marker turns learning off, and a
  machine that cannot be built breaks the load: such an agent never reads or
  writes the instance base by mistake.
- **Offloading.** A manifest agent whose ``dependencies.offload`` names the
  tools it offloads (the manifest's ``offload`` keys) runs with
  ``offload_tool_results`` set to a fresh
  :class:`filesystems.offload.ManifestResultStore` built from it. The stored
  config's own ``offload_tool_results`` is refused and dropped (above).
- **Run check.** A manifest agent gets one ``pre_hooks`` entry
  (:func:`runtime.override.pre_hook`): at the start of every new run, on
  every surface, it refuses a run whose sources cannot run and records the
  connections a person named for the run. It is not optional: a failure to
  attach it breaks the load. An agent with Toolbox tools also gets
  :func:`toolbox.runtime.start_hook` after it, which starts the run's Toolbox
  process off the event loop and refuses the run when it cannot.
- **Stored team.** A team gets ``dependencies[runtime.agents.STORED_TEAM_KEY]``
  set to ``True``, replacing any value the config carries: its leader's tools
  follow the instance default approval mode (``app._approval_mode``).
- **Team model.** A team's leader model is built before agno rehydrates the
  team (:func:`runtime.models.stored_team_model`): a team a manifest defines
  runs its preference while the catalog holds it, else the instance default;
  another team with no model runs the instance default; another team's model
  is built as a stored agent's. Unlike an agent's, a model that cannot be
  built refuses the load: agno would fill the gap with its own default
  model on the environment's key.

A failure in the skills, file systems, toolkits, Company, or model step is logged and never
breaks the load.

**The OS database.** ``agno.agent._storage``, ``agno.team._storage`` and
``agno.workflow.workflow`` each look up ``resolve_db_from_config`` by name at
call time; it is rebound in all three to :func:`_os_db`, so every stored agent,
team and workflow (and every member or step loaded through them) runs on the OS
database. agno's own resolver would build a ``db`` the config names with its
own ``db_url``, ``db_file`` or table names as a fresh engine, unmasked by
``db.redacted``. A ``db`` that differs from the OS database logs a warning; the
definition guard refuses one on write.

**Tool gating.** agno's ``Function.to_dict`` stores ``requires_confirmation``,
``external_execution`` and ``approval_type``, and registry rehydration keeps
the stored values over the live registry ``Function``: only its
``RUNTIME_ONLY_FIELDS`` come from the live one. A stored config could then
turn off the confirmation an IBM i write tool asks for, in every user's runs
of that agent. :data:`GATING_FIELDS` are added to the ``RUNTIME_ONLY_FIELDS``
that ``agno.registry.registry`` reads at call time, so every stored tool, an
agent's or a team leader's, gates its calls as the live tool does. Only the
approval mode (``app._approval_mode``) clears a confirmation, on one run's
copies of the tools. :func:`_check_gating` stops the boot when a stored
toolkit tool, bound as a component load binds it, no longer takes the live
tool's gating, when agno stores a field with each tool that is neither in
:data:`GATING_FIELDS` nor in :data:`DESCRIBING_FIELDS`, or when an agno symbol
the patch reads is gone. Remove once agno restores gating from the live
``Function`` itself.

**Per-run model.** A third patch wraps the ``resolve_agent`` the agents
router calls. It returns a copy of the agent built for the request (a
``deep_copy`` of a code-defined agent, or a fresh load of a stored one). When
the run guard set :data:`runtime.models.run_model` for this agent, the copy
runs that model. The shared and stored agents keep theirs; so does the copy's
memory manager, which ``deep_copy`` shares with the shared agent.

**Listings.** :mod:`runtime.listing` wraps agno's two list builders, so a page
of agents or teams is read in a fixed number of queries. A toolkit that holds
nothing of one agent or run (the Company tools, the file tools of one store)
is built once and shared by the agents that attach it: agno keeps what it
derives from a tool on the toolkit, so a new one for each load would derive
every schema again, and write locks are held per toolkit's store.
"""

from __future__ import annotations

import functools
import inspect
import logging
from typing import Any

logger = logging.getLogger(__name__)

# The ``Function`` fields that decide whether a tool call pauses for a person
# or runs outside the agent. A stored tool always takes them from the live
# registry ``Function`` (:func:`_install_gating`).
GATING_FIELDS = ("requires_confirmation", "external_execution", "approval_type")
# The other fields agno's ``Function.to_dict`` stores (``SERIALIZED_FIELDS`` in
# ``agno/tools/function.py``): they describe the tool to the model and gate
# nothing, so a stored config keeps them.
DESCRIBING_FIELDS = ("name", "description", "parameters", "strict")


def _attach_skills(agent: Any, data: dict[str, Any]) -> None:
    refs = ((data or {}).get("dependencies") or {}).get("skills")
    if not refs or getattr(agent, "skills", None) is not None:
        return
    from skills.loader import skills_for_refs

    try:
        agent.skills = skills_for_refs(refs)
    except Exception:  # noqa: BLE001 — a bad skill must not break the load
        logger.exception(
            "Could not attach platform skills to agent %r", data.get("name")
        )


def _attach_toolkits(agent: Any, data: dict[str, Any]) -> None:
    from runtime.agents import is_manifest_managed, ixora_metadata

    refs = ((data or {}).get("dependencies") or {}).get("toolkits")
    if not refs or not is_manifest_managed((data or {}).get("metadata")):
        return
    try:
        if agent.tools is not None and not isinstance(agent.tools, list):
            raise TypeError("the agent's tools are not a list")
        from toolkits.runtime import toolkits_for_refs

        applied_by = ixora_metadata(data).get("applied_by")
        agent.tools = [
            *(agent.tools or []),
            *toolkits_for_refs(
                refs,
                applied_by=applied_by if isinstance(applied_by, str) else None,
                agent_id=data.get("id") or getattr(agent, "id", None),
            ),
        ]
    except Exception:  # noqa: BLE001 — a bad toolkit must not break the load
        logger.exception("Could not attach toolkits to agent %r", data.get("name"))


def _attach_toolbox(agent: Any, data: dict[str, Any]) -> None:
    try:
        from toolbox.runtime import attach

        attach(agent, data)
    except Exception:  # noqa: BLE001 — a bad source must not break the load
        logger.exception(
            "Could not attach Toolbox tools to agent %r", (data or {}).get("name")
        )


def _attach_company(agent: Any, data: dict[str, Any]) -> None:
    from config import settings
    from runtime.agents import is_manifest_managed

    dependencies = (data or {}).get("dependencies") or {}
    if (
        not settings.features.company
        or dependencies.get("company") is False
        or not is_manifest_managed((data or {}).get("metadata"))
    ):
        return
    try:
        if agent.tools is not None and not isinstance(agent.tools, list):
            raise TypeError("the agent's tools are not a list")
        from app.company_tools import shared_company_tools

        agent.tools = [*(agent.tools or []), shared_company_tools()]
    except Exception:  # noqa: BLE001 — a bad toolkit must not break the load
        logger.exception("Could not attach Company tools to agent %r", data.get("name"))


def _attach_learning(agent: Any, data: dict[str, Any]) -> None:
    from learning.factory import LEARNING_MODES, learning_for

    mode = ((data or {}).get("dependencies") or {}).get("learning")
    if agent.learning is None or agent.learning is False or mode in (None, "shared"):
        return
    agent_id = str(data.get("id") or getattr(agent, "id", None))
    if mode not in LEARNING_MODES:
        logger.warning(
            "Agent %r has the unknown learning mode %r; it runs without learning.",
            agent_id,
            mode,
        )
        agent.learning = None
        return
    agent.learning = learning_for(mode, agent_id)


def _attach_offload(agent: Any, data: dict[str, Any]) -> None:
    from filesystems.offload import store_for

    store = store_for(((data or {}).get("dependencies") or {}).get("offload"))
    if store is not None:
        agent.offload_tool_results = store


def _attach_run_check(agent: Any, data: dict[str, Any]) -> None:
    from runtime.override import pre_hook
    from toolbox.runtime import start_hook, toolbox_tools

    agent_id = data.get("id") or getattr(agent, "id", None)
    hooks = agent.pre_hooks if isinstance(agent.pre_hooks, list) else []
    agent.pre_hooks = [*hooks, pre_hook(str(agent_id), data)]
    if toolbox_tools(agent) is not None:
        agent.pre_hooks.append(start_hook)


def _agent_owner(agent_id: str | None) -> str | None:
    """agno's ``components.user_id`` of the stored agent ``agent_id``."""
    from db.session import get_postgres_db

    if not agent_id:
        return None
    component = get_postgres_db().get_component(agent_id)
    return None if component is None else component.get("user_id")


def _attach_filesystems(agent: Any, data: dict[str, Any]) -> None:
    from runtime.agents import is_manifest_managed

    marker = ((data or {}).get("dependencies") or {}).get("filesystem")
    if not isinstance(marker, dict) or not is_manifest_managed(
        (data or {}).get("metadata")
    ):
        return
    try:
        if agent.tools is not None and not isinstance(agent.tools, list):
            raise TypeError("the agent's tools are not a list")
        from agno.company.routines import _RoutineResultGuardrail

        from filesystems.attach import file_tools

        agent_id = data.get("id") or getattr(agent, "id", None)
        tools = file_tools(marker, str(agent_id), lambda: _agent_owner(agent_id))
        agent.tools = [*(agent.tools or []), *tools]
        if marker.get("company") and tools:
            # As agno's AgentOS binder does for an agent it serves: a Company
            # write a Routine run is refused fails the run, not just the call.
            hooks = list(agent.post_hooks or [])
            if not any(isinstance(h, _RoutineResultGuardrail) for h in hooks):
                agent.post_hooks = [*hooks, _RoutineResultGuardrail()]
    except Exception:  # noqa: BLE001 — a bad store must not break the load
        logger.exception(
            "Could not attach file systems to agent %r", (data or {}).get("name")
        )


def _without_refused(kind: str, data: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``data`` without the keys no stored component carries, and
    without an inline ``learning`` config."""
    from runtime.agents import REFUSED_CONFIG_KEYS, learning_refused

    refused = [key for key in REFUSED_CONFIG_KEYS if key in data]
    if learning_refused(data):
        refused.append("learning")
    if refused:
        logger.warning(
            "Stored %s %r sets refused keys (%s); it loads without them.",
            kind,
            data.get("id") or data.get("name"),
            ", ".join(refused),
        )
    return {key: value for key, value in data.items() if key not in refused}


def _os_db(db_data: dict[str, Any], **_catalog: Any) -> Any:
    """agno's ``resolve_db_from_config`` for ixora: the OS database, whatever
    the stored ``db`` names, so agno's registry and catalog are not asked."""
    from db.session import get_postgres_db
    from runtime.agents import db_divergence

    if differing := db_divergence(db_data):
        logger.warning(
            "A stored component's db differs from the OS database (%s); "
            "it runs on the OS database.",
            ", ".join(differing),
        )
    return get_postgres_db()


def _not_in_catalog(exc: Exception) -> Exception:
    """A :class:`runtime.models.ModelNotInCatalog` as the error agno lets
    through to the caller (422 with the message), not "not found"."""
    from agno.exceptions import ComponentRehydrationError

    return ComponentRehydrationError(str(exc))


def _with_live_model(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` with its model replaced by the live model it runs with, or
    ``data`` itself when agno keeps the stored model or the build fails. A
    model outside the catalog is refused, never kept or replaced; the catalog
    is checked outside the fallback, so a failed catalog read (a database
    error) refuses the load too, as for a stored team."""
    from runtime.models import (
        ModelNotInCatalog,
        require_stored_catalog_model,
        stored_model,
    )

    try:
        require_stored_catalog_model(data or {})
    except ModelNotInCatalog as exc:
        raise _not_in_catalog(exc) from exc
    try:
        model = stored_model(data or {})
    except Exception:  # noqa: BLE001 — keep the stored model rather than fail
        logger.exception("Could not resolve the model of agent %r", data.get("name"))
        return data
    return data if model is None else {**data, "model": model}


def _with_team_model(data: dict[str, Any]) -> dict[str, Any]:
    """A stored team's ``data`` with the live model its leader runs with
    (:func:`runtime.models.stored_team_model`), or ``data`` itself when agno
    keeps the stored model. Fails closed: a model outside the catalog, or
    one that cannot be built, refuses the load (agno's
    ``ComponentRehydrationError``), because a team that reaches agno with no
    model runs agno's default OpenAI model on the environment's key."""
    from agno.exceptions import ComponentRehydrationError

    from runtime.models import (
        ModelNotInCatalog,
        require_stored_catalog_model,
        stored_team_model,
    )

    try:
        require_stored_catalog_model(data or {})
    except ModelNotInCatalog as exc:
        raise _not_in_catalog(exc) from exc
    try:
        model = stored_team_model(data or {})
    except ModelNotInCatalog as exc:
        raise _not_in_catalog(exc) from exc
    except Exception as exc:
        raise ComponentRehydrationError(
            f"Team {(data or {}).get('id') or (data or {}).get('name')!r} does "
            f"not load: its leader's model cannot be built ({exc})."
        ) from exc
    return data if model is None else {**data, "model": model}


def _with_live_roles(data: dict[str, Any]) -> dict[str, Any]:
    """A manifest agent's ``data`` with its model roles as they run now: the
    stored role keys, and a model inside a ``followups`` mapping, are dropped
    (a version applied before ``options`` refused them may carry them), and
    each role the manifest names gets its live model while the catalog holds
    it (:func:`runtime.models.role_model`). A follow-up model turns follow-ups
    on; one that is off turns them off. Any other config is returned as it
    is."""
    from runtime.agents import is_manifest_managed
    from runtime.models import MODEL_ROLES, manifest_role_hints, role_model

    if not is_manifest_managed((data or {}).get("metadata")):
        return data
    config = {k: v for k, v in data.items() if k not in MODEL_ROLES}
    followups = config.get("followups")
    if isinstance(followups, dict) and "model" in followups:
        config["followups"] = {k: v for k, v in followups.items() if k != "model"}
    hints = manifest_role_hints(data)
    agent_id = data.get("id")
    for role, hint in hints.items():
        model = role_model(role, hint, agent_id)
        if model is not None:
            config[role] = model
        if role == "followup_model":
            config["followups"] = model is not None
    return config


def _install() -> None:
    import agno.agent._storage as storage

    sentinel = "_ixora_load_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    @functools.wraps(original)
    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from runtime.agents import (
            MANIFEST_KEY,
            SURFACE_KEY,
            definition_surface,
            is_manifest_managed,
        )

        surface = definition_surface(data or {})
        config = _with_live_roles(_with_live_model(_without_refused("agent", data)))
        agent = original(cls, config, *args, **kwargs)
        _attach_skills(agent, data)
        _attach_filesystems(agent, data)
        _attach_toolkits(agent, data)
        _attach_toolbox(agent, data)
        _attach_company(agent, data)
        dependencies = {
            key: value
            for key, value in (
                agent.dependencies if isinstance(agent.dependencies, dict) else {}
            ).items()
            if key != MANIFEST_KEY
        }
        dependencies[SURFACE_KEY] = surface
        if is_manifest_managed((data or {}).get("metadata")):
            dependencies[MANIFEST_KEY] = True
            _attach_learning(agent, data)
            _attach_offload(agent, data)
            _attach_run_check(agent, data)
        agent.dependencies = dependencies
        return agent

    storage.from_dict = _patched  # type: ignore[assignment]
    setattr(storage, sentinel, True)


def _install_team() -> None:
    import agno.team._storage as storage

    sentinel = "_ixora_team_load_patched"
    if getattr(storage, sentinel, False):
        return

    original = storage.from_dict

    @functools.wraps(original)
    def _patched(cls: Any, data: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        from runtime.agents import STORED_TEAM_KEY

        team = original(
            cls, _with_team_model(_without_refused("team", data)), *args, **kwargs
        )
        dependencies = team.dependencies if isinstance(team.dependencies, dict) else {}
        team.dependencies = {**dependencies, STORED_TEAM_KEY: True}
        return team

    storage.from_dict = _patched  # type: ignore[assignment]
    setattr(storage, sentinel, True)


def _install_db() -> None:
    import agno.agent._storage as agent_storage
    import agno.team._storage as team_storage
    import agno.workflow.workflow as workflow_module

    for module in (agent_storage, team_storage, workflow_module):
        module.resolve_db_from_config = _os_db  # type: ignore[attr-defined]


def _gating_moved(what: str) -> RuntimeError:
    return RuntimeError(
        "Stored tools could not be held to the live tool's confirmation and "
        f"approval settings ({what}; app._agent_load), so a stored agent could "
        "turn off its tools' confirmation."
    )


def _agno_attr(owner: Any, name: str) -> Any:
    """``owner.name``, read now; stops the boot when agno no longer has it."""
    value = getattr(owner, name, None)
    if value is None:
        raise _gating_moved(
            f"agno no longer has {getattr(owner, '__name__', owner)}.{name}"
        )
    return value


def _check_gating() -> None:
    """Stop the boot unless every field agno stores with a tool is either
    :data:`GATING_FIELDS` or :data:`DESCRIBING_FIELDS`, and a stored toolkit
    tool, bound as a component load binds it (a toolkit-qualified dict through
    ``rehydrate_functions(strict=True)``), takes the live tool's gating,
    whatever the stored dict says."""
    import agno.tools.function as function_module
    from agno.registry import Registry
    from agno.tools.function import Function
    from agno.tools.toolkit import Toolkit

    serialized = _agno_attr(function_module, "SERIALIZED_FIELDS")
    unknown = set(serialized) - set(GATING_FIELDS) - set(DESCRIBING_FIELDS)
    if unknown:
        raise _gating_moved(
            f"agno now stores {', '.join(sorted(unknown))} with each tool: add "
            "it to GATING_FIELDS if it decides whether a call pauses or runs "
            "outside the agent, else to DESCRIBING_FIELDS"
        )
    rehydrate = _agno_attr(Registry, "rehydrate_functions")
    if "strict" not in inspect.signature(rehydrate).parameters:
        raise _gating_moved("Registry.rehydrate_functions no longer takes strict")

    def probe() -> None:
        """A tool that pauses."""

    toolkit = Toolkit(
        name="probe",
        tools=[
            Function(
                name="probe",
                entrypoint=probe,
                requires_confirmation=True,
                external_execution=True,
                approval_type="required",
            )
        ],
    )
    live = toolkit.get_functions()["probe"]
    stored = {
        **{k: v for k, v in live.to_dict().items() if k not in GATING_FIELDS},
        "requires_confirmation": False,
        "toolkit": toolkit.name,
    }
    loaded = Registry(tools=[toolkit]).rehydrate_functions([stored], strict=True)
    if not (
        len(loaded) == 1
        and isinstance(loaded[0], Function)
        and loaded[0].entrypoint is live.entrypoint
    ):
        raise _gating_moved("a stored toolkit tool no longer binds to the live tool")
    if any(getattr(loaded[0], name) != getattr(live, name) for name in GATING_FIELDS):
        raise _gating_moved(
            "agno's registry no longer rehydrates a stored tool with the live "
            "tool's gating"
        )


def _install_gating() -> None:
    import agno.registry.registry as registry_module

    fields = _agno_attr(registry_module, "RUNTIME_ONLY_FIELDS")
    registry_module.RUNTIME_ONLY_FIELDS = (  # type: ignore[assignment]
        *fields,
        *(name for name in GATING_FIELDS if name not in fields),
    )
    _check_gating()


def _install_run_model() -> None:
    import agno.os.routers.agents.router as agents_router
    from agno.agent import Agent

    sentinel = "_ixora_run_model_patched"
    if getattr(agents_router, sentinel, False):
        return

    original = agents_router.resolve_agent

    async def _patched(agent_id: str, *args: Any, **kwargs: Any) -> Any:
        from runtime.models import run_model

        agent = await original(agent_id, *args, **kwargs)
        chosen = run_model.get()
        if chosen is not None and chosen[0] == agent_id and isinstance(agent, Agent):
            agent.model = chosen[1]
        return agent

    agents_router.resolve_agent = _patched  # type: ignore[assignment]
    setattr(agents_router, sentinel, True)


def _install_read_ahead() -> None:
    from runtime.listing import install

    install()


_install()
_install_team()
_install_db()
_install_gating()
_install_run_model()
_install_read_ahead()
