"""The model catalog, and per-agent model overrides (wiring) resolved
override → manifest → default (D8).

The catalog is what agents may run: the environment's entries (the instance
defaults, then ``IXORA_MODELS``; ``source: "environment"``, which the API
cannot change) followed by the models admins add through ``POST /models``
(rows of ``ixora.model_catalog``; ``source: "api"``). It is read on every
check, with no cache, so an add or remove applies on the next request in every
process on the database (:func:`catalog_entries`, :class:`ModelCatalog`).

A manifest agent's model resolves in this order:

1. An override set with ``ixora agents set-model``, persisted in
   ``ixora.agent_wiring``; it survives applies and restarts.
2. A manifest agent's ``model`` preference (``metadata.ixora.model_hint``),
   only when the instance catalog holds it.
3. The platform default model.

The platform default (:func:`default_model_id`) is the model an admin stored
with ``PUT /models/default`` (``ixora.runtime_settings``), else the environment
default (``IXORA_AGENT_MODEL``, then ``agent_models.yaml``, then the built-in
fallback). A process reads the stored value through a snapshot at most
:data:`DEFAULT_MODEL_TTL` seconds old. A change applies without a restart
(:func:`sync_default_model`): the writing process at once, every other one
from its lifespan poller (:func:`poll_default_model`). Every holder built from
the default follows it: code-defined agents, team members and leaders with no
override, the shared learning machine, the web-context sub-agent, and agno's
built-in OS Manager (Ixora Assistant), Platform Builder and Mini Agent
(:func:`follow_default`).
Pinned
models (a per-agent YAML model, ``IXORA_TEAM_MODEL``, ``IXORA_LEADER_MODEL``,
``IXORA_LEARNING_MODEL``, ``IXORA_CONTEXT_PROVIDER_MODEL``) and overrides do
not. A run in flight finishes on the model it started with.

A manifest agent is resolved each time agno loads it (``app._agent_load``), so
a new catalog or default applies without re-applying. Its model roles
(``reasoning_model``, ``followup_model``) run only the manifest's preference,
and only while the catalog holds it; otherwise the role is off
(:func:`role_model`). An override or the default never fills a role. A code-defined agent's
default is the model its code built, or the current platform default when its
code built it from the default (:func:`code_model`); an override is applied to
the live object at startup (:meth:`ModelWiring.apply_overrides`) and on every
set or clear. Other stored agents and teams run the models stored in their
definition (``model``, ``reasoning_model``, ``followup_model``), which must be
in the catalog: a write naming another is refused
(``app.manifest.guard``), and a row stored before that refusal does not load
(:func:`stored_model`, :func:`require_stored_catalog_model`).

One run may pick another catalog model: ``POST /agents/{id}/runs`` with the
form field ``model``. The run guard checks it and sets :data:`run_model` for
the request; ``app._agent_load`` puts it on the copy of the agent agno builds
for that request only, never on the shared or stored agent.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Iterable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Literal, NamedTuple

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from auth.principals import Principal
from db.engine import get_engine
from db.tables import (
    agent_wiring,
    model_catalog,
    model_providers,
    principals,
    runtime_settings,
)
from providers import kinds
from runtime.agents import (
    CodeComponent,
    all_code_components,
    code_components,
    is_manifest_managed,
    ixora_metadata,
    stored_component_exists,
)

logger = logging.getLogger(__name__)

ModelRule = Literal["override", "manifest", "default"]
CatalogSource = Literal["environment", "api"]
DefaultSource = Literal["api", "environment"]
ProviderSource = Literal["api", "environment", "agno"]
AddAction = Literal["created", "unchanged"]

# The model one agent run picked: (agent id, live model), for the request only.
run_model: ContextVar[tuple[str, Any] | None] = ContextVar("run_model", default=None)

# The ``ixora.runtime_settings`` key of the stored default model.
DEFAULT_MODEL_KEY = "default_model"
# The oldest a process's snapshot of the stored default may be, in seconds, and
# how often the lifespan poller applies a change another process stored.
DEFAULT_MODEL_TTL = 5.0


class ModelUnavailable(ValueError):
    """The model cannot be built, e.g. its provider is unknown or its package is
    missing (HTTP 400)."""


class ModelNotInCatalog(ModelUnavailable):
    """The model is not in this instance's catalog (HTTP 400)."""


