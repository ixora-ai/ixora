"""Feature flags — opt-in gates for agent variants and runtime behavior."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ._types import BoolEnv


class FeatureFlags(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    enable_builder: BoolEnv = Field(default=False, alias="IXORA_ENABLE_BUILDER")
    enable_experimental: BoolEnv = Field(
        default=False, alias="IXORA_ENABLE_EXPERIMENTAL"
    )
    enable_learning_demo: BoolEnv = Field(
        default=False, alias="IXORA_ENABLE_LEARNING_DEMO"
    )
    cli_mode: BoolEnv = Field(default=False, alias="IXORA_CLI_MODE")
    a2a_interface: BoolEnv = Field(default=False, alias="A2A_INTERFACE")
    agno_tracing: BoolEnv = Field(default=True, alias="AGNO_TRACING")
