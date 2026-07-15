"""Model selection settings — agent, team, learning, embedding model IDs.

These are the *env-var* layer only. The YAML merge with ``agent_models.yaml``
(env > YAML > hardcoded fallback) is applied in ``agents/config.py`` to
preserve the existing precedence without coupling YAML loading to this
package.
"""

from __future__ import annotations

import json
import logging
import re
from functools import cached_property

from pydantic import BaseModel, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Endpoint names double as model-id prefixes (``<name>:<served-id>``), so they
# must be colon/comma-free and shell-friendly.
_ENDPOINT_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


class EndpointConfig(BaseModel):
    """One OpenAI-compatible endpoint from the ``IXORA_ENDPOINTS`` JSON map.

    ``api_key_var`` names a flat env key holding the bearer token (secrets are
    never embedded in the JSON itself); ``None`` means a no-auth endpoint.
    """

    base_url: str
    api_key_var: str | None = None


def parse_endpoints(raw: str | None) -> dict[str, EndpointConfig]:
    """Parse the ``IXORA_ENDPOINTS`` JSON map, degrading instead of raising.

    The value is user-managed (hand-editable ``.env``), so a malformed entry is
    logged and dropped — and unparseable JSON yields an empty map — rather than
    taking the API down at startup.
    """
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError as exc:
        logger.error("IXORA_ENDPOINTS is not valid JSON; ignoring it: %s", exc)
        return {}
    if not isinstance(data, dict):
        logger.error(
            "IXORA_ENDPOINTS must be a JSON object mapping endpoint names to "
            "configs, got %s; ignoring it",
            type(data).__name__,
        )
        return {}
    endpoints: dict[str, EndpointConfig] = {}
    for name, cfg in data.items():
        if not isinstance(name, str) or not _ENDPOINT_NAME_RE.match(name):
            logger.error(
                "Skipping IXORA_ENDPOINTS entry %r: endpoint names must match %s",
                name,
                _ENDPOINT_NAME_RE.pattern,
            )
            continue
        try:
            endpoints[name] = EndpointConfig.model_validate(cfg)
        except ValidationError as exc:
            logger.error("Skipping IXORA_ENDPOINTS entry %r: %s", name, exc)
    return endpoints


class ModelSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    agent_model: str | None = Field(default=None, alias="IXORA_AGENT_MODEL")
    # Optional team-member override. When unset, members inherit agent_model.
    team_model: str | None = Field(default=None, alias="IXORA_TEAM_MODEL")
    # Optional team-leader override. When unset, leaders inherit agent_model.
    leader_model: str | None = Field(default=None, alias="IXORA_LEADER_MODEL")
    # Comma-separated ``provider:model-id`` catalog entries managed by
    # ``ixora stack models add``; registered into the Agno Registry at startup.
    configured_models: str | None = Field(default=None, alias="IXORA_MODELS")
    # JSON map of named OpenAI-compatible endpoints managed by
    # ``ixora stack models endpoint add``; each name is a model-id prefix.
    # Kept as the raw string so malformed values degrade (see parse_endpoints)
    # instead of failing settings construction.
    configured_endpoints: str | None = Field(default=None, alias="IXORA_ENDPOINTS")
    context_provider_model: str | None = Field(
        default=None, alias="IXORA_CONTEXT_PROVIDER_MODEL"
    )
    learning_model: str | None = Field(default=None, alias="IXORA_LEARNING_MODEL")
    embedding_model: str | None = Field(default=None, alias="IXORA_EMBEDDING_MODEL")
    embedding_provider: str | None = Field(
        default=None, alias="IXORA_EMBEDDING_PROVIDER"
    )
    model_provider: str | None = Field(default=None, alias="IXORA_MODEL_PROVIDER")
    openai_base_url: str | None = Field(default=None, alias="IXORA_OPENAI_BASE_URL")

    @cached_property
    def endpoints(self) -> dict[str, EndpointConfig]:
        """Named OpenAI-compatible endpoints, keyed by model-id prefix."""
        return parse_endpoints(self.configured_endpoints)
