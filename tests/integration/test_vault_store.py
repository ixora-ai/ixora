"""The vault against real Postgres.

A canary plaintext must never appear in any stored column; database edits that
redirect a bound field or swap ciphertexts must fail to decrypt; rotation
re-encrypts every row under the new key, all or nothing; every operation is
audited. The boot check and the instance-secret export run against the same
database.
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

import vault.boot as boot
from db.tables import ensure_ixora_tables, vault_audit, vault_secrets
from vault.env import INSTANCE_ENV, inject_instance_secrets
from vault.errors import SecretNotFound, VaultError, VaultUnavailable
from vault.keyring import KEY_BYTES, Keyring, create_key_file
from vault.service import Vault
from tests.integration.conftest import add_principal

BOUND = {"host": "acmedev.example.com", "port": 8076, "user": "ADAM"}
KIND = "connection.password"


@pytest.fixture
def keyring() -> Keyring:
    return Keyring((os.urandom(KEY_BYTES),))


@pytest.fixture
def owner(bound_engine: Engine) -> UUID:
    principal_id = uuid4()
    with bound_engine.begin() as conn:
        add_principal(conn, principal_id, "adam", "member")
    return principal_id


@pytest.fixture
def vault(bound_engine: Engine, keyring: Keyring) -> Vault:
    return Vault(keyring, bound_engine)


def _audit(engine: Engine) -> list[tuple[str, str, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                vault_audit.c.action, vault_audit.c.outcome, vault_audit.c.purpose
            ).order_by(vault_audit.c.id)
        ).all()
    return [tuple(row) for row in rows]


def _occurrences(engine: Engine, needle: str) -> list[str]:
    """Every ``schema.table.column`` in the database whose value contains ``needle``."""
    hits: list[str] = []
    with engine.connect() as conn:
        columns = conn.execute(
            text(
                "SELECT c.table_schema, c.table_name, c.column_name, c.data_type "
                "FROM information_schema.columns c "
                "JOIN information_schema.tables t USING (table_schema, table_name) "
                "WHERE t.table_type = 'BASE TABLE' "
                "AND c.table_schema NOT IN ('pg_catalog', 'information_schema')"
            )
        ).all()
        for schema, table, column, data_type in columns:
            target = f'"{schema}"."{table}"'
            if data_type == "bytea":
                clause, value = f'position(:needle IN "{column}") > 0', needle.encode()
            else:
                clause, value = f'position(:needle IN "{column}"::text) > 0', needle
            found = conn.execute(
                text(f"SELECT count(*) FROM {target} WHERE {clause}"), {"needle": value}
            ).scalar_one()
            if found:
                hits.append(f"{schema}.{table}.{column}")
    return hits


def test_canary_plaintext_is_never_stored(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    canary = f"canary-{uuid4().hex}"

    ref = vault.put(
        owner_id=owner,
        kind=KIND,
        name="adam@acmedev",
        value=SecretStr(canary),
        bound=BOUND,
        actor="adam",
    )
    revealed = vault.reveal(ref.id, purpose="sign-on", actor="adam", run_id="run-1")

    assert revealed.get_secret_value() == canary
    assert _occurrences(bound_engine, canary) == []
    assert _audit(bound_engine) == [("create", "ok", None), ("reveal", "ok", "sign-on")]
    with bound_engine.connect() as conn:
        stored = conn.execute(select(vault_secrets)).one()
    assert (stored.key_id, stored.alg, stored.bound) == (
        vault.status().active_key_id,
        "A256GCM.1",
        BOUND,
    )


def test_every_audit_row_names_what_acted_for_the_principal(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    ref = vault.put(
        owner_id=owner,
        kind=KIND,
        name="c",
        value=SecretStr("pw"),
        bound=BOUND,
        actor="adam",
        via="sa:ci-nightly",
    )
    vault.reveal(ref.id, purpose="tool.call", actor="adam", via="__scheduler__")
    vault.reveal(ref.id, purpose="explore", actor="adam")
    vault.delete(ref.id, actor="admin", via="sa:deploy-bot")

    with bound_engine.connect() as conn:
        rows = conn.execute(
            select(
                vault_audit.c.action, vault_audit.c.principal, vault_audit.c.via
            ).order_by(vault_audit.c.id)
        ).all()
    assert [tuple(row) for row in rows] == [
        ("create", "adam", "sa:ci-nightly"),
        ("reveal", "adam", "__scheduler__"),
        ("reveal", "adam", None),
        ("delete", "admin", "sa:deploy-bot"),
    ]


def test_editing_a_bound_field_in_the_database_fails_to_decrypt(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    ref = vault.put(
        owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"), bound=BOUND
    )
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ixora.vault_secrets "
                "SET bound = jsonb_set(bound, '{host}', '\"attacker.example.com\"')"
            )
        )

    with pytest.raises(VaultError, match="failed to decrypt"):
        vault.reveal(ref.id, purpose="sign-on")
    assert _audit(bound_engine)[-1][:2] == ("reveal", "decrypt_failed")


def test_callers_copy_of_the_bound_fields_must_match(vault: Vault, owner: UUID) -> None:
    ref = vault.put(
        owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"), bound=BOUND
    )

    # A connections row edited to point elsewhere fails, whatever the vault row says.
    with pytest.raises(VaultError):
        vault.reveal(ref.id, purpose="sign-on", bound={**BOUND, "host": "evil"})
    assert vault.reveal(ref.id, purpose="sign-on", bound=dict(BOUND)).get_secret_value()


def test_swapping_ciphertexts_between_rows_fails(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    first = vault.put(owner_id=owner, kind=KIND, name="a", value=SecretStr("pw-a"))
    second = vault.put(owner_id=owner, kind=KIND, name="b", value=SecretStr("pw-b"))
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ixora.vault_secrets s SET ciphertext = o.ciphertext "
                "FROM ixora.vault_secrets o WHERE s.id <> o.id"
            )
        )

    for ref in (first, second):
        with pytest.raises(VaultError):
            vault.reveal(ref.id, purpose="sign-on")


def test_a_truncated_ciphertext_fails_to_decrypt(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    ref = vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"))
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ixora.vault_secrets SET ciphertext = substring(ciphertext, 1, 5)"
            )
        )

    with pytest.raises(VaultError, match="failed to decrypt"):
        vault.reveal(ref.id, purpose="sign-on")
    assert _audit(bound_engine)[-1][:2] == ("reveal", "decrypt_failed")


def test_put_replaces_by_name_and_keeps_the_id(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    first = vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr("old"))
    second = vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr("new"))
    third = vault.put(
        owner_id=owner,
        kind=KIND,
        name="c",
        value=SecretStr("newer"),
        bound=BOUND,
        secret_id=first.id,
    )

    assert first.id == second.id == third.id
    assert third.bound == BOUND
    assert vault.reveal(first.id, purpose="t").get_secret_value() == "newer"
    assert [a for a, _, _ in _audit(bound_engine)] == [
        "create",
        "update",
        "update",
        "reveal",
    ]


def test_instance_scope_names_are_unique(vault: Vault, bound_engine: Engine) -> None:
    first = vault.put(owner_id=None, kind=INSTANCE_ENV, name="K1", value=SecretStr("1"))
    again = vault.put(owner_id=None, kind=INSTANCE_ENV, name="K1", value=SecretStr("2"))
    assert first.id == again.id

    with pytest.raises(IntegrityError), bound_engine.begin() as conn:
        conn.execute(
            insert(vault_secrets).values(
                id=uuid4(),
                owner_id=None,
                kind=INSTANCE_ENV,
                name="K1",
                ciphertext=b"x",
                key_id="k",
            )
        )


def test_list_is_metadata_only_and_scoped_to_the_owner(
    vault: Vault, owner: UUID
) -> None:
    vault.put(owner_id=owner, kind=KIND, name="b", value=SecretStr("pw-b"))
    vault.put(owner_id=owner, kind=KIND, name="a", value=SecretStr("pw-a"), bound=BOUND)
    vault.put(owner_id=None, kind=INSTANCE_ENV, name="K", value=SecretStr("pw-k"))

    owned = vault.list(owner_id=owner)
    assert [(s.name, s.bound) for s in owned] == [("a", BOUND), ("b", {})]
    assert all(s.created_at and s.updated_at for s in owned)
    assert [s.name for s in vault.list(owner_id=None, kind=INSTANCE_ENV)] == ["K"]
    assert vault.list(owner_id=owner, kind=INSTANCE_ENV) == []


def test_delete_and_missing_secrets_are_audited(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    ref = vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"))

    vault.delete(ref.id, actor="adam")
    with pytest.raises(SecretNotFound):
        vault.delete(ref.id)
    with pytest.raises(SecretNotFound):
        vault.reveal(ref.id, purpose="sign-on")

    assert _audit(bound_engine)[1:] == [
        ("delete", "ok", None),
        ("delete", "not_found", None),
        ("reveal", "not_found", "sign-on"),
    ]


def test_delete_joins_the_callers_transaction(
    vault: Vault, owner: UUID, bound_engine: Engine
) -> None:
    ref = vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"))

    with pytest.raises(RuntimeError), bound_engine.begin() as conn:
        vault.delete(ref.id, conn=conn)
        raise RuntimeError("caller rolls back")

    assert vault.reveal(ref.id, purpose="t").get_secret_value() == "pw"


def test_rotate_re_encrypts_under_the_active_key(
    keyring: Keyring, owner: UUID, bound_engine: Engine
) -> None:
    old = Vault(keyring, bound_engine)
    owned = old.put(
        owner_id=owner, kind=KIND, name="c", value=SecretStr("pw"), bound=BOUND
    )
    shared = old.put(owner_id=None, kind=INSTANCE_ENV, name="K", value=SecretStr("k"))
    before = {s.id: s.updated_at for s in old.list(owner_id=owner)}
    new_key = os.urandom(KEY_BYTES)
    rotating = Vault(Keyring((new_key, *keyring.keys)), bound_engine)
    old_id, new_id = keyring.active_key_id, rotating.status().active_key_id

    assert rotating.status().rows_by_key_id == {old_id: 2}
    assert rotating.rotate(actor="admin") == 2
    assert rotating.status().rows_by_key_id == {new_id: 2}
    assert rotating.rotate() == 0

    rotated = Vault(Keyring((new_key,)), bound_engine)
    assert rotated.reveal(owned.id, purpose="t").get_secret_value() == "pw"
    assert rotated.reveal(shared.id, purpose="t").get_secret_value() == "k"
    assert {s.id: s.updated_at for s in rotated.list(owner_id=owner)} == before
    rotations = [row for row in _audit(bound_engine) if row[0] == "rotate"]
    assert rotations == [("rotate", "ok", f"{old_id} -> {new_id}")] * 2


def test_rotate_is_all_or_nothing(
    keyring: Keyring, owner: UUID, bound_engine: Engine
) -> None:
    old = Vault(keyring, bound_engine)
    old.put(owner_id=owner, kind=KIND, name="a", value=SecretStr("pw-a"))
    old.put(owner_id=owner, kind=KIND, name="b", value=SecretStr("pw-b"), bound=BOUND)
    with bound_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE ixora.vault_secrets SET bound = '{\"host\": \"x\"}' WHERE name = 'b'"
            )
        )
    rotating = Vault(Keyring((os.urandom(KEY_BYTES), *keyring.keys)), bound_engine)

    with pytest.raises(VaultError, match="Nothing was re-encrypted"):
        rotating.rotate()

    assert rotating.status().rows_by_key_id == {keyring.active_key_id: 2}
    assert _audit(bound_engine)[-1][:2] == ("rotate", "decrypt_failed")


def test_boot_check_generates_a_key_only_for_an_empty_vault(
    bound_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path = tmp_path / "ixora-vault.key"
    monkeypatch.setenv("IXORA_VAULT_KEY_FILE", str(key_path))
    monkeypatch.setattr(boot, "_vault", None)

    boot.check_vault_on_boot()
    assert key_path.exists()
    boot.get_vault().put(
        owner_id=None, kind=INSTANCE_ENV, name="K", value=SecretStr("v")
    )

    key_path.unlink()
    with pytest.raises(VaultUnavailable, match="never generates a key"):
        boot.check_vault_on_boot()
    assert not key_path.exists()

    create_key_file(key_path)  # a different key
    with pytest.raises(VaultUnavailable, match="does not contain"):
        boot.check_vault_on_boot()


def test_instance_secrets_are_exported_at_boot(
    vault: Vault, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(boot, "_vault", vault)
    monkeypatch.delenv("M2_TEST_API_KEY", raising=False)
    monkeypatch.setenv("M2_TEST_SET_KEY", "from-env")
    vault.put(
        owner_id=None, kind=INSTANCE_ENV, name="M2_TEST_API_KEY", value=SecretStr("a")
    )
    vault.put(
        owner_id=None, kind=INSTANCE_ENV, name="M2_TEST_SET_KEY", value=SecretStr("b")
    )

    assert inject_instance_secrets() == ["M2_TEST_API_KEY"]
    assert os.environ["M2_TEST_API_KEY"] == "a"
    assert os.environ["M2_TEST_SET_KEY"] == "from-env"
    assert ("reveal", "ok", "boot: export as environment variable") in _audit(
        bound_engine
    )


def test_export_upgrades_an_older_audit_table_first(
    vault: Vault, bound_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export runs before the boot migration and writes an audit row, so a
    database from before ``vault_audit.via`` must not crash the boot."""
    monkeypatch.setattr(boot, "_vault", vault)
    monkeypatch.delenv("M2_TEST_OLD_KEY", raising=False)
    vault.put(
        owner_id=None, kind=INSTANCE_ENV, name="M2_TEST_OLD_KEY", value=SecretStr("a")
    )
    with bound_engine.begin() as conn:
        conn.execute(text("ALTER TABLE ixora.vault_audit DROP COLUMN via"))
        conn.execute(text("DELETE FROM ixora.schema_version"))  # an older build's
    try:
        assert inject_instance_secrets() == ["M2_TEST_OLD_KEY"]
    finally:
        ensure_ixora_tables(bound_engine)  # never leave the shared schema short
    assert ("reveal", "ok", "boot: export as environment variable") in _audit(
        bound_engine
    )


def test_an_updated_value_stops_being_masked(vault: Vault, owner: UUID) -> None:
    """Each update registered one more value for good (F19)."""
    from vault import redact

    old, new = f"old-{uuid4().hex}", f"new-{uuid4().hex}"
    vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr(old))
    vault.put(owner_id=owner, kind=KIND, name="c", value=SecretStr(new))

    assert redact.redact(old) == old
    assert redact.redact(new) == redact.MASK
