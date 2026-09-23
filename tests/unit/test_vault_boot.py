"""``check_vault_on_boot``: a key file is generated only for an empty vault.

The database is replaced by a stub that reports secrets per key id; the key
file lives in ``tmp_path`` via ``IXORA_VAULT_KEY_FILE``.
"""

from __future__ import annotations

import logging
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

import vault.boot as boot
from vault.errors import VaultUnavailable
from vault.keyring import KEY_BYTES, Keyring, create_key_file, generate_key, key_id
from vault.service import Vault

OTHER_KEY_ID = key_id(b"\x09" * KEY_BYTES)


class _Engine:
    @contextmanager
    def connect(self) -> Iterator[None]:
        yield None


@pytest.fixture
def key_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data" / "ixora-vault.key"
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(path))
    monkeypatch.setattr(boot, "_vault", None)
    monkeypatch.setattr(boot, "get_engine", _Engine)
    return path


def _stored(monkeypatch: pytest.MonkeyPatch, counts: dict[str, int]) -> None:
    monkeypatch.setattr(boot, "rows_by_key_id", lambda conn: counts)


def test_empty_vault_without_key_file_generates_one(
    key_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _stored(monkeypatch, {})

    with caplog.at_level(logging.WARNING, logger="vault.boot"):
        boot.check_vault_on_boot()

    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
    assert "Back it up" in caplog.text
    assert isinstance(boot._vault, Vault)
    assert boot.get_vault() is boot._vault


def test_secrets_without_key_file_refuse_to_start(
    key_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stored(monkeypatch, {OTHER_KEY_ID: 3})

    with pytest.raises(VaultUnavailable, match="never generates a key") as info:
        boot.check_vault_on_boot()

    assert OTHER_KEY_ID in str(info.value)
    assert not key_path.exists()
    assert boot._vault is None


def test_secrets_under_a_key_the_file_lacks_refuse_to_start(
    key_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_key_file(key_path)
    before = key_path.read_text()
    _stored(monkeypatch, {OTHER_KEY_ID: 1})

    with pytest.raises(VaultUnavailable, match=OTHER_KEY_ID):
        boot.check_vault_on_boot()
    assert key_path.read_text() == before  # never replaced


def test_existing_file_is_never_regenerated_for_an_empty_vault(
    key_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_key_file(key_path)
    before = key_path.read_text()
    _stored(monkeypatch, {})

    boot.check_vault_on_boot()

    assert key_path.read_text() == before


def test_secrets_under_a_decrypt_only_key_are_accepted(
    key_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    create_key_file(key_path)
    old = Keyring.load(key_path)
    key_path.write_text(generate_key() + "\n" + key_path.read_text())
    _stored(monkeypatch, {old.active_key_id: 2})

    boot.check_vault_on_boot()

    assert boot._vault is not None
    assert Keyring.load(key_path).key_ids[1] == old.active_key_id


def test_invalid_key_file_refuses_to_start(
    key_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path.parent.mkdir(parents=True)
    key_path.write_text("garbage\n")
    _stored(monkeypatch, {})

    with pytest.raises(VaultUnavailable, match="line 1"):
        boot.check_vault_on_boot()


def test_unwritable_key_path_explains_the_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(locked / "vault.key"))
    monkeypatch.setattr(boot, "_vault", None)
    monkeypatch.setattr(boot, "get_engine", _Engine)
    _stored(monkeypatch, {})

    with pytest.raises(VaultUnavailable, match="IXORA_VAULT_KEY_FILE"):
        boot.check_vault_on_boot()


def test_get_vault_without_key_file_is_unavailable(key_path: Path) -> None:
    with pytest.raises(VaultUnavailable, match="not found"):
        boot.get_vault()
