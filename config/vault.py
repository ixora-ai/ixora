"""Vault settings: where the keyring file lives.

The file holds the AES-256 keys that encrypt stored secrets (see
``docs/agent-runtime/vault.md``). It is never read from an env var or the
database, so a database dump alone cannot decrypt anything.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class VaultSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    key_file: Path = Field(
        default=Path("/data/ixora-vault.key"), alias="IXORA_VAULT_KEY_FILE"
    )
