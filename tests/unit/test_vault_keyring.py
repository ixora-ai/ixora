"""Keyring file parsing, key ids, key-file creation, and AES-256-GCM seal/open."""

from __future__ import annotations

import base64
import hashlib
import os
import stat
from pathlib import Path

import pytest

from vault.errors import VaultError, VaultUnavailable
from vault.keyring import (
    KEY_BYTES,
    NONCE_BYTES,
    Keyring,
    create_key_file,
    generate_key,
    key_id,
)

AAD = b'{"v":1}'


def _key(fill: int) -> bytes:
    return bytes([fill]) * KEY_BYTES


def _line(key: bytes) -> str:
    return base64.urlsafe_b64encode(key).rstrip(b"=").decode()


def test_key_id_is_the_sha256_prefix() -> None:
    key = _key(1)
    assert key_id(key) == hashlib.sha256(key).hexdigest()[:16]
    assert len(key_id(key)) == 16


def test_generate_key_is_a_random_32_byte_base64url_line() -> None:
    first, second = generate_key(), generate_key()
    assert first != second
    assert "=" not in first and "+" not in first and "/" not in first
    padded = first + "=" * (-len(first) % 4)
    assert len(base64.urlsafe_b64decode(padded)) == KEY_BYTES


def test_first_line_is_the_active_key_and_blank_lines_are_ignored(
    tmp_path: Path,
) -> None:
    path = tmp_path / "vault.key"
    path.write_text(f"\n{_line(_key(2))}\n\n  {_line(_key(1))}  \n")

    keyring = Keyring.load(path)

    assert keyring.keys == (_key(2), _key(1))
    assert keyring.active_key_id == key_id(_key(2))
    assert keyring.key_ids == [key_id(_key(2)), key_id(_key(1))]


def test_standard_padded_base64_is_accepted(tmp_path: Path) -> None:
    key = os.urandom(KEY_BYTES)
    path = tmp_path / "vault.key"
    path.write_text(base64.b64encode(key).decode() + "\n")
    assert Keyring.load(path).keys == (key,)


@pytest.mark.parametrize(
    "line",
    [
        "not base64 at all!",
        _line(b"\x01" * 16),  # a 16-byte key
        _line(b"\x01" * 33),
    ],
)
def test_invalid_key_line_names_the_line_not_its_content(
    tmp_path: Path, line: str
) -> None:
    path = tmp_path / "vault.key"
    path.write_text(f"{_line(_key(1))}\n{line}\n")

    with pytest.raises(VaultUnavailable, match="line 2") as info:
        Keyring.load(path)
    assert line not in str(info.value)


def test_missing_empty_and_binary_files_are_unavailable(tmp_path: Path) -> None:
    with pytest.raises(VaultUnavailable, match="not found"):
        Keyring.load(tmp_path / "absent.key")

    empty = tmp_path / "empty.key"
    empty.write_text("\n\n")
    with pytest.raises(VaultUnavailable, match="holds no key"):
        Keyring.load(empty)

    binary = tmp_path / "binary.key"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(VaultUnavailable, match="not ASCII"):
        Keyring.load(binary)


def test_create_key_file_is_0600_and_never_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "vault.key"
    create_key_file(path)

    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    first = Keyring.load(path)
    assert len(first.keys) == 1

    with pytest.raises(FileExistsError):
        create_key_file(path)
    assert Keyring.load(path) == first


def test_repr_never_shows_key_material() -> None:
    key = _key(7)
    assert key.hex() not in repr(Keyring((key,)))
    assert repr(key) not in repr(Keyring((key,)))


def test_an_empty_keyring_is_refused() -> None:
    with pytest.raises(VaultUnavailable):
        Keyring(())


def test_seal_open_round_trip_with_a_fresh_nonce_each_time() -> None:
    keyring = Keyring((_key(3),))

    sealed, sealed_key_id = keyring.seal(b"s3cret", AAD)
    again, _ = keyring.seal(b"s3cret", AAD)

    assert sealed_key_id == keyring.active_key_id
    assert sealed[:NONCE_BYTES] != again[:NONCE_BYTES]
    assert b"s3cret" not in sealed
    assert keyring.open(sealed, sealed_key_id, AAD) == b"s3cret"


def test_tampered_ciphertext_fails() -> None:
    keyring = Keyring((_key(3),))
    sealed, sealed_key_id = keyring.seal(b"s3cret", AAD)
    tampered = sealed[:-1] + bytes([sealed[-1] ^ 1])

    with pytest.raises(VaultError, match="failed authentication"):
        keyring.open(tampered, sealed_key_id, AAD)


@pytest.mark.parametrize("length", [0, 5, NONCE_BYTES, NONCE_BYTES + 15])
def test_truncated_ciphertext_fails_as_a_vault_error(length: int) -> None:
    keyring = Keyring((_key(3),))
    sealed, sealed_key_id = keyring.seal(b"s3cret", AAD)

    with pytest.raises(VaultError, match="truncated"):
        keyring.open(sealed[:length], sealed_key_id, AAD)


def test_open_under_an_unknown_key_id_fails() -> None:
    sealed, sealed_key_id = Keyring((_key(3),)).seal(b"s3cret", AAD)

    with pytest.raises(VaultError, match="not in the vault keyring"):
        Keyring((_key(4),)).open(sealed, sealed_key_id, AAD)


def test_derive_is_one_stable_key_per_line_and_differs_by_purpose() -> None:
    keyring = Keyring((_key(3), _key(4)))

    derived = keyring.derive(b"ixora-jwt-hs256-v1")

    assert len(derived) == 2
    assert all(len(key) == KEY_BYTES for key in derived)
    assert derived[0] != derived[1]
    assert derived[0] not in (_key(3), _key(4))
    assert Keyring((_key(3),)).derive(b"ixora-jwt-hs256-v1") == derived[:1]
    assert keyring.derive(b"another-purpose")[0] != derived[0]