class ModelNotFound(LookupError):
    """No catalog row holds the model (HTTP 404)."""


class ModelFromEnvironment(ValueError):
    """The model is an environment entry, which the API cannot change (HTTP 409)."""


class ModelInUse(ValueError):
    """Agents override their model with it, or it is the stored default model
    (HTTP 409 ``{"agents": [...]}``)."""

    def __init__(
        self, model: str, agent_ids: Sequence[str], *, default: bool = False
    ) -> None:
        self.agent_ids = list(agent_ids)
        if default:
            super().__init__(
                f"Model '{model}' is this instance's default model. Change the "
                "default (ixora models default <model>) or clear it "
                "(ixora models default --clear) first."
            )
            return
        super().__init__(
            f"Model '{model}' is set on agents {', '.join(self.agent_ids)} with "
            "'ixora agents set-model'. Change or clear those first (--clear)."
        )


@dataclass(frozen=True)
class CatalogEntry:
    """One catalog model and where it comes from."""

    model: str  # "provider:model-id"
    source: CatalogSource
    added_by: str | None = None
    added_at: datetime | None = None

    @property
    def provider(self) -> str:
        return self.model.split(":", 1)[0]

    @property
    def id(self) -> str:
        return self.model.split(":", 1)[1]


def _default_model_ids() -> list[str]:
    from agents.config import (
        DEFAULT_LEADER_MODEL_ID,
        DEFAULT_MODEL_ID,
        DEFAULT_TEAM_MODEL_ID,
    )

    return [DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID, DEFAULT_LEADER_MODEL_ID]


def _environment_source(model: str) -> str | None:
    """Where the environment sets ``model``, or ``None`` when it does not."""
    from registry.models import configured_model_ids

    if model in _default_model_ids():
        return (
            "an instance default (IXORA_AGENT_MODEL, IXORA_TEAM_MODEL, "
            "IXORA_LEADER_MODEL or agent_models.yaml)"
        )
    if model in configured_model_ids():
        return "IXORA_MODELS"
    return None


def catalog_entries(engine: Engine | None = None) -> list[CatalogEntry]:
    """The catalog: the environment entries (the defaults, then
    ``IXORA_MODELS``), then the rows by ``added_at``; the first of a model wins."""
    from registry.models import configured_model_ids

    entries = [
        CatalogEntry(model, "environment")
        for model in [*_default_model_ids(), *configured_model_ids()]
    ]
    with (engine or get_engine()).connect() as db:
        rows = db.execute(
            select(
                model_catalog.c.model,
                principals.c.name,
                model_catalog.c.added_at,
            )
            .outerjoin(principals, model_catalog.c.added_by == principals.c.id)
            .order_by(model_catalog.c.added_at, model_catalog.c.model)
        ).all()
    entries += [CatalogEntry(model, "api", name, at) for model, name, at in rows]
    first: dict[str, CatalogEntry] = {}
    for entry in entries:
        first.setdefault(entry.model, entry)
    return list(first.values())


def catalog_model_ids() -> list[str]:
    """The model IDs of :func:`catalog_entries`, in order."""
    return [e.model for e in catalog_entries()]


def provider_source(prefix: str) -> ProviderSource | None:
    """What serves models named ``<prefix>:…``: an environment provider, a
    stored provider (``api``), agno's own class, or nothing yet (``None``: a
    built-in or custom provider no admin added yet, or an unknown name)."""
    from providers.service import get_providers_service

    if kinds.is_environment_provider(prefix):
        return "environment"
    if prefix in get_providers_service().snapshot():
        return "api"
    if kinds.is_agno_provider(prefix):
        return "agno"
    return None


