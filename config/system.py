"""Multi-system identity settings.

When set by ixora-cli multi-system mode, agents tag themselves with system
name/ID so users can distinguish which IBM i system they're working with.
"""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SystemSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    system_id: str = Field(default="", alias="IXORA_SYSTEM_ID")
    system_name: str = Field(default="", alias="IXORA_SYSTEM_NAME")
    ibmi_system: str | None = Field(default=None, alias="IBMI_SYSTEM")
