"""API authentication settings.

One switch, ``IXORA_AUTH``: ``token`` (default) requires an access JWT or a
service-account token on every non-public request (``auth/README.md``);
``none`` (local development only) runs every request as the built-in ``local``
admin principal.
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
    # SHA-256 (hex) of the admin's bootstrap sign-in key, generated outside the
    # container (by the ixora CLI). At boot it is registered for principal
    # ``admin``; the plaintext never reaches the container environment.
    admin_token_sha256: str | None = Field(
        default=None, alias="IXORA_ADMIN_TOKEN_SHA256", pattern=r"^[0-9a-f]{64}$"
    )
    rate_limit: str = Field(default="100/60", alias="AUTH_RATE_LIMIT")
    # Days agno's decision trail keeps a row (``auth.audit.prune_decisions``);
    # the change trail is never pruned.
    audit_retention_days: int = Field(
        default=30, ge=1, le=3650, alias="IXORA_AUDIT_RETENTION_DAYS"
    )

    @field_validator("admin_token_sha256", mode="before")
    @classmethod
    def _normalize_hash(cls, value: object) -> object:
        # Compose passes an unset variable as "" — that means "no bootstrap key".
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @property
    def rate_limit_parsed(self) -> tuple[int, int]:
        reqs, window = self.rate_limit.split("/", 1)
        return int(reqs), int(window)
