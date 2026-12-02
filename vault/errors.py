"""Vault exceptions. Messages never carry key material or plaintext."""

from __future__ import annotations


class VaultError(Exception):
    """A vault operation failed (including a ciphertext that fails to decrypt)."""


class VaultUnavailable(VaultError):
    """The keyring is missing, unreadable, or cannot decrypt what the vault holds.

    Routes answer it with HTTP 503.
    """


class SecretNotFound(VaultError):
    """No secret with the requested id (or name)."""


class SecretLimitReached(VaultError):
    """The owner holds :data:`vault.service.OWNER_SECRETS` secrets already."""