class DefaultModel(NamedTuple):
    """The platform default model and where it comes from."""

    model: str
    source: DefaultSource


@dataclass(frozen=True)
class _Snapshot:
    stored: str | None  # the stored default when it can run, else None
    at: float  # time.monotonic() of the read


_snapshot: _Snapshot | None = None
# Bumped by every write in this process; a read that started before a write
# does not publish its snapshot.
_generation = 0
# The stored default last logged as unable to run (one warning per value).
_warned: str | None = None
# The stored default applied to this process's holders; None = environment.
_applied: str | None = None
_apply_lock = threading.Lock()
# Live objects outside the code registry that hold a model built from the
# default (:func:`follow_default`): agno's built-in OS Manager (Ixora
# Assistant), Platform Builder and Mini Agent, and the Company config.
_followers: list[Any] = []


def follow_default(*holders: Any) -> None:
    """Have each holder's model follow the platform default, as code-defined
    agents do (:func:`_apply_default`): each that holds a model built from
    the default gets a new one when the default changes."""
    _followers.extend(holders)


def environment_default_model_id() -> str:
    """The environment default: ``IXORA_AGENT_MODEL``, then
    ``agent_models.yaml``, then the built-in fallback."""
    from agents.config import DEFAULT_MODEL_ID

    return DEFAULT_MODEL_ID


def _read_stored_default(db: Connection) -> str | None:
    value = db.execute(
        select(runtime_settings.c.value).where(
            runtime_settings.c.key == DEFAULT_MODEL_KEY
        )
    ).scalar_one_or_none()
    model = value.get("model") if isinstance(value, Mapping) else None
    return model if isinstance(model, str) else None


def _cannot_run(model: str) -> str | None:
    """Why a stored default cannot run, or ``None`` when it can."""
    if model not in catalog_model_ids():
        return "is no longer in the catalog"
    try:
        build_model(model)
    except Exception as exc:
        return f"no longer builds ({exc})"
    return None


def _stored_default(*, fresh: bool = False) -> str | None:
    """The stored default when it can run, else ``None``.

    Read from the process snapshot while it is younger than
    :data:`DEFAULT_MODEL_TTL` (``fresh`` reads the database anyway). A stored
    model that left the catalog or no longer builds is logged once and treated
    as unset, so the environment default applies.
    """
    global _snapshot, _warned
    snapshot, now, generation = _snapshot, time.monotonic(), _generation
    if fresh or snapshot is None or now - snapshot.at >= DEFAULT_MODEL_TTL:
        with get_engine().connect() as db:
            stored = _read_stored_default(db)
        reason = _cannot_run(stored) if stored else None
        if reason is None:
            _warned = None
        elif _warned != stored:
            _warned = stored
            logger.warning(
                "The default model %r %s; using the environment default %r",
                stored,
                reason,
                environment_default_model_id(),
            )
        snapshot = _Snapshot(None if reason else stored, now)
        if generation == _generation:
            _snapshot = snapshot
    return snapshot.stored


def _invalidate_default() -> None:
    global _snapshot, _generation
    _generation += 1
    _snapshot = None


def default_model(*, fresh: bool = False) -> DefaultModel:
    """The platform default: the stored one (``api``) when it can run, else
    the environment default."""
    stored = _stored_default(fresh=fresh)
    if stored is not None:
        return DefaultModel(stored, "api")
    return DefaultModel(environment_default_model_id(), "environment")


def default_model_id() -> str:
    """The platform default model (:func:`default_model`)."""
    return default_model().model


def sync_default_model(*, fresh: bool = False) -> None:
    """Apply the platform default to this process's holders when it changed
    since the last apply (:func:`_apply_default`).

    The read runs under the apply lock, so a read that a newer one overtook
    is never applied after it.
    """
    global _applied
    with _apply_lock:
        stored = _stored_default(fresh=fresh)
        if stored == _applied:
            return
        _apply_default(stored)
        _applied = stored


