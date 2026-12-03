"""The vault: secrets encrypted with AES-256-GCM in ``ixora.vault_secrets``.

Each value is sealed under the keyring's active key with associated data that
binds the ciphertext to its row — id, owner, kind, name — and to ``bound``, the
fields that decide where the secret is sent (host, port, user, and
tls_fingerprint for a connection password). A database write that moves a
ciphertext to another row, or redirects a bound field, makes it fail to decrypt.

Every create, update, reveal, delete, and rotation writes one ``vault_audit``
row: the person who acted (``principal``) and what acted for them (``via``:
``sa:<name>`` for a service account, ``__scheduler__`` for a scheduled run).
Plaintext leaves this module only as a ``SecretStr``, and every value the
vault handles is masked out of the process's logs (:mod:`vault.redact`).
"""

from __future__ import annotations

import builtins
import json
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import ColumnElement, delete, event, func, insert, select, update
from sqlalchemy.engine import Connection, Engine

from db.engine import get_engine
from db.tables import vault_audit, vault_secrets
from vault import redact
from vault.errors import SecretLimitReached, SecretNotFound, VaultError
from vault.keyring import ALG, Keyring

# Every stored value is masked in every log line, so one person's secrets
# (connection passwords, toolkit header values) are bounded. The instance's
# (no owner) are admins'.
OWNER_SECRETS = 256


@dataclass(frozen=True)
class SecretRef:
    """A stored secret's metadata — never its value."""

    id: UUID
    owner_id: UUID | None
    kind: str
    name: str
    bound: dict[str, Any]
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class VaultStatus:
    active_key_id: str
    key_ids: list[str]
    rows_by_key_id: dict[str, int]
    secrets: int


