"""Learning namespaces: the instance base, an agent's own namespace, and the
reads of an agent whose ``learning`` is ``true`` (both namespaces).

Each agent's learnings live in a namespace of agno's learning stores:

- ``shared`` (:data:`SHARED_NAMESPACE`) is the instance base. The built-in
  agents, the code team and every agent with ``learning: shared`` save there
  and read only there, and ``ixora learnings promote`` copies into it.
- ``agent:<id>`` (:func:`agent_namespace`) is an agent's own namespace, with
  each ``_`` of the id written as ``.``. agno joins namespace, entity type and
  entity id with ``_`` in an entity row's id (``build_learning_id``), so two
  agents whose ids differ only by where a ``_`` falls would otherwise write
  the same row; an id with ``.`` is refused for ``true`` and ``isolated`` at
  apply (``app.manifest.compile``), so the mapping is one to one.

An agent with ``learning: true`` (stored mode ``own``) saves to its own
namespace and reads its own and the base. agno's stores read exactly one
namespace, so two pieces read the second one:

- :class:`TwoNamespaceLearnedKnowledgeStore` overrides ``search`` and
  ``asearch``, which every learned-knowledge read goes through (the
  ``search_learnings`` tool, recall and the run context, sync and async).
- :class:`TwoNamespaceEntityDb` wraps the database the entity-memory store
  reads through (``get_learning``, ``get_learnings``, ``search_learnings``).
  A write lands in the agent's own namespace, so a change to a base entity
  makes the agent a copy of it; the base row is never changed or deleted.

Both merge with :func:`interleave`: own 1, base 1, own 2, base 2, …, without a
base entry the agent has its own entry for (the same title, or the same
entity type and id). Listing the agent's own entries first would hide the base
from an agent with five or more of its own, because a search returns five.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any

from agno.learn.stores import LearnedKnowledgeStore

SHARED_NAMESPACE = "shared"
AGENT_NAMESPACE_PREFIX = "agent:"


def agent_namespace(agent_id: str) -> str:
    """The own namespace of agent ``agent_id``: ``agent:`` and the id with
    each ``_`` written as ``.`` (``x_person`` gives ``agent:x.person``)."""
    return AGENT_NAMESPACE_PREFIX + agent_id.replace("_", ".")


def interleave(
    own: list[Any], base: list[Any], limit: int | None, key: Callable[[Any], Hashable]
) -> list[Any]:
    """``own`` and ``base`` taken in turn, own first at each rank, without a
    base entry whose ``key`` an own entry has; at most ``limit`` entries."""
    seen = {key(entry) for entry in own}
    base = [entry for entry in base if key(entry) not in seen]
    merged: list[Any] = []
    for i in range(max(len(own), len(base))):
        merged += own[i : i + 1] + base[i : i + 1]
    return merged[:limit] if limit else merged


def _title(learning: Any) -> str:
    return (getattr(learning, "title", "") or "").strip().lower()


def _entity(row: Any) -> tuple[Any, Any]:
    return (row.get("entity_type"), row.get("entity_id"))


@dataclass
class TwoNamespaceLearnedKnowledgeStore(LearnedKnowledgeStore):
    """agno's learned-knowledge store, whose search of its own namespace also
    searches :data:`SHARED_NAMESPACE` and interleaves the two. A save goes to
    the store's own namespace."""

    def _reads_base(self, namespace: str) -> bool:
        return namespace == self.config.namespace

    def search(
        self,
        query: str,
        user_id: str | None = None,
        namespace: str | None = None,
        limit: int = 5,
    ) -> list[Any]:
        namespace = namespace or self.config.namespace
        own = super().search(query, user_id=user_id, namespace=namespace, limit=limit)
        if not self._reads_base(namespace):
            return own
        base = super().search(
            query, user_id=user_id, namespace=SHARED_NAMESPACE, limit=limit
        )
        return interleave(own, base, limit, _title)

    async def asearch(
        self,
        query: str,
        user_id: str | None = None,
        namespace: str | None = None,
        limit: int = 5,
    ) -> list[Any]:
        namespace = namespace or self.config.namespace
        own = await super().asearch(
            query, user_id=user_id, namespace=namespace, limit=limit
        )
        if not self._reads_base(namespace):
            return own
        base = await super().asearch(
            query, user_id=user_id, namespace=SHARED_NAMESPACE, limit=limit
        )
        return interleave(own, base, limit, _title)


class TwoNamespaceEntityDb:
    """The database an entity-memory store of namespace ``own`` reads through:
    a read of ``own`` also reads :data:`SHARED_NAMESPACE`. Every other call
    goes to ``db`` (ixora's masking ``PostgresDb``, which is synchronous, so
    agno's async store paths call it directly too).

    A save of a base entity is written under ``own`` with ``content.namespace``
    set to match. A delete reaches only a row of ``own``: agno deletes the row
    it read when an entity changes type, and that row may be a base row.
    """

    def __init__(self, db: Any, own: str) -> None:
        self._db = db
        self._own = own
        self._own_ids = f"entity_{own}_"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._db, name)

    def get_learning(self, *args: Any, **kwargs: Any) -> Any:
        row = self._db.get_learning(*args, **kwargs)
        if row is None and kwargs.get("namespace") == self._own:
            row = self._db.get_learning(
                *args, **{**kwargs, "namespace": SHARED_NAMESPACE}
            )
        return row

    def get_learnings(self, *args: Any, **kwargs: Any) -> list[Any]:
        return self._both("get_learnings", args, kwargs)

    def search_learnings(self, *args: Any, **kwargs: Any) -> list[Any]:
        return self._both("search_learnings", args, kwargs)

    def _both(
        self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> list[Any]:
        read = getattr(self._db, method)
        own = list(read(*args, **kwargs) or [])
        if kwargs.get("namespace") != self._own:
            return own
        base = list(read(*args, **{**kwargs, "namespace": SHARED_NAMESPACE}) or [])
        return interleave(own, base, kwargs.get("limit"), _entity)

    def upsert_learning(self, *args: Any, **kwargs: Any) -> Any:
        content = kwargs.get("content")
        namespace = kwargs.get("namespace")
        if isinstance(content, dict) and namespace and "namespace" in content:
            kwargs = {**kwargs, "content": {**content, "namespace": namespace}}
        return self._db.upsert_learning(*args, **kwargs)

    def delete_learning(self, id: str) -> bool:  # noqa: A002 — agno's name
        if not id.startswith(self._own_ids):
            return False
        return bool(self._db.delete_learning(id=id))
