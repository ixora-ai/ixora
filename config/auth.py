"""API authentication settings.

One switch, ``IXORA_AUTH``: ``token`` (default) requires ``Authorization: Bearer
ixp_…`` on every non-exempt request; ``none`` (local development only) runs
every request as the built-in ``local`` admin principal.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    mode: Literal["token", "none"] = Field(default="token", alias="IXORA_AUTH")
    # SHA-256 (hex) of an admin token generated outside the container (by the
    # ixora CLI). At boot the token is registered for principal ``admin``; the
    # plaintext never reaches the container environment.
    admin_token_sha256: str | None = Field(
        default=None, alias="IXORA_ADMIN_TOKEN_SHA256", pattern=r"^[0-9a-f]{64}$"
    )
    rate_limit: str = Field(default="100/60", alias="AUTH_RATE_LIMIT")

    @field_validator("admin_token_sha256", mode="before")
    @classmethod
    def _normalize_hash(cls, value: object) -> object:
        # Compose passes an unset variable as "" — that means "no bootstrap token".
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @property
    def rate_limit_parsed(self) -> tuple[int, int]:
        reqs, window = self.rate_limit.split("/", 1)
        return int(reqs), int(window)
