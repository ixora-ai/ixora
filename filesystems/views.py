"""How an agent's file systems and the shared stores are shown.

``RuntimeView.filesystem`` (``GET /agents/{id}/runtime``, which
``ixora agents get --json`` prints under ``runtime``) and the ``/file-stores``
routes use these. The agents attached to a shared store are the stored agents
the caller may see, from the version of each that runs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from filesystems.attach import namespace
from filesystems.stores import FileStore


class AttachedAgent(BaseModel):
    id: str
    access: Literal["read", "read_write"]


class StoreView(BaseModel):
    scope: Literal["agent", "user", "shared"]
    name: str | None = Field(description="The shared store's name.")
    namespace: str = Field(
        description="agno's namespace; `{user_id}` is filled per run for a user store."
    )
    access: Literal["read", "read_write"]
    owner: str | None = Field(
        default=None, description="A shared store's owner (its first agent's owner)."
    )
    private: bool | None = Field(
        default=None, description="A shared store: only its owner's agents attach it."
    )
    agents: list[AttachedAgent] | None = Field(
        default=None,
        description=(
            "A shared store: the agents you can see that attach it. Null in "
            "`GET /agents:runtime`."
        ),
    )


class FileSystemView(BaseModel):
    company: Literal["none", "read", "read_write"]
    store: StoreView | None


class FileStoreView(BaseModel):
    """``/file-stores``: a shared store."""

    name: str
    namespace: str
    owner: str | None
    private: bool
    agents: list[AttachedAgent]
    created_at: datetime
    updated_at: datetime


def marker_of(config: Mapping[str, Any]) -> dict[str, Any]:
    """A stored config's ``dependencies.filesystem``, or ``{}``."""
    dependencies = config.get("dependencies")
    marker = dependencies.get("filesystem") if isinstance(dependencies, dict) else None
    return marker if isinstance(marker, dict) else {}


def attachments(
    configs: Iterable[tuple[str, Mapping[str, Any]]],
) -> dict[str, list[AttachedAgent]]:
    """The agents of ``(agent id, config)`` that attach each shared store, by name."""
    found: dict[str, list[AttachedAgent]] = {}
    for agent_id, config in configs:
        store = marker_of(config).get("store")
        if isinstance(store, dict) and store.get("scope") == "shared":
            found.setdefault(str(store.get("name")), []).append(
                AttachedAgent(id=agent_id, access=store.get("access", "read_write"))
            )
    return found


def filesystem_view(
    agent_id: str,
    config: Mapping[str, Any] | None,
    stores: Mapping[str, FileStore],
    attached: Mapping[str, list[AttachedAgent]] | None,
) -> FileSystemView:
    """An agent's ``filesystem``; a code-defined agent (``config`` None) has
    none. ``attached`` None leaves out who else attaches its shared store."""
    marker = marker_of(config or {})
    store = marker.get("store")
    view: StoreView | None = None
    if isinstance(store, dict):
        scope, name = store["scope"], store.get("name")
        shared = stores.get(name) if scope == "shared" and name else None
        view = StoreView(
            scope=scope,
            name=name,
            namespace=namespace(scope, agent_id, name),
            access=store.get("access", "read_write"),
            **(
                {
                    "owner": None if shared is None else shared.owner,
                    "private": False if shared is None else shared.private,
                    "agents": None
                    if attached is None
                    else list(attached.get(str(name), [])),
                }
                if scope == "shared"
                else {}
            ),
        )
    return FileSystemView(company=marker.get("company", "none"), store=view)


def store_view(
    store: FileStore, attached: Mapping[str, list[AttachedAgent]]
) -> FileStoreView:
    return FileStoreView(
        name=store.name,
        namespace=namespace("shared", "", store.name),
        owner=store.owner,
        private=store.private,
        agents=list(attached.get(store.name, [])),
        created_at=store.created_at,
        updated_at=store.updated_at,
    )
