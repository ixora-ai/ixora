"""Model-provider API keys.

These are *carried* by Settings but not validated here — the SDK clients
(Anthropic, OpenAI, Google) read the corresponding env vars themselves.
Centralizing the field declarations keeps the schema visible to the
`example.env` generator.
"""

from __future__ import annotations

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ApiKeys(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    anthropic: SecretStr | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    openai: SecretStr | None = Field(default=None, alias="OPENAI_API_KEY")
    google: SecretStr | None = Field(default=None, alias="GOOGLE_API_KEY")