def _apply_default(stored: str | None) -> None:
    """Build later default models from ``stored`` (``None``: the environment
    default) and give every holder on the default a new one.

    Each live object gets its own model; a run in flight keeps the copy agno
    made of its agent at run start. Overridden and pinned holders are not on
    the default and keep their model.
    """
    from agents.base import get_model, on_default, use_stored_default
    from agents.utils.web_context import follow_default_model as web_follow
    from learning.factory import follow_default_model as learning_follow

    use_stored_default(stored)
    for component in all_code_components():
        if on_default(component.obj.model):
            swap_model(component.obj, get_model())
    for holder in _followers:
        if on_default(holder.model):
            swap_model(holder, get_model())
    learning_follow(get_model)
    web_follow(get_model)
    logger.info(
        "Default model is now %s",
        stored or f"{environment_default_model_id()} (environment)",
    )


async def poll_default_model() -> None:
    """Apply a default another process stored, every :data:`DEFAULT_MODEL_TTL`
    seconds (a lifespan task)."""
    while True:
        await asyncio.sleep(DEFAULT_MODEL_TTL)
        try:
            await asyncio.to_thread(sync_default_model, fresh=True)
        except Exception as exc:
            logger.warning("Could not read the default model: %s", exc)


def code_model(component: CodeComponent) -> Any:
    """The model a code-defined component runs without an override: the
    current platform default when its code built it from the default, else the
    model its code built."""
    from agents.base import get_model, on_default

    if on_default(component.default_model):
        return get_model()
    return component.default_model


def build_model(model_id: str) -> Any:
    """A live model for ``provider:model-id`` through ixora's resolver (which
    knows the named endpoints); raises when it cannot be built."""
    from agents.base import get_model

    return get_model(model_id)


def require_catalog(model: str) -> None:
    """Raise :class:`ModelNotInCatalog` unless ``model`` is in the catalog."""
    catalog = catalog_model_ids()
    if model not in catalog:
        raise ModelNotInCatalog(
            f"Model '{model}' is not in this instance's catalog. An admin can add "
            f"it with 'ixora models add {model}', or choose one of: "
            f"{', '.join(catalog)}"
        )


def catalog_model(model: str) -> Any:
    """A live model for ``model``, which must be in the catalog and build."""
    require_catalog(model)
    try:
        return build_model(model)
    except Exception as exc:
        raise ModelUnavailable(f"Model '{model}' cannot be built: {exc}") from exc


def model_ref(model: Any) -> str | None:
    """``provider:model-id`` of a live model or a stored model dict, for display."""
    if isinstance(model, str):
        return model
    if isinstance(model, Mapping):
        provider, model_id = model.get("provider"), model.get("id")
    else:
        provider, model_id = (
            getattr(model, "provider", None),
            getattr(model, "id", None),
        )
    return f"{str(provider).lower()}:{model_id}" if provider and model_id else None


def swap_model(component: Any, model: Any) -> None:
    """Swap a live agent's or team's model, re-syncing its memory manager.

    Agno pins each manager's model at startup (``set_memory_manager`` only
    assigns when ``manager.model is None``), so without the re-sync
    agentic-memory LLM calls would keep using the previous model.
    """
    component.model = model
    manager = getattr(component, "memory_manager", None)
    if manager is not None and getattr(manager, "model", None) is not None:
        manager.model = model


