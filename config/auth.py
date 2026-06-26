"""Authentication and MCP credential-exchange settings.

Cross-field validation enforces the rule that today fails silently:
  * ``MCP_AUTH_MODE=ibmi`` requires ``AUTH_ENCRYPTION_KEY``

``AUTH_ENABLED=true`` does NOT require ``AUTH_MASTER_KEY`` — bootstrap is
optional. Apps that pre-seed API keys via SQL don't need a master key.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from ._types import BoolEnv


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    enabled: BoolEnv = Field(default=False, alias="AUTH_ENABLED")
    # Single-user-local convenience: seed one admin key named "local" from
    # AUTH_MASTER_KEY so a local ibmi-mode stack is usable without multi-tenant
    # setup. The CLI installer provisions the key; users never touch it.
    local_single_user: BoolEnv = Field(default=False, alias="IXORA_LOCAL_SINGLE_USER")
    master_key: SecretStr | None = Field(default=None, alias="AUTH_MASTER_KEY")
    encryption_key: SecretStr | None = Field(default=None, alias="AUTH_ENCRYPTION_KEY")
    rate_limit: str = Field(default="100/60", alias="AUTH_RATE_LIMIT")
    mcp_auth_mode: Literal["none", "ibmi"] = Field(
        default="none", alias="MCP_AUTH_MODE"
    )
    ibmi_key_id: str = Field(default="ixora", alias="IBMI_AUTH_KEY_ID")
    private_key_path: str = Field(
        default="/secrets/private.pem", alias="IBMI_AUTH_PRIVATE_KEY_PATH"
    )
    public_key_path: str = Field(
        default="/secrets/public.pem", alias="IBMI_AUTH_PUBLIC_KEY_PATH"
    )
    os_security_key: SecretStr | None = Field(default=None, alias="OS_SECURITY_KEY")
    ixora_url: str = Field(default="http://localhost:8000", alias="IXORA_URL")

    @property
    def rate_limit_parsed(self) -> tuple[int, int]:
        reqs, window = self.rate_limit.split("/", 1)
        return int(reqs), int(window)

    @model_validator(mode="after")
    def _validate_combinations(self) -> AuthSettings:
        if self.mcp_auth_mode == "ibmi" and not self.encryption_key:
            raise ValueError("AUTH_ENCRYPTION_KEY is required when MCP_AUTH_MODE=ibmi")
        return self
