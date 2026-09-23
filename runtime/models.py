"""Per-agent model override (wiring), resolved override → manifest → default (D8).

1. An override set with ``ixora agents set-model``, persisted in
   ``ixora.agent_wiring``; it survives applies and restarts.
2. A manifest agent's ``model`` preference (``metadata.ixora.model_hint``),
   only when the instance catalog holds it.
3. The instance default model.

A manifest agent is resolved each time agno loads it (``app._agent_load``), so
a new catalog or default applies without re-applying. A code-defined agent's
default is the model its code built; an override is applied to the live object
at startup (:meth:`ModelWiring.apply_overrides`) and on every set or clear.
Studio agents keep the model stored in their definition.

One run may pick another catalog model: ``POST /agents/{id}/runs`` with the
form field ``model``. The run guard checks it and sets :data:`run_model` for
the request; ``app._agent_load`` puts it on the copy of the agent agno builds
for that request only, never on the shared or stored agent.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from contextvars import ContextVar
from functools import cache
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine

from auth.principals import Principal
from db.engine import get_engine
from db.tables import agent_wiring
from runtime.agents import code_components, is_manifest_managed, ixora_metadata

logger = logging.getLogger(__name__)

ModelRule = Literal["override", "manifest", "default"]

# The model one agent run picked: (agent id, live model), for the request only.
run_model: ContextVar[tuple[str, Any] | None] = ContextVar("run_model", default=None)


class ModelUnavailable(ValueError):
    """The model cannot be built, e.g. its provider has no key (HTTP 400)."""


class ModelNotInCatalog(ModelUnavailable):
    """The model is not in this instance's catalog (HTTP 400)."""


def catalog_model_ids() -> list[str]:
    """The instance catalog: the configured defaults plus ``IXORA_MODELS``."""
    from agents.config import (
        DEFAULT_LEADER_MODEL_ID,
        DEFAULT_MODEL_ID,
        DEFAULT_TEAM_MODEL_ID,
    )
    from registry.models import configured_model_ids

    return list(
        dict.fromkeys(
            [
                DEFAULT_MODEL_ID,
                DEFAULT_TEAM_MODEL_ID,
                DEFAULT_LEADER_MODEL_ID,
                *configured_model_ids(),
            ]
        )
    )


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
            f"Model '{model}' is not in this instance's catalog. Add it with "
            f"'ixora stack models add {model}', or choose one of: "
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
        """Override the agent's model; the model must be in the catalog."""
        catalog_model(model)
        upsert = insert(agent_wiring).values(
            agent_id=agent_id,
            model=model,
            model_set_by=principal.id,
            model_set_at=func.now(),
        )
        with self._db().begin() as db:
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

    def resolve(self, agent_id: str, hint: str | None) -> tuple[str, ModelRule]:
        """The model a manifest agent runs with, and the rule that chose it."""
        override = self.override(agent_id)
        if override:
            return override, "override"
        if hint and hint in catalog_model_ids():
            return hint, "manifest"
        return default_model_id(), "default"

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


def stored_model_id(config: Mapping[str, Any]) -> str | None:
    """The model a stored agent's config runs with under D8, or ``None`` to keep
    the model the config stores (Studio agents).

    The agent id comes from the manifest definition stored beside the config:
    agno sets ``agent.id`` only after ``from_dict`` returns.
    """
    from app.manifest.compile import DEFINITION_KEY

    definition = config.get(DEFINITION_KEY)
    if not is_manifest_managed(config.get("metadata")) or not isinstance(
        definition, dict
    ):
        return None
    agent_id = definition.get("id")
    if not agent_id:
        return None
    hint = ixora_metadata(config).get("model_hint")
    model_id, _ = get_model_wiring().resolve(
        str(agent_id), hint if isinstance(hint, str) else None
    )
    return model_id


@cache
def get_model_wiring() -> ModelWiring:
    """The process service."""
    return ModelWiring()