class ModelWiring:
    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def override(self, agent_id: str) -> str | None:
        """The model override set for the agent, if any."""
        return self.overrides_of([agent_id]).get(agent_id)

    def overrides_of(self, agent_ids: Iterable[str]) -> dict[str, str]:
        """The model overrides set for these agents, by agent id, in one query."""
        wanted = list(agent_ids)
        if not wanted:
            return {}
        with self._db().connect() as db:
            rows = db.execute(
                select(agent_wiring.c.agent_id, agent_wiring.c.model).where(
                    agent_wiring.c.agent_id.in_(wanted),
                    agent_wiring.c.model.is_not(None),
                )
            ).all()
        return {agent_id: model for agent_id, model in rows}

    def set(self, principal: Principal, agent_id: str, model: str) -> None:
        """Override the agent's model; the model must be in the catalog.

        A catalog row is checked again under a share lock in the write's own
        transaction, so a concurrent ``DELETE /models`` either sees this
        override or removes the row first.
        """
        catalog_model(model)
        upsert = insert(agent_wiring).values(
            agent_id=agent_id,
            model=model,
            model_set_by=principal.id,
            model_set_at=func.now(),
        )
        with self._db().begin() as db:
            if _environment_source(model) is None:
                held = db.execute(
                    select(model_catalog.c.model)
                    .where(model_catalog.c.model == model)
                    .with_for_update(read=True)
                ).first()
                if held is None:
                    raise ModelNotInCatalog(
                        f"Model '{model}' is not in this instance's catalog"
                    )
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=[agent_wiring.c.agent_id],
                    set_={
                        "model": upsert.excluded.model,
                        "model_set_by": upsert.excluded.model_set_by,
                        "model_set_at": upsert.excluded.model_set_at,
                    },
                )
            )
        for component in code_components(agent_id):
            swap_model(component.obj, build_model(model))

    def clear(self, agent_id: str) -> None:
        """Drop the override; a code-defined agent gets its code's model back.

        The agent's approval mode (``runtime.approvals``) stays: the row goes
        only when it holds nothing else."""
        with self._db().begin() as db:
            db.execute(
                update(agent_wiring)
                .where(agent_wiring.c.agent_id == agent_id)
                .values(model=None, model_set_by=None, model_set_at=None)
            )
            db.execute(
                delete(agent_wiring).where(
                    agent_wiring.c.agent_id == agent_id,
                    agent_wiring.c.approval_mode.is_(None),
                )
            )
        for component in code_components(agent_id):
            swap_model(component.obj, code_model(component))

    def candidates(
        self, agent_id: str, hint: str | None
    ) -> list[tuple[str, ModelRule]]:
        """The models a manifest agent may run with, most preferred first: its
        override, its manifest's preference while the catalog holds it, and
        the instance default."""
        return model_candidates(
            self.override(agent_id), hint, catalog_model_ids() if hint else []
        )

    def resolve(self, agent_id: str, hint: str | None) -> tuple[str, ModelRule]:
        """The model a manifest agent runs with, and the rule that chose it."""
        return self.candidates(agent_id, hint)[0]

    def apply_overrides(self) -> None:
        """Apply every stored override to the registered code-defined agents.

        Runs at startup. An override whose model no longer builds (catalog or
        provider changed) is logged and skipped: the agent keeps its code's
        model.
        """
        with self._db().connect() as db:
            rows = db.execute(
                select(agent_wiring.c.agent_id, agent_wiring.c.model).where(
                    agent_wiring.c.model.is_not(None)
                )
            ).all()
        for agent_id, model in rows:
            for component in code_components(agent_id):
                try:
                    swap_model(component.obj, build_model(model))
                except Exception:
                    logger.exception(
                        "Could not apply model override %r to agent %r", model, agent_id
                    )


def model_candidates(
    override: str | None, hint: str | None, catalog: Sequence[str]
) -> list[tuple[str, ModelRule]]:
    """:meth:`ModelWiring.candidates` from the agent's override, its manifest's
    preference, and the catalog, read by the caller (once for many agents)."""
    found: list[tuple[str, ModelRule]] = []
    if override:
        found.append((override, "override"))
    if hint and hint in catalog:
        found.append((hint, "manifest"))
    found.append((default_model_id(), "default"))
    return found


