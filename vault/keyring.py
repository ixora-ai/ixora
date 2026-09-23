"""The vault keyring: AES-256-GCM keys read from ``IXORA_VAULT_KEY_FILE``.

The file holds one base64url-encoded 32-byte key per line. The first line is
the active key: it encrypts every new value. Later lines only decrypt, which is
what makes rotation possible — add a new first line, restart, run
``python -m vault rotate``, then drop the old line.

A key is named by its key id, the first 16 hex characters of its SHA-256. The
id is stored beside every ciphertext and is safe to log.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from vault.errors import VaultError, VaultUnavailable

KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
# Format version stored in ``vault_secrets.alg``: AES-256-GCM, nonce ‖ ct ‖ tag.
ALG = "A256GCM.1"


def key_id(key: bytes) -> str:
    """The public name of ``key``: the first 16 hex characters of its SHA-256."""
    return hashlib.sha256(key).hexdigest()[:16]


def generate_key() -> str:
    """A new random key, encoded as one key-file line (base64url, no padding)."""
    return base64.urlsafe_b64encode(os.urandom(KEY_BYTES)).rstrip(b"=").decode()


def create_key_file(path: Path) -> None:
    """Write a new one-key file at ``path`` with mode 0600.

    Raises ``FileExistsError`` rather than ever replacing an existing file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        fh.write(generate_key() + "\n")


def _decode_key(line: str, lineno: int, path: Path) -> bytes:
    # Standard base64 (``openssl rand -base64 32``) is accepted too.
    encoded = line.replace("+", "-").replace("/", "_").rstrip("=")
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        key = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != KEY_BYTES:
        raise VaultUnavailable(
            f"Vault key file {path}, line {lineno}: not a base64url-encoded "
            f"{KEY_BYTES}-byte key"
        )
    return key


@dataclass(frozen=True)
class Keyring:
    """The keys of one key file; ``keys[0]`` is the active key."""

    keys: tuple[bytes, ...] = field(repr=False)

    def __post_init__(self) -> None:
        if not self.keys:
            raise VaultUnavailable("The vault keyring holds no key")

    @classmethod
    def load(cls, path: Path) -> Keyring:
        """Read ``path``; blank lines are ignored."""
        try:
            text = path.read_text(encoding="ascii")
        except FileNotFoundError:
            raise VaultUnavailable(f"Vault key file {path} not found") from None
        except UnicodeDecodeError:
            raise VaultUnavailable(f"Vault key file {path} is not ASCII text") from None
        except OSError as exc:
            raise VaultUnavailable(
                f"Cannot read vault key file {path}: {exc.strerror}"
            ) from None
        keys = tuple(
            _decode_key(line.strip(), lineno, path)
            for lineno, line in enumerate(text.splitlines(), start=1)
            if line.strip()
        )
        if not keys:
            raise VaultUnavailable(f"Vault key file {path} holds no key")
        return cls(keys)

    @property
    def active_key_id(self) -> str:
        return key_id(self.keys[0])

    @property
    def key_ids(self) -> list[str]:
        return [key_id(key) for key in self.keys]

    def derive(self, info: bytes) -> list[bytes]:
        """One 32-byte HKDF-SHA256 key per keyring line for the purpose
        ``info``, in keyring order (the active key's first).

        A derived key reveals nothing about the vault key it came from, so a
        purpose such as signing sign-in JWTs needs no secret of its own.
        """
        return [
            HKDF(
                algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=info
            ).derive(key)
            for key in self.keys
        ]

    def seal(self, plaintext: bytes, aad: bytes) -> tuple[bytes, str]:
        """Encrypt under the active key: ``(nonce ‖ ciphertext ‖ tag, key id)``."""
        nonce = os.urandom(NONCE_BYTES)
        sealed = nonce + AESGCM(self.keys[0]).encrypt(nonce, plaintext, aad)
        return sealed, self.active_key_id

    def open(self, sealed: bytes, sealed_key_id: str, aad: bytes) -> bytes:
        """Decrypt ``sealed``; raises :class:`VaultError` on any mismatch.

        A wrong key, a changed or truncated ciphertext, or associated data that
        differs from what was sealed (a moved row, an edited bound field) all
        fail.
        """
        key = next((k for k in self.keys if key_id(k) == sealed_key_id), None)
        if key is None:
            raise VaultError(f"Key {sealed_key_id} is not in the vault keyring")
        if len(sealed) < NONCE_BYTES + TAG_BYTES:
            raise VaultError("Ciphertext is truncated")
        try:
            return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], aad)
        except InvalidTag:
            raise VaultError("Ciphertext failed authentication") from None