def associated_data(
    *,
    secret_id: UUID,
    owner_id: UUID | None,
    kind: str,
    name: str,
    bound: Mapping[str, Any],
) -> bytes:
    """The AES-GCM associated data of one secret: canonical JSON of its identity."""
    return json.dumps(
        {
            "v": 1,
            "id": str(secret_id),
            "owner": None if owner_id is None else str(owner_id),
            "kind": kind,
            "name": name,
            "bound": dict(bound),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


def rows_by_key_id(conn: Connection) -> dict[str, int]:
    """How many stored secrets each key id encrypts."""
    rows = conn.execute(
        select(vault_secrets.c.key_id, func.count()).group_by(vault_secrets.c.key_id)
    )
    return {key: count for key, count in rows}


def _after_commit(conn: Connection, done: Callable[[], None]) -> None:
    """Run ``done`` once ``conn``'s transaction commits, never if it rolls back."""

    def committed(_: Connection) -> None:
        event.remove(conn, "rollback", rolled_back)
        done()

    def rolled_back(_: Connection) -> None:
        event.remove(conn, "commit", committed)

    event.listen(conn, "commit", committed, once=True)
    event.listen(conn, "rollback", rolled_back, once=True)


@contextmanager
def _transaction(engine: Engine, conn: Connection | None) -> Iterator[Connection]:
    """The caller's connection (and its transaction), else a new transaction."""
    if conn is not None:
        yield conn
        return
    with engine.begin() as tx:
        yield tx


def _owned_by(owner_id: UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return vault_secrets.c.owner_id.is_(None)
    return vault_secrets.c.owner_id == owner_id


def _audit(
    conn: Connection,
    secret_id: UUID | None,
    action: str,
    *,
    outcome: str,
    principal: str | None = None,
    via: str | None = None,
    agent_id: str | None = None,
    run_id: str | None = None,
    purpose: str | None = None,
) -> None:
    conn.execute(
        insert(vault_audit).values(
            secret_id=secret_id,
            action=action,
            principal=principal,
            via=via,
            agent_id=agent_id,
            run_id=run_id,
            purpose=purpose,
            outcome=outcome,
        )
    )


class Vault:
    """Store, reveal, and rotate secrets; ``vault.get_vault()`` returns the
    process instance built from ``IXORA_VAULT_KEY_FILE``."""

    def __init__(self, keyring: Keyring, engine: Engine | None = None) -> None:
        self._keyring = keyring
        self._engine = engine or get_engine()

    def put(
        self,
        *,
        owner_id: UUID | None,
        kind: str,
        name: str,
        value: SecretStr,
        bound: Mapping[str, Any] | None = None,
        secret_id: UUID | None = None,
        actor: str | None = None,
        via: str | None = None,
        conn: Connection | None = None,
    ) -> SecretRef:
        """Store ``value``: insert, or replace the secret with ``secret_id`` —
        without one, the secret with the same (owner, kind, name) — keeping its id.

        ``bound`` holds the fields that decide where the value is sent; they are
        sealed into the ciphertext, so changing one means storing the value
        again. ``conn`` runs the write inside the caller's transaction.

        Raises :class:`SecretLimitReached` for a new secret of an owner who holds
        :data:`OWNER_SECRETS` already. The value is masked in the logs once it is
        committed: a write the caller rolls back leaves nothing registered.
        """
        bound_ = dict(bound or {})
        plaintext = value.get_secret_value()
        match = (
            vault_secrets.c.id == secret_id
            if secret_id is not None
            else _owned_by(owner_id)
            & (vault_secrets.c.kind == kind)
            & (vault_secrets.c.name == name)
        )
        with _transaction(self._engine, conn) as tx:
            existing = tx.execute(
                select(vault_secrets.c.id).where(match).with_for_update()
            ).scalar_one_or_none()
            row_id = existing or secret_id or uuid4()
            if existing is None and owner_id is not None:
                held = tx.execute(
                    select(func.count()).where(vault_secrets.c.owner_id == owner_id)
                ).scalar_one()
                if held >= OWNER_SECRETS:
                    raise SecretLimitReached(
                        f"You have {held} stored secrets, the most one person may "
                        "keep: remove a connection or a toolkit first"
                    )
            aad = associated_data(
                secret_id=row_id, owner_id=owner_id, kind=kind, name=name, bound=bound_
            )
            sealed, key_id = self._keyring.seal(plaintext.encode(), aad)
            values = {
                "owner_id": owner_id,
                "kind": kind,
                "name": name,
                "bound": bound_,
                "ciphertext": sealed,
                "key_id": key_id,
                "alg": ALG,
            }
            stmt = (
                insert(vault_secrets).values(id=row_id, **values)
                if existing is None
                else update(vault_secrets)
                .where(vault_secrets.c.id == row_id)
                .values(**values)
            )
            created_at, updated_at = tx.execute(
                stmt.returning(vault_secrets.c.created_at, vault_secrets.c.updated_at)
            ).one()
            _audit(
                tx,
                row_id,
                "create" if existing is None else "update",
                principal=actor,
                via=via,
                outcome="ok",
            )

        def committed() -> None:
            if existing is not None:
                # The old value (and the Basic value registered with it) is gone.
                redact.forget(row_id)
            # A secret with no owner is the instance's (only admins write one).
            redact.register(plaintext, owner=row_id, instance=owner_id is None)

        if conn is None:
            committed()
        else:
            _after_commit(conn, committed)
        return SecretRef(row_id, owner_id, kind, name, bound_, created_at, updated_at)

    def reveal(
        self,
        secret_id: UUID,
        *,
        purpose: str,
        actor: str | None = None,
        via: str | None = None,
        agent_id: str | None = None,
        run_id: str | None = None,
        bound: Mapping[str, Any] | None = None,
        instance: bool = False,
    ) -> SecretStr:
        """Decrypt one secret and record why.

        ``bound`` is the caller's own copy of the fields the value was bound to
        (for a connection password: host, port, user, and tls_fingerprint from
        its connection row). Given, it replaces the stored copy in the
        associated data, so an edit to either copy makes decryption fail.
        ``instance`` marks a value the instance owns though a person's row holds
        it (an instance toolkit's header), as a row with no owner is: a long one
        masks stored data too (:mod:`vault.redact`).
        """
        plaintext: bytes | None = None
        with self._engine.begin() as tx:
            row = tx.execute(
                select(vault_secrets).where(vault_secrets.c.id == secret_id)
            ).one_or_none()
            if row is not None:
                aad = associated_data(
                    secret_id=row.id,
                    owner_id=row.owner_id,
                    kind=row.kind,
                    name=row.name,
                    bound=row.bound if bound is None else bound,
                )
                try:
                    plaintext = self._keyring.open(row.ciphertext, row.key_id, aad)
                except VaultError:
                    plaintext = None
            _audit(
                tx,
                secret_id,
                "reveal",
                principal=actor,
                via=via,
                agent_id=agent_id,
                run_id=run_id,
                purpose=purpose,
                outcome=(
                    "not_found"
                    if row is None
                    else "ok"
                    if plaintext is not None
                    else "decrypt_failed"
                ),
            )
        if row is None:
            raise SecretNotFound(f"Secret {secret_id} not found")
        if plaintext is None:
            raise VaultError(
                f"Secret {secret_id} failed to decrypt: its row or bound fields "
                "were changed outside ixora, or it was sealed with another key"
            )
        value = plaintext.decode()
        redact.register(
            value, owner=secret_id, instance=instance or row.owner_id is None
        )
        return SecretStr(value)

    def delete(
        self,
        secret_id: UUID,
        *,
        actor: str | None = None,
        via: str | None = None,
        conn: Connection | None = None,
    ) -> None:
        """Delete one secret; raises :class:`SecretNotFound` when there is none."""
        with _transaction(self._engine, conn) as tx:
            deleted = tx.execute(
                delete(vault_secrets).where(vault_secrets.c.id == secret_id)
            ).rowcount
            _audit(
                tx,
                secret_id,
                "delete",
                principal=actor,
                via=via,
                outcome="ok" if deleted else "not_found",
            )
        if not deleted:
            raise SecretNotFound(f"Secret {secret_id} not found")
        redact.forget(secret_id)

    def rotate(self, *, actor: str | None = None, via: str | None = None) -> int:
        """Re-encrypt under the active key every secret sealed with another key.

        All or nothing: a secret that fails to decrypt stops the rotation and
        nothing is re-encrypted. Returns the number of secrets re-encrypted.
        """
        active = self._keyring.active_key_id
        current: UUID | None = None
        try:
            with self._engine.begin() as tx:
                rows = tx.execute(
                    select(vault_secrets)
                    .where(vault_secrets.c.key_id != active)
                    .with_for_update()
                ).all()
                for row in rows:
                    current = row.id
                    aad = associated_data(
                        secret_id=row.id,
                        owner_id=row.owner_id,
                        kind=row.kind,
                        name=row.name,
                        bound=row.bound,
                    )
                    plaintext = self._keyring.open(row.ciphertext, row.key_id, aad)
                    sealed, key_id = self._keyring.seal(plaintext, aad)
                    tx.execute(
                        update(vault_secrets)
                        .where(vault_secrets.c.id == row.id)
                        # The value did not change: keep updated_at as it was.
                        .values(
                            ciphertext=sealed,
                            key_id=key_id,
                            alg=ALG,
                            updated_at=vault_secrets.c.updated_at,
                        )
                    )
                    _audit(
                        tx,
                        row.id,
                        "rotate",
                        principal=actor,
                        via=via,
                        purpose=f"{row.key_id} -> {key_id}",
                        outcome="ok",
                    )
        except VaultError:
            with self._engine.begin() as tx:
                _audit(
                    tx,
                    current,
                    "rotate",
                    principal=actor,
                    via=via,
                    outcome="decrypt_failed",
                )
            raise VaultError(
                f"Rotation stopped: secret {current} failed to decrypt. Nothing was "
                "re-encrypted."
            ) from None
        return len(rows)

    def status(self) -> VaultStatus:
        with self._engine.connect() as conn:
            counts = rows_by_key_id(conn)
        return VaultStatus(
            active_key_id=self._keyring.active_key_id,
            key_ids=self._keyring.key_ids,
            rows_by_key_id=counts,
            secrets=sum(counts.values()),
        )

    def list(
        self, *, owner_id: UUID | None, kind: str | None = None
    ) -> builtins.list[SecretRef]:
        """Metadata of the secrets ``owner_id`` holds (``None``: instance scope)."""
        query = (
            select(
                vault_secrets.c.id,
                vault_secrets.c.owner_id,
                vault_secrets.c.kind,
                vault_secrets.c.name,
                vault_secrets.c.bound,
                vault_secrets.c.created_at,
                vault_secrets.c.updated_at,
            )
            .where(_owned_by(owner_id))
            .order_by(vault_secrets.c.kind, vault_secrets.c.name)
        )
        if kind is not None:
            query = query.where(vault_secrets.c.kind == kind)
        with self._engine.connect() as conn:
            return [SecretRef(*row) for row in conn.execute(query)]