def stored_model_ref(model: Any) -> tuple[str, bool] | None:
    """The catalog ID (``provider:id``) a stored config's ``model`` names, and
    whether ixora builds it (``False``: agno does); ``None`` when it names no
    model.

    A model naming ``anthropic``, ``openai`` or ``google`` (in any case), an
    ``IXORA_ENDPOINTS`` name, a custom provider (by agno's provider and
    name), or a name agno does not resolve is built by ixora, so it gets
    ixora's endpoint URL or stored provider. A model of another agno provider
    and a dict with no provider (agno resolves it by name) stay with agno. A
    ``provider:id`` string is read as the dict ``{provider, id}``; one
    without both parts stays with agno, after the catalog check refuses it.
    """
    if isinstance(model, str):
        provider, _, model_id = model.partition(":")
        provider, model_id = provider.strip().lower(), model_id.strip()
        if provider and model_id:
            return stored_model_ref({"provider": provider, "id": model_id})
        return f"{provider}:{model_id}", False
    if not isinstance(model, Mapping) or not model.get("id"):
        return None
    from agno.models.utils import _resolve_provider_key

    provider = str(model.get("provider") or "").lower()
    key = _resolve_provider_key(provider, model.get("name"))
    if not provider:
        return f"{key}:{model['id']}", False
    if kinds.is_custom(key):
        return f"{key}:{model['id']}", True
    if (
        provider in kinds.BUILTIN
        or provider in kinds.endpoints()
        or not kinds.is_agno_provider(provider)
    ):
        return f"{provider}:{model['id']}", True
    return f"{key}:{model['id']}", False


# The keys of a stored agent or team config that name a model agno builds and
# runs: the main model and the two role models. A ``followups`` dict (agno's
# ``FollowupConfig``) carries the follow-up model under its own ``model``.
STORED_MODEL_KEYS = ("model", "reasoning_model", "followup_model")


def stored_model_refs(config: Mapping[str, Any]) -> list[Any]:
    """Every model a stored config names, as stored: ``model``,
    ``reasoning_model``, ``followup_model`` and ``followups.model``."""
    found = [config.get(key) for key in STORED_MODEL_KEYS]
    followups = config.get("followups")
    if isinstance(followups, Mapping):
        found.append(followups.get("model"))
    return [model for model in found if model is not None]


def require_stored_catalog_model(config: Mapping[str, Any]) -> None:
    """Raise :class:`ModelNotInCatalog` when a stored agent's or team's config
    that is not manifest-managed names a model outside the catalog, as its
    ``model``, ``reasoning_model``, ``followup_model`` or ``followups.model``
    (agno builds and runs each). A manifest agent's models are resolved when
    it loads (:func:`stored_model`) instead."""
    if is_manifest_managed(config.get("metadata")):
        return
    for model in stored_model_refs(config):
        ref = stored_model_ref(model)
        if ref is not None:
            require_catalog(ref[0])


# The model roles a manifest may name beside ``model``, by agno's field names.
MODEL_ROLES = ("reasoning_model", "followup_model")


def manifest_role_hints(config: Mapping[str, Any]) -> dict[str, str]:
    """The model each role of a manifest agent's config prefers, from the
    definition stored beside it; ``{}`` for any other config."""
    from app.manifest.compile import DEFINITION_KEY

    if not is_manifest_managed(config.get("metadata")):
        return {}
    definition = config.get(DEFINITION_KEY)
    if not isinstance(definition, Mapping):
        return {}
    return {
        role: hint
        for role in MODEL_ROLES
        if isinstance(hint := definition.get(role), str)
    }


def role_model(role: str, hint: str, agent_id: Any = None) -> Any | None:
    """The live model a manifest role runs, or ``None``: the role is off.

    A role runs only its manifest's preference, and only while the catalog
    holds it; it never falls back to another model. A catalog that cannot be
    read, or a model that does not build, leaves the role off too, with a
    warning in the log."""
    try:
        if hint not in catalog_model_ids():
            return None
        return build_model(hint)
    except Exception:
        logger.warning(
            "The %s %r of agent %r is off: it could not be resolved",
            role,
            hint,
            agent_id,
            exc_info=True,
        )
        return None


