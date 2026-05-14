"""Unit tests for ``auth.encryption``.

Covers Fernet round-trip, wrong-key rejection, missing env var, and
``_get_fernet`` lru_cache behavior.
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from auth import encryption
from auth.encryption import (
    EncryptionError,
    _get_fernet,
    decrypt_credential,
    encrypt_credential,
)


@pytest.fixture(autouse=True)
def _clear_fernet_cache() -> None:
    """Ensure each test gets a fresh Fernet (env-var-driven)."""
    _get_fernet.cache_clear()


@pytest.fixture
def fernet_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("AUTH_ENCRYPTION_KEY", key)
    return key


class TestRoundTrip:
    def test_encrypt_decrypt_round_trip(self, fernet_key: str) -> None:
        plaintext = "ibmi-secret-password"
        ciphertext = encrypt_credential(plaintext)
        assert ciphertext != plaintext
        assert decrypt_credential(ciphertext) == plaintext

    def test_encrypt_produces_different_output_each_call(self, fernet_key: str) -> None:
        """Fernet uses a random IV — same plaintext yields different ciphertext."""
        plaintext = "same-input"
        a = encrypt_credential(plaintext)
        b = encrypt_credential(plaintext)
        assert a != b
        assert decrypt_credential(a) == plaintext
        assert decrypt_credential(b) == plaintext

    def test_empty_string_round_trip(self, fernet_key: str) -> None:
        assert decrypt_credential(encrypt_credential("")) == ""

    def test_unicode_round_trip(self, fernet_key: str) -> None:
        plaintext = "café-naïve-π—λ"
        assert decrypt_credential(encrypt_credential(plaintext)) == plaintext


class TestRejection:
    def test_missing_env_var_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("AUTH_ENCRYPTION_KEY", raising=False)
        with pytest.raises(EncryptionError, match="AUTH_ENCRYPTION_KEY"):
            encrypt_credential("anything")

    def test_empty_env_var_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("AUTH_ENCRYPTION_KEY", "")
        with pytest.raises(EncryptionError, match="AUTH_ENCRYPTION_KEY"):
            encrypt_credential("anything")

    def test_invalid_key_format_raises_on_first_use(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("AUTH_ENCRYPTION_KEY", "not-a-valid-fernet-key")
        with pytest.raises(EncryptionError):
            encrypt_credential("anything")

    def test_decrypt_with_wrong_key_raises(
        self, fernet_key: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from config import reload as _reload_config

        ciphertext = encrypt_credential("secret")
        # Rotate to a different key — must invalidate both the Fernet cache
        # AND the settings singleton so the next _get_fernet() re-reads env.
        _get_fernet.cache_clear()
        monkeypatch.setenv("AUTH_ENCRYPTION_KEY", Fernet.generate_key().decode())
        _reload_config()
        with pytest.raises(EncryptionError, match="invalid token or wrong"):
            decrypt_credential(ciphertext)

    def test_decrypt_corrupt_ciphertext_raises(self, fernet_key: str) -> None:
        with pytest.raises(EncryptionError):
            decrypt_credential("not-a-real-fernet-token")


class TestCacheBehavior:
    def test_get_fernet_is_cached(self, fernet_key: str) -> None:
        first = _get_fernet()
        second = _get_fernet()
        assert first is second

    def test_cache_survives_env_var_change(
        self, fernet_key: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Once cached, subsequent env var changes are ignored until cache clear."""
        from config import reload as _reload_config

        first = _get_fernet()
        monkeypatch.setenv("AUTH_ENCRYPTION_KEY", Fernet.generate_key().decode())
        second = _get_fernet()  # Still the cached instance from first call
        assert first is second
        # After clearing both caches, the new key is picked up.
        encryption._get_fernet.cache_clear()
        _reload_config()
        third = _get_fernet()
        assert third is not first
