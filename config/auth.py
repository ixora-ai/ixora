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
    # container by the operator. At boot it is registered for principal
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
    # agno's control plane (os.agno.com): the PEM RSA public key its tokens
    # are signed with, and the audience they carry (the OS id set there). Both
    # set turns on control-plane sign-in (auth/control_plane.py); neither set
    # leaves it off. The IXORA_ prefix keeps both out of instance secrets.
    control_plane_public_key: str | None = Field(
        default=None, alias="IXORA_CONTROL_PLANE_PUBLIC_KEY"
    )
    control_plane_audience: str | None = Field(
        default=None, alias="IXORA_CONTROL_PLANE_AUDIENCE"
    )

    @field_validator("admin_token_sha256", mode="before")
    @classmethod
    def _normalize_hash(cls, value: object) -> object:
        # Compose passes an unset variable as "" — that means "no bootstrap key".
        if isinstance(value, str):
            return value.strip().lower() or None
        return value

    @field_validator(
        "control_plane_public_key", "control_plane_audience", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            # A PEM passed through one env line may carry literal \n.
            return value.strip().replace("\\n", "\n") or None
        return value

    @property
    def control_plane(self) -> bool:
        """Whether control-plane sign-in is on: the key or the audience set.
        The boot stops when only one is (auth.control_plane.check_settings)."""
        return bool(self.control_plane_public_key or self.control_plane_audience)

    @property
    def rate_limit_parsed(self) -> tuple[int, int]:
        reqs, window = self.rate_limit.split("/", 1)
        return int(reqs), int(window)
