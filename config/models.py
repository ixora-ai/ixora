"""Model selection settings — agent, team, learning, embedding model IDs.

These are the *env-var* layer only. The YAML merge with ``agent_models.yaml``
(env > YAML > hardcoded fallback) is applied in ``agents/config.py`` to
preserve the existing precedence without coupling YAML loading to this
package.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ModelSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    agent_model: str | None = Field(default=None, alias="IXORA_AGENT_MODEL")
    team_model: str | None = Field(default=None, alias="IXORA_TEAM_MODEL")
    # Comma-separated ``provider:model-id`` catalog entries managed by
    # ``ixora stack models add``; registered into the Agno Registry at startup.
    configured_models: str | None = Field(default=None, alias="IXORA_MODELS")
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
