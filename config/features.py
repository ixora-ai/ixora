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

    enable_builder: BoolEnv = Field(default=True, alias="IXORA_ENABLE_BUILDER")
    a2a_interface: BoolEnv = Field(default=False, alias="A2A_INTERFACE")
    scheduler: BoolEnv = Field(default=False, alias="IXORA_SCHEDULER")
    agno_tracing: BoolEnv = Field(default=True, alias="AGNO_TRACING")
    # Off: members cannot add personal toolkits (external MCP servers); only
    # admins add toolkits. Instance toolkits and members' existing personal
    # ones keep working.
    member_toolkits: BoolEnv = Field(default=True, alias="IXORA_MEMBER_TOOLKITS")