def stored_model(config: Mapping[str, Any]) -> Any | None:
    """The live model a stored agent's config runs with, built before agno
    rehydrates it; ``None`` leaves the stored model to agno.

    - A manifest agent: the first of its candidates (D8) that builds; when
      none does, building the default raises.
    - Another config: its model must be in the catalog, else
      :class:`ModelNotInCatalog` is raised. ixora builds it when
      :func:`stored_model_ref` says so; otherwise agno does.

    The agent id comes from the manifest definition stored beside the config:
    agno sets ``agent.id`` only after ``from_dict`` returns.
    """
    from app.manifest.compile import DEFINITION_KEY

    definition = config.get(DEFINITION_KEY)
    agent_id = definition.get("id") if isinstance(definition, dict) else None
    if is_manifest_managed(config.get("metadata")) and agent_id:
        hint = ixora_metadata(config).get("model_hint")
        candidates = get_model_wiring().candidates(
            str(agent_id), hint if isinstance(hint, str) else None
        )
        for model_id, _ in candidates[:-1]:
            try:
                return build_model(model_id)
            except Exception:
                logger.warning(
                    "Model %r of agent %r does not build; trying the next",
                    model_id,
                    agent_id,
                    exc_info=True,
                )
        return build_model(candidates[-1][0])
    ref = stored_model_ref(config.get("model"))
    if ref is None:
        return None
    model_id, ixora_builds = ref
    require_catalog(model_id)
    return build_model(model_id) if ixora_builds else None


def stored_team_model(config: Mapping[str, Any]) -> Any | None:
    """The live model a stored team's leader runs with, built before agno
    rehydrates the team; ``None`` leaves the stored model to agno.

    - A team a manifest defines stores no model: its preference while the
      catalog holds it, else the instance default, as a manifest agent's
      (:func:`stored_model`, keyed by the definition's ``id``).
    - Another team with no model: the instance default. agno would otherwise
      give the leader its own default, an OpenAI model on the environment's
      key, outside the catalog.
    - Another team with a model: as a stored agent's (:func:`stored_model`).

    Raises when the model cannot be built; the caller refuses the load.
    """
    if not is_manifest_managed(config.get("metadata")) and config.get("model") is None:
        return build_model(default_model_id())
    return stored_model(config)


