"""
Vault
=====

AES-256-GCM secrets in Postgres (``ixora.vault_secrets``), keyed by a keyring
file (``IXORA_VAULT_KEY_FILE``) that never enters the database or the
environment. See ``docs/agent-runtime/vault.md``.
"""

from vault.boot import check_vault_on_boot, get_vault
from vault.errors import SecretNotFound, VaultError, VaultUnavailable
from vault.service import SecretRef, Vault, VaultStatus

__all__ = [
    "SecretNotFound",
    "SecretRef",
    "Vault",
    "VaultError",
    "VaultStatus",
    "VaultUnavailable",
    "check_vault_on_boot",
    "get_vault",
]
