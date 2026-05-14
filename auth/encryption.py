"""
Credential Encryption
=====================

Fernet symmetric encryption for storing IBM i credentials at rest.

Uses ``AUTH_ENCRYPTION_KEY`` env var (base64-encoded 32-byte key).
Generate one with::

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

from __future__ import annotations

import logging
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from config.auth import AuthSettings

logger = logging.getLogger(__name__)


class EncryptionError(Exception):
    """Raised when encryption or decryption fails."""


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    """Return a cached Fernet instance from ``AUTH_ENCRYPTION_KEY``.

    Re-reads AuthSettings on each fresh call so tests that monkeypatch the
    env can use ``_get_fernet.cache_clear()`` to pick up new values.
    Production callers hit the cache after the first call.
    """
    secret = AuthSettings().encryption_key
    if not secret:
        raise EncryptionError(
            "AUTH_ENCRYPTION_KEY is not set. Generate one with: "
            'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        )
    return Fernet(secret.get_secret_value().encode())


def encrypt_credential(plaintext: str) -> str:
    """Encrypt a credential string. Returns a URL-safe base64-encoded token."""
    try:
        return _get_fernet().encrypt(plaintext.encode()).decode()
    except Exception as exc:
        raise EncryptionError(f"Encryption failed: {exc}") from exc


def decrypt_credential(ciphertext: str) -> str:
    """Decrypt a previously encrypted credential string."""
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise EncryptionError(
            "Decryption failed — invalid token or wrong encryption key"
        ) from exc
    except Exception as exc:
        raise EncryptionError(f"Decryption failed: {exc}") from exc