class ModelCatalog:
    """Add and remove the catalog's rows (``POST /models``, ``DELETE /models``)."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def add(self, principal: Principal, model: str) -> tuple[CatalogEntry, AddAction]:
        """Add ``model``; ``unchanged`` when the catalog already holds it.

        It must build, and a prefix that is not a built-in, a custom, an
        environment or an agno provider must name a stored provider. A built-in
        or custom prefix with no provider yet is accepted: its runs fail with
        the missing-provider error until an admin adds it. That check runs under a
        share lock on the provider row, in the INSERT's transaction, so a
        concurrent provider remove sees the new row or refuses.
        """
        existing = next(
            (e for e in catalog_entries(self._db()) if e.model == model), None
        )
        if existing is not None:
            return existing, "unchanged"
        try:
            build_model(model)
        except Exception as exc:
            raise ModelUnavailable(f"Model '{model}' cannot be built: {exc}") from exc
        prefix = model.split(":", 1)[0]
        needs_provider = not (
            prefix in kinds.BUILTIN
            or kinds.is_custom(prefix)
            or kinds.is_environment_provider(prefix)
            or kinds.is_agno_provider(prefix)
        )
        with self._db().begin() as tx:
            if needs_provider:
                provider = tx.execute(
                    select(model_providers.c.id)
                    .where(model_providers.c.name == prefix)
                    .with_for_update(read=True)
                ).first()
                if provider is None:
                    raise ModelUnavailable(
                        f"No model provider '{prefix}' on this instance. An admin "
                        f"adds one: ixora models providers add {prefix} "
                        "--base-url <url>"
                    )
            added_at = tx.execute(
                insert(model_catalog)
                .values(model=model, added_by=principal.id)
                .on_conflict_do_nothing(index_elements=[model_catalog.c.model])
                .returning(model_catalog.c.added_at)
            ).scalar_one_or_none()
        if added_at is None:  # another request added it first
            entry = next(e for e in catalog_entries(self._db()) if e.model == model)
            return entry, "unchanged"
        logger.info("Model %s added to the catalog by %s", model, principal.name)
        return CatalogEntry(model, "api", principal.name, added_at), "created"

    def remove(self, principal: Principal, model: str) -> None:
        """Remove ``model``'s row; refused for an environment entry, while it
        is the stored default model, and while an existing agent overrides its
        model with it."""
        source = _environment_source(model)
        if source is not None:
            raise ModelFromEnvironment(
                f"Model '{model}' comes from {source}; change it there and "
                "restart the instance."
            )
        with self._db().begin() as tx:
            row = tx.execute(
                select(model_catalog.c.model)
                .where(model_catalog.c.model == model)
                .with_for_update()
            ).first()
            if row is None:
                raise ModelNotFound(f"Model '{model}' is not in the catalog")
            if _read_stored_default(tx) == model:
                raise ModelInUse(model, [], default=True)
            agents = [
                agent_id
                for agent_id in tx.execute(
                    select(agent_wiring.c.agent_id)
                    .where(agent_wiring.c.model == model)
                    .order_by(agent_wiring.c.agent_id)
                ).scalars()
                if code_components(agent_id) or stored_component_exists(agent_id)
            ]
            if agents:
                raise ModelInUse(model, agents)
            tx.execute(delete(model_catalog).where(model_catalog.c.model == model))
        logger.info("Model %s removed from the catalog by %s", model, principal.name)

    def set_default(self, principal: Principal, model: str) -> str:
        """Store ``model`` as the platform default, apply it to this process,
        and return the previous default.

        It must be in the catalog and build. A catalog row is checked again
        under a share lock in the write's own transaction, so a concurrent
        ``DELETE /models`` either sees the new default or removes the row first.
        """
        if model not in [e.model for e in catalog_entries(self._db())]:
            raise ModelNotInCatalog(
                f"Model '{model}' is not in this instance's catalog. Add it "
                f"first: ixora models add {model}"
            )
        try:
            build_model(model)
        except Exception as exc:
            raise ModelUnavailable(f"Model '{model}' cannot be built: {exc}") from exc
        previous = default_model(fresh=True).model
        upsert = insert(runtime_settings).values(
            key=DEFAULT_MODEL_KEY,
            value={"model": model},
            updated_by=principal.id,
            updated_at=func.now(),
        )
        with self._db().begin() as tx:
            if _environment_source(model) is None:
                held = tx.execute(
                    select(model_catalog.c.model)
                    .where(model_catalog.c.model == model)
                    .with_for_update(read=True)
                ).first()
                if held is None:
                    raise ModelNotInCatalog(
                        f"Model '{model}' is not in this instance's catalog. Add "
                        f"it first: ixora models add {model}"
                    )
            tx.execute(
                upsert.on_conflict_do_update(
                    index_elements=[runtime_settings.c.key],
                    set_={
                        "value": upsert.excluded.value,
                        "updated_by": upsert.excluded.updated_by,
                        "updated_at": upsert.excluded.updated_at,
                    },
                )
            )
        logger.info("Default model set to %s by %s", model, principal.name)
        _invalidate_default()
        sync_default_model(fresh=True)
        return previous

    def clear_default(self, principal: Principal) -> None:
        """Drop the stored default (a no-op when none is stored): the
        environment default applies again."""
        with self._db().begin() as tx:
            cleared = tx.execute(
                delete(runtime_settings).where(
                    runtime_settings.c.key == DEFAULT_MODEL_KEY
                )
            ).rowcount
        if cleared:
            logger.info("Default model cleared by %s", principal.name)
        _invalidate_default()
        sync_default_model(fresh=True)


@cache
def get_model_catalog() -> ModelCatalog:
    """The process service."""
    return ModelCatalog()


@cache
def get_model_wiring() -> ModelWiring:
    """The process service."""
    return ModelWiring()
