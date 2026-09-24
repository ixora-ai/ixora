"""Model entries for the Agno Registry.

Registers the configured default models plus the ``IXORA_MODELS`` entries
(managed by ``ixora stack models add``) so agno's ``/registry`` endpoint
exposes model provider and ID metadata for discovery. Models admins add
through the API (``ixora.model_catalog``) are not registered.

Instances are built via ``agents.base.get_model`` — not agno's raw factory —
so named-endpoint models (``IXORA_ENDPOINTS``) register with their base URL
and models on a stored provider are tagged to read their key at call time.
Stored agents do not depend on these entries: ``app._agent_load`` builds a
stored agent's model before agno rehydrates it.
"""

from __future__ import annotations

import logging

from agno.models.base import Model

from agents.config import (
    DEFAULT_LEADER_MODEL_ID,
    DEFAULT_MODEL_ID,
    DEFAULT_TEAM_MODEL_ID,
)
from config import settings

logger = logging.getLogger(__name__)


def configured_model_ids() -> list[str]:
    """Model IDs from ``IXORA_MODELS`` (comma-separated ``provider:model-id``)."""
    raw = settings.models.configured_models or ""
    return [entry.strip() for entry in raw.split(",") if entry.strip()]


def _get_model(
    model_id: str | None = None, *, team: bool = False, leader: bool = False
) -> Model | None:
    """Resolve via the ixora resolver.

    Lazy import: agents.base builds the shared PostgresDb wrapper at import
    time. Module-level seam so tests can fake resolution.
    """
    from agents.base import get_model

    return get_model(model_id, team=team, leader=leader)


def create_model_entries() -> list[Model]:
    """Build model instances for registry registration."""
    seen: set[str] = set()
    models: list[Model] = []
    # Defaults resolve through get_model's default path, which falls back to
    # the built-in model (with an error log) instead of raising — a bad
    # IXORA_AGENT_MODEL must not take the API down at startup. All three
    # inherit the base model unless separately overridden, so dedup by id
    # collapses the common all-equal case to a single entry.
    for model_id, team, leader in (
        (DEFAULT_MODEL_ID, False, False),
        (DEFAULT_TEAM_MODEL_ID, True, False),
        (DEFAULT_LEADER_MODEL_ID, False, True),
    ):
        if model_id in seen:
            continue
        seen.add(model_id)
        model = _get_model(team=team, leader=leader)
        if model is not None:
            models.append(model)
    # IXORA_MODELS entries are user-managed; a malformed entry is logged and
    # skipped so a bad env value can't take the API down at startup.
    for model_id in configured_model_ids():
        if model_id in seen:
            continue
        seen.add(model_id)
        try:
            model = _get_model(model_id)
        except Exception as exc:
            logger.warning("Skipping IXORA_MODELS entry %r: %s", model_id, exc)
            continue
        if model is not None:
            models.append(model)
    return models
