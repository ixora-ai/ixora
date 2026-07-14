"""Model entries for the Agno Registry.

Registers the configured default models plus the ``IXORA_MODELS`` catalog
(managed by ``ixora stack models add``) so AgentOS Studio's ``/registry``
endpoint exposes model provider and ID metadata for discovery.
"""

from __future__ import annotations

import logging

from agno.models.base import Model
from agno.models.utils import get_model

from agents.config import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID
from config import settings

logger = logging.getLogger(__name__)


def configured_model_ids() -> list[str]:
    """Model IDs from ``IXORA_MODELS`` (comma-separated ``provider:model-id``)."""
    raw = settings.models.configured_models or ""
    return [entry.strip() for entry in raw.split(",") if entry.strip()]


def create_model_entries() -> list[Model]:
    """Build model instances for registry registration."""
    seen: set[str] = set()
    models: list[Model] = []
    for model_id in (DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID):
        if model_id not in seen:
            seen.add(model_id)
            model = get_model(model=model_id)
            if model is not None:
                models.append(model)
    # IXORA_MODELS entries are user-managed; a malformed entry is logged and
    # skipped so a bad env value can't take the API down at startup.
    for model_id in configured_model_ids():
        if model_id in seen:
            continue
        seen.add(model_id)
        try:
            model = get_model(model=model_id)
        except Exception as exc:
            logger.warning("Skipping IXORA_MODELS entry %r: %s", model_id, exc)
            continue
        if model is not None:
            models.append(model)
    return models
