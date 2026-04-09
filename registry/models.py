"""Model entries for the Agno Registry.

Registers the configured default models so AgentOS Studio's ``/registry``
endpoint exposes model provider and ID metadata for discovery.
"""

from __future__ import annotations

from agno.models.base import Model
from agno.models.utils import get_model

from agents.config import DEFAULT_MODEL_ID, DEFAULT_TEAM_MODEL_ID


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
    return models
