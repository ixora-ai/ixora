"""Associated data binds each ciphertext to its row; rotation across two keys.

Pure crypto: a secret's row is modelled by the fields :func:`associated_data`
takes, so a database edit is a changed field. The Postgres round trip of the
same properties is ``tests/integration/test_vault_store.py``.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from vault.errors import VaultError
from vault.keyring import KEY_BYTES, Keyring, key_id
from vault.service import associated_data

OLD_KEY = b"\x01" * KEY_BYTES
NEW_KEY = b"\x02" * KEY_BYTES


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "secret_id": UUID("00000000-0000-0000-0000-00000000000a"),
        "owner_id": UUID("00000000-0000-0000-0000-00000000000b"),
        "kind": "connection.password",
        "name": "adam@acmedev",
        "bound": {"host": "acmedev.example.com", "port": 8076, "user": "ADAM"},
    }
    row.update(overrides)
    return row


def _sealed(keyring: Keyring, row: dict[str, Any], value: bytes = b"s3cret") -> bytes:
    return keyring.seal(value, associated_data(**row))[0]


def test_associated_data_is_canonical_json() -> None:
    row = _row(bound={"user": "ADAM", "port": 8076, "host": "acmedev.example.com"})

    aad = associated_data(**row)

    assert aad == (
        b'{"bound":{"host":"acmedev.example.com","port":8076,"user":"ADAM"},'
        b'"id":"00000000-0000-0000-0000-00000000000a","kind":"connection.password",'
        b'"name":"adam@acmedev","owner":"00000000-0000-0000-0000-00000000000b","v":1}'
    )
    assert associated_data(**_row()) == aad  # bound key order is irrelevant


def test_instance_scope_owner_is_null() -> None:
    aad = json.loads(associated_data(**_row(owner_id=None, bound={})))
    assert aad["owner"] is None and aad["bound"] == {}


@pytest.mark.parametrize(
    "change",
    [
        {"host": "attacker.example.com"},
        {"port": 9999},
        {"user": "QSECOFR"},
    ],
    ids=["host", "port", "user"],
)
def test_editing_a_bound_field_fails_to_decrypt(change: dict[str, Any]) -> None:
    keyring = Keyring((OLD_KEY,))
    row = _row()
    sealed = _sealed(keyring, row)
    edited = _row(bound={**row["bound"], **change})

    with pytest.raises(VaultError):
        keyring.open(sealed, keyring.active_key_id, associated_data(**edited))


@pytest.mark.parametrize(
    "change",
    [
        {"secret_id": uuid4()},
        {"owner_id": uuid4()},
        {"owner_id": None},
        {"kind": "instance.env"},
        {"name": "adam@acmeprod"},
        {"bound": {}},
    ],
    ids=["id", "owner", "owner-null", "kind", "name", "bound-dropped"],
)
def test_editing_the_row_identity_fails_to_decrypt(change: dict[str, Any]) -> None:
    keyring = Keyring((OLD_KEY,))
    sealed = _sealed(keyring, _row())

    with pytest.raises(VaultError):
        keyring.open(sealed, keyring.active_key_id, associated_data(**_row(**change)))


def test_swapping_ciphertexts_between_rows_fails() -> None:
    keyring = Keyring((OLD_KEY,))
    row_a = _row(secret_id=uuid4(), name="a")
    row_b = _row(secret_id=uuid4(), name="b")
    sealed_a, sealed_b = _sealed(keyring, row_a, b"alpha"), _sealed(keyring, row_b)

    for sealed, other in ((sealed_a, row_b), (sealed_b, row_a)):
        with pytest.raises(VaultError):
            keyring.open(sealed, keyring.active_key_id, associated_data(**other))
    assert keyring.open(sealed_a, keyring.active_key_id, associated_data(**row_a)) == (
        b"alpha"
    )


def test_rotation_with_two_keys() -> None:
    """New first line decrypts old rows and re-seals them; the old line can go."""
    row = _row()
    aad = associated_data(**row)
    sealed_old, old_id = Keyring((OLD_KEY,)).seal(b"s3cret", aad)
    rotating = Keyring((NEW_KEY, OLD_KEY))

    plaintext = rotating.open(sealed_old, old_id, aad)
    resealed, new_id = rotating.seal(plaintext, aad)

    assert (old_id, new_id) == (key_id(OLD_KEY), key_id(NEW_KEY))
    rotated = Keyring((NEW_KEY,))
    assert rotated.open(resealed, new_id, aad) == b"s3cret"
    with pytest.raises(VaultError, match="not in the vault keyring"):
        rotated.open(sealed_old, old_id, aad)
