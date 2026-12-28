"""Shared file stores: who owns a shared name, and whether it is private.

A manifest's ``filesystem.store`` with ``scope: shared`` names a store that
every agent attaching the same name reaches (agno namespace
``shared/<name>``). The files are agno's; the ``ixora.file_stores`` row
(:data:`db.tables.file_stores`) holds the rest:

- **Owner.** The first apply of an agent with the name records that agent's
  owner (agno's ``components.user_id``) as the store's owner. A diff records
  nothing.
- **Private.** A store is open: any agent may attach it. Its owner or an admin
  makes it private (``PUT /file-stores/{name}``), and then only the owner's
  agents attach it. Apply refuses another owner's agent, and the load hook
  leaves the store off another owner's agent that was applied before
  (``app._agent_load``), so a change takes effect on the next run.

**The notes store.** ``notes`` (:data:`filesystems.attach.NOTES_STORE`) is the
store a manifest agent attaches by default. The instance owns it: boot creates
it with no owner and open (:func:`ensure_reserved`, from
``db.migrate.migrate_databases``), an apply never records an owner for it, and
nobody, an admin included, makes it private (403 ``file_store_reserved``).

Reading a store's files through agno's ``/filesystem`` routes follows agent
read access, private or not: whoever may read an agent that holds the store may
run it, and the agent reads the files for them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from db import listing
from db.engine import get_engine
from db.tables import file_stores
from filesystems.attach import NOTES_STORE

# Stores the instance owns: open to every agent, owned by no one.
RESERVED = frozenset({NOTES_STORE})


@dataclass(frozen=True)
class FileStore:
    name: str
    owner: str | None
    private: bool
    created_at: datetime
    updated_at: datetime


class StorePrivate(PermissionError):
    """A private store, attached by an agent of another owner (403 ``file_store_private``)."""


class StoreNotFound(LookupError):
    """No agent was ever applied with the name (404 ``file_store_not_found``)."""


class StoreReserved(PermissionError):
    """A store the instance owns; nobody changes it (403 ``file_store_reserved``)."""


class NotStoreOwner(PermissionError):
    """Only the store's owner or an admin changes it (403 ``not_file_store_owner``)."""


def _row(row: object) -> FileStore:
    return FileStore(
        name=row.name,  # type: ignore[attr-defined]
        owner=row.owner,  # type: ignore[attr-defined]
        private=row.private,  # type: ignore[attr-defined]
        created_at=row.created_at,  # type: ignore[attr-defined]
        updated_at=row.updated_at,  # type: ignore[attr-defined]
    )


def get(name: str) -> FileStore | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            select(file_stores).where(file_stores.c.name == name)
        ).one_or_none()
    return None if row is None else _row(row)


def list_stores() -> list[FileStore]:
    with get_engine().connect() as conn:
        rows = conn.execute(select(file_stores).order_by(file_stores.c.name)).all()
    return [_row(row) for row in rows]


def _refuse_private(store: FileStore, agent_id: str, agent_owner: str | None) -> None:
    if store.private and agent_owner != store.owner:
        raise StorePrivate(
            f"The file store {store.name!r} is private to {store.owner or 'no owner'}; "
            f"{agent_id} belongs to {agent_owner or 'no owner'}. Its owner or an "
            f"admin can make it public with `ixora filesystems public {store.name}`."
        )


def check_attach(name: str, agent_id: str, agent_owner: str | None) -> None:
    """Refuse ``agent_id`` (owned by ``agent_owner``) attaching ``name`` when
    the store is private to another owner. A name nobody claimed is open."""
    store = listing.once(("store", name), lambda: get(name))
    if store is not None:
        _refuse_private(store, agent_id, agent_owner)


def claim(name: str, agent_id: str, agent_owner: str | None) -> FileStore:
    """The store ``name``, recorded with ``agent_owner`` as its owner when it is
    new; refused like :func:`check_attach` when it is private to another."""
    with get_engine().begin() as conn:
        conn.execute(
            insert(file_stores)
            .values(name=name, owner=None if name in RESERVED else agent_owner)
            .on_conflict_do_nothing(index_elements=[file_stores.c.name])
        )
        row = conn.execute(select(file_stores).where(file_stores.c.name == name)).one()
    store = _row(row)
    _refuse_private(store, agent_id, agent_owner)
    return store


def set_private(name: str, private: bool, scoped_user_id: str | None) -> FileStore:
    """Make ``name`` private or open. ``scoped_user_id`` is agno's
    ``get_scoped_user_id``: ``None`` for an admin, who may change any store;
    anyone else must own it."""
    if name in RESERVED:
        raise StoreReserved(
            f"The file store {name!r} belongs to the instance: it stays open to "
            "every agent and has no owner. Attach another shared store to keep "
            "files private."
        )
    store = get(name)
    if store is None:
        raise StoreNotFound(f"No agent has been applied with the file store {name!r}.")
    if scoped_user_id is not None and scoped_user_id != store.owner:
        raise NotStoreOwner(
            f"The file store {name!r} is owned by {store.owner or 'no one'}: only "
            "its owner or an admin may change it."
        )
    with get_engine().begin() as conn:
        row = conn.execute(
            update(file_stores)
            .where(file_stores.c.name == name)
            .values(private=private)
            .returning(*file_stores.c)
        ).one()
    return _row(row)


def ensure_reserved() -> None:
    """Create the stores the instance owns, with no owner and open (boot)."""
    with get_engine().begin() as conn:
        for name in sorted(RESERVED):
            conn.execute(
                insert(file_stores)
                .values(name=name, owner=None, private=False)
                .on_conflict_do_update(
                    index_elements=[file_stores.c.name],
                    set_={"owner": None, "private": False},
                )
            )
