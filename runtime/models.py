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
3. The instance default model.

A manifest agent is resolved each time agno loads it (``app._agent_load``), so
a new catalog or default applies without re-applying. A code-defined agent's
default is the model its code built; an override is applied to the live object
at startup (:meth:`ModelWiring.apply_overrides`) and on every set or clear.
Other stored agents keep the model stored in their definition
(:func:`stored_model`).

One run may pick another catalog model: ``POST /agents/{id}/runs`` with the
form field ``model``. The run guard checks it and sets :data:`run_model` for
the request; ``app._agent_load`` puts it on the copy of the agent agno builds
for that request only, never on the shared or stored agent.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from auth.principals import Principal
from db.engine import get_engine
from db.tables import agent_wiring, model_catalog, model_providers, principals
from providers import kinds
from runtime.agents import (
    code_components,
    is_manifest_managed,
    ixora_metadata,
    stored_component_exists,
)

logger = logging.getLogger(__name__)

ModelRule = Literal["override", "manifest", "default"]
CatalogSource = Literal["environment", "api"]
ProviderSource = Literal["api", "environment", "agno"]
AddAction = Literal["created", "unchanged"]

# The model one agent run picked: (agent id, live model), for the request only.
run_model: ContextVar[tuple[str, Any] | None] = ContextVar("run_model", default=None)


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
    """Agents override their model with it (HTTP 409 ``{"agents": [...]}``)."""

    def __init__(self, model: str, agent_ids: Sequence[str]) -> None:
        self.agent_ids = list(agent_ids)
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
    stored provider (``api``), agno's own class, or nothing yet (``None``)."""
    from providers.service import get_providers_service

    if kinds.is_environment_provider(prefix):
        return "environment"
    if prefix in get_providers_service().snapshot():
        return "api"
    if kinds.is_agno_provider(prefix):
        return "agno"
    return None


def default_model_id() -> str:
    from agents.config import DEFAULT_MODEL_ID

    return DEFAULT_MODEL_ID


def build_model(model_id: str) -> Any:
    """A live model for ``provider:model-id`` through ixora's resolver (which
    knows the named endpoints); raises when it cannot be built."""
    from agents.base import get_model

    return get_model(model_id)


def catalog_model(model: str) -> Any:
    """A live model for ``model``, which must be in the catalog and build."""
    catalog = catalog_model_ids()
    if model not in catalog:
        raise ModelNotInCatalog(
            f"Model '{model}' is not in this instance's catalog. An admin can add "
            f"it with 'ixora models add {model}', or choose one of: "
            f"{', '.join(catalog)}"
        )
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
        with self._db().connect() as db:
            return db.execute(
                select(agent_wiring.c.model).where(agent_wiring.c.agent_id == agent_id)
            ).scalar_one_or_none()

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
        """Drop the override; a code-defined agent gets its code's model back."""
        with self._db().begin() as db:
            db.execute(delete(agent_wiring).where(agent_wiring.c.agent_id == agent_id))
        for component in code_components(agent_id):
            swap_model(component.obj, component.default_model)

    def candidates(
        self, agent_id: str, hint: str | None
    ) -> list[tuple[str, ModelRule]]:
        """The models a manifest agent may run with, most preferred first: its
        override, its manifest's preference while the catalog holds it, and
        the instance default."""
        found: list[tuple[str, ModelRule]] = []
        override = self.override(agent_id)
        if override:
            found.append((override, "override"))
        if hint and hint in catalog_model_ids():
            found.append((hint, "manifest"))
        found.append((default_model_id(), "default"))
        return found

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


def stored_model(config: Mapping[str, Any]) -> Any | None:
    """The live model a stored agent's config runs with, built before agno
    rehydrates it; ``None`` leaves the stored model to agno.

    - A manifest agent: the first of its candidates (D8) that builds; when
      none does, building the default raises.
    - Another config whose model dict names ``anthropic``, ``openai`` or
      ``google`` (in any case), an ``IXORA_ENDPOINTS`` name, or a name agno
      does not resolve: ``build_model("<provider>:<id>")``, so the model gets
      ixora's endpoint URL or stored provider.
    - A model of another agno provider stays with agno.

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
    model = config.get("model")
    if not isinstance(model, Mapping) or not model.get("id"):
        return None
    provider = str(model.get("provider") or "").lower()
    if not provider:
        return None
    if (
        provider in kinds.BUILTIN
        or provider in kinds.endpoints()
        or not kinds.is_agno_provider(provider)
    ):
        return build_model(f"{provider}:{model['id']}")
    return None


class ModelCatalog:
    """Add and remove the catalog's rows (``POST /models``, ``DELETE /models``)."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def add(self, principal: Principal, model: str) -> tuple[CatalogEntry, AddAction]:
        """Add ``model``; ``unchanged`` when the catalog already holds it.

        It must build, and a prefix that is not a built-in, an environment or
        an agno provider must name a stored provider. That check runs under a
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
        """Remove ``model``'s row; refused for an environment entry and while
        an existing agent overrides its model with it."""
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


@cache
def get_model_catalog() -> ModelCatalog:
    """The process service."""
    return ModelCatalog()


@cache
def get_model_wiring() -> ModelWiring:
    """The process service."""
    return ModelWiring()
