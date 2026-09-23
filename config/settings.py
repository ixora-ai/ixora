"""Top-level Settings composition.

The singleton ``settings`` (exported from ``config.__init__``) holds one
instance of every domain sub-settings class. Each sub-class independently
loads from ``.env`` and the process environment, with the process env
taking precedence (Pydantic Settings default behavior).
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from .api_keys import ApiKeys
from .auth import AuthSettings
from .database import DatabaseSettings
from .features import FeatureFlags
from .models import ModelSettings
from .runtime import RuntimeSettings
from .system import SystemSettings
from .tools import ToolSettings
from .vault import VaultSettings


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    models: ModelSettings = Field(default_factory=ModelSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    features: FeatureFlags = Field(default_factory=FeatureFlags)
    system: SystemSettings = Field(default_factory=SystemSettings)
    tools: ToolSettings = Field(default_factory=ToolSettings)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    api_keys: ApiKeys = Field(default_factory=ApiKeys)
    vault: VaultSettings = Field(default_factory=VaultSettings)
