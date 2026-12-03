"""Knowledge bases people create (``/knowledge-bases``), beside the built-in ones.

A knowledge base created through the API is a row of ``ixora.knowledge_bases``
and a live agno ``Knowledge``: a PgVector table ``kb_<hex>`` with its
``<table>_contents`` table, searched with the embedder chosen at create
(default ``IXORA_EMBEDDING_MODEL``). Its slug (``id``, from the name at
create) is agno's name for it: agents name it by that in their stored config,
and it never changes, so a rename (``update``) touches only the display name.
A manifest's ``knowledge:`` takes the display name or the slug
(:func:`resolve_name`).

Knowledge bases are shared. Anyone signed in creates one, and every person and
every agent sees, uploads to, searches and uses every one: a custom knowledge
base reads every row whoever uploaded it (:class:`SharedKnowledge`), while
agno keeps a row's changes to its uploader or an admin. Uploads go through
agno's ``/knowledge/*`` routes and :mod:`knowledge.guard`, as for the
built-in ones. Anyone may change or remove one; the CLI confirms first and
names the agents that use it.

Registration: at boot, :func:`custom_knowledge` loads every row once, and the
registry (``registry.create_registry``) and the manifest check list them with
the built-in ones (``registry.databases.knowledge_entries``), so AgentOS serves
them on its knowledge routes. After a create, :func:`register` appends the new
one to AgentOS's knowledge list in place (agno's knowledge routes and the URL
guard hold that list object) and adds it to agno's registry: no restart. A
remove takes it out of both, drops both tables, and closes its engine.

``set_embedder`` re-embeds every chunk of the vector table with the new
embedder (agno's contents table holds no text, so the chunks are the source),
in one transaction after every new vector is computed: a failure leaves the
old vectors. Uploads to that knowledge base wait for it.

The built-in knowledge bases (security, user documents, learned knowledge)
are code, built at import before the schema sync: they are listed with their
embedder, and refused for update, set-embedder and remove
(``knowledge_base_builtin``).
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from agno.db.base import BaseDb
from agno.knowledge import Knowledge
from agno.os.utils import _generate_knowledge_id
from agno.vectordb.pgvector import PgVector
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.engine import Connection

from agents.base import EMBEDDER_MODEL, get_embedder, probe_dimensions
from agents.config import EMBEDDING_MODEL
from auth.principals import Principal
from db.engine import get_engine
from db.tables import knowledge_bases, knowledge_embedders, principals
from knowledge.factory import create_knowledge

logger = logging.getLogger(__name__)

# Limits (F20): knowledge bases per instance and per person, and the lengths of
# a name and a description.
MAX_KNOWLEDGE_BASES = 50
MAX_PER_PERSON = 10
MAX_NAME = 64
MAX_DESCRIPTION = 500
_SLUG_MAX = 48
# PgVector's default schema, where ``create_knowledge`` puts a vector table.
_VECTOR_SCHEMA = "ai"

# The built-in knowledge bases' ids, by vector table (their pack component ids).
BUILTIN_IDS: dict[str, str] = {
    "ibmi_learned_knowledge": "ibmi-knowledge",
    "security_knowledge": "security-knowledge",
    "user_knowledge": "user-knowledge",
}


class KnowledgeBaseError(Exception):
    """A refusal of a knowledge base request."""


class InvalidKnowledgeBase(KnowledgeBaseError):
    pass


class KnowledgeBaseNotFound(KnowledgeBaseError):
    def __init__(self, ref: str) -> None:
        super().__init__(
            f"No knowledge base {ref!r}. List them with: ixora knowledge bases"
        )


class KnowledgeBaseBuiltin(KnowledgeBaseError):
    def __init__(self, ref: str, action: str) -> None:
        super().__init__(
            f"{ref!r} is a built-in knowledge base: it cannot be {action}. Its "
            "embedder is the instance default (IXORA_EMBEDDING_MODEL)."
        )


class KnowledgeBaseNameTaken(KnowledgeBaseError):
    pass


class KnowledgeBaseLimit(KnowledgeBaseError):
    pass


class KnowledgeBaseBusy(KnowledgeBaseError):
    def __init__(self, ref: str) -> None:
        super().__init__(
            f"Knowledge base {ref!r} is being changed by another request; try again."
        )


class InvalidEmbedder(KnowledgeBaseError):
    pass


class EmbedderUnreachable(KnowledgeBaseError):
    pass


class SharedKnowledge(Knowledge):
    """A knowledge base every person reads in full: its search and its content
    listing ignore the caller's ``user_id`` (agno's user isolation), so an
    agent finds every person's uploads. A row's lookup by id, patch and
    delete stay scoped, so only its uploader or an admin changes it."""

    def search(
        self,
        query: str,
        max_results: int | None = None,
        filters: Any = None,
        search_type: str | None = None,
        user_id: str | None = None,
        run_response: Any = None,
    ) -> Any:
        return super().search(
            query, max_results, filters, search_type, None, run_response
        )

    async def asearch(
        self,
        query: str,
        max_results: int | None = None,
        filters: Any = None,
        search_type: str | None = None,
        user_id: str | None = None,
        run_response: Any = None,
    ) -> Any:
        return await super().asearch(
            query, max_results, filters, search_type, None, run_response
        )

    def get_content(
        self,
        limit: int | None = None,
        page: int | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
        user_id: str | None = None,
    ) -> Any:
        return super().get_content(limit, page, sort_by, sort_order, None)

    async def aget_content(
        self,
        limit: int | None = None,
        page: int | None = None,
        sort_by: str | None = None,
        sort_order: str | None = None,
        user_id: str | None = None,
    ) -> Any:
        return await super().aget_content(limit, page, sort_by, sort_order, None)


@dataclass
class KnowledgeBase:
    """A knowledge base as the API shows it."""

    id: str
    name: str
    description: str
    embedder: str | None
    dimensions: int | None
    table_name: str
    builtin: bool
    # agno's id for it: the ``knowledge_id`` of its ``/knowledge/*`` routes.
    knowledge_id: str | None
    created_by: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    # False when its embedder could not be built at boot.
    available: bool = True
    documents: int | None = None
    agents: list[str] = field(default_factory=list)


# -- live state ---------------------------------------------------------------

_lock = threading.RLock()
_custom: dict[str, Knowledge] = {}
# Each created knowledge base's display name, by id.
_display: dict[str, str] = {}
_unavailable: dict[str, str] = {}
_loaded = False
_agent_os: Any = None
_busy: dict[str, threading.Lock] = {}


def custom_knowledge() -> list[Knowledge]:
    """The live custom knowledge bases, loaded from the database once per
    process. One that cannot be built (its embedder's provider or package is
    gone) is left out with a warning, and listed as unavailable."""
    global _loaded
    with _lock:
        if not _loaded:
            with get_engine().connect() as conn:
                rows = conn.execute(
                    select(knowledge_bases).order_by(knowledge_bases.c.created_at)
                ).all()
            for row in rows:
                _display[row.id] = row.name
                try:
                    _custom[row.id] = _build(
                        row.id,
                        row.table_name,
                        row.description,
                        row.embedder,
                        row.dimensions,
                    )
                except Exception as exc:
                    _unavailable[row.id] = str(exc)
                    logger.warning(
                        "Knowledge base %r is unavailable: its embedder %r could "
                        "not be built (%s). Fix the provider and restart, or "
                        "change its embedder: ixora knowledge set-embedder %s",
                        row.id,
                        row.embedder,
                        exc,
                        row.id,
                    )
            _loaded = True
        return list(_custom.values())


def attach(agent_os: Any) -> None:
    """The AgentOS a create or remove registers with, from ``app.main``."""
    global _agent_os
    _agent_os = agent_os


def _build(
    slug: str,
    table_name: str,
    description: str,
    embedder: str,
    dimensions: int | None,
) -> Knowledge:
    knowledge = create_knowledge(
        name=slug,
        table_name=table_name,
        embedder=get_embedder(embedder, dimensions=dimensions),
        knowledge_class=SharedKnowledge,
    )
    knowledge.description = description or None
    return knowledge


def register(knowledge: Knowledge) -> None:
    """Serve ``knowledge`` on agno's knowledge routes and resolve it by name."""
    agent_os = _agent_os
    if agent_os is None:
        return
    instances = agent_os.knowledge_instances
    if not any(k is knowledge for k in instances):
        instances.append(knowledge)  # in place: the routes hold this list
    registry = agent_os.registry
    if registry is not None:
        registry.add_knowledge(knowledge)
        registry.add_vector_db(knowledge.vector_db)


def unregister(knowledge: Knowledge) -> None:
    """Take ``knowledge`` out of agno's knowledge routes and registry."""
    agent_os = _agent_os
    if agent_os is None:
        return
    instances = agent_os.knowledge_instances
    instances[:] = [k for k in instances if k is not knowledge]
    registry = agent_os.registry
    if registry is not None:
        registry.knowledge[:] = [k for k in registry.knowledge if k is not knowledge]
        registry.vector_dbs[:] = [
            v for v in registry.vector_dbs if v is not knowledge.vector_db
        ]


def _swap_vector_db(knowledge: Knowledge, vector_db: PgVector) -> None:
    old = knowledge.vector_db
    knowledge.vector_db = vector_db
    agent_os = _agent_os
    registry = agent_os.registry if agent_os is not None else None
    if registry is not None:
        registry.vector_dbs[:] = [
            vector_db if v is old else v for v in registry.vector_dbs
        ]
    if isinstance(old, PgVector):
        old.db_engine.dispose()


@contextmanager
def _exclusive(slug: str) -> Iterator[None]:
    """One change at a time to a knowledge base, in this process."""
    with _lock:
        lock = _busy.setdefault(slug, threading.Lock())
    if not lock.acquire(blocking=False):
        raise KnowledgeBaseBusy(slug)
    try:
        yield
    finally:
        lock.release()


# -- reads --------------------------------------------------------------------


def _builtins() -> list[Knowledge]:
    from registry.databases import create_knowledge_entries

    return create_knowledge_entries()


def builtin_id(knowledge: Knowledge) -> str:
    vector_db = knowledge.vector_db
    table = getattr(vector_db, "table_name", "") or ""
    return BUILTIN_IDS.get(table, table.replace("_", "-"))


def _agno_id(knowledge: Knowledge) -> str | None:
    contents_db = knowledge.contents_db
    if contents_db is None or knowledge.name is None:
        return None
    return _generate_knowledge_id(
        knowledge.name,
        contents_db.id,
        getattr(contents_db, "knowledge_table_name", None) or "unknown",
    )


def _embedder_of(knowledge: Knowledge) -> tuple[str | None, int | None]:
    vector_db = knowledge.vector_db
    if vector_db is None:
        return None, None
    embedder = vector_db.embedder
    model = getattr(embedder, EMBEDDER_MODEL, None) or type(embedder).__name__
    return model, getattr(vector_db, "dimensions", None)


def _builtin_view(knowledge: Knowledge) -> KnowledgeBase:
    embedder, dimensions = _embedder_of(knowledge)
    return KnowledgeBase(
        id=builtin_id(knowledge),
        name=knowledge.name or "",
        description=knowledge.description or "",
        embedder=embedder,
        dimensions=dimensions,
        table_name=getattr(knowledge.vector_db, "table_name", ""),
        builtin=True,
        knowledge_id=_agno_id(knowledge),
    )


def _custom_view(row: Any) -> KnowledgeBase:
    knowledge = _custom.get(row.id)
    return KnowledgeBase(
        id=row.id,
        name=row.name,
        description=row.description,
        embedder=row.embedder,
        dimensions=row.dimensions,
        table_name=row.table_name,
        builtin=False,
        knowledge_id=_agno_id(knowledge) if knowledge is not None else None,
        created_by=row.created_by_name,
        created_at=row.created_at,
        updated_at=row.updated_at,
        available=knowledge is not None,
    )


def _rows(conn: Connection, *where: Any) -> list[Any]:
    return list(
        conn.execute(
            select(
                knowledge_bases,
                principals.c.name.label("created_by_name"),
            )
            .select_from(
                knowledge_bases.outerjoin(
                    principals, principals.c.id == knowledge_bases.c.created_by
                )
            )
            .where(*where)
            .order_by(knowledge_bases.c.created_at)
        ).all()
    )


def document_count(knowledge: Knowledge | None) -> int | None:
    """The content rows of ``knowledge`` (every person's), or ``None`` when
    its contents table cannot be read."""
    if knowledge is None or not isinstance(knowledge.contents_db, BaseDb):
        return None  # ixora's contents dbs are sync PostgresDb
    contents_db = knowledge.contents_db
    try:
        _, count = contents_db.get_knowledge_contents(
            limit=1, page=1, linked_to=knowledge.name
        )
    except Exception:
        logger.debug("Cannot count the content of %r", knowledge.name, exc_info=True)
        return None
    return int(count)


def used_by(knowledge: Knowledge | None, name: str) -> list[str]:
    """The agents and teams that use the knowledge base: stored components
    whose current config names it, and code-defined ones that hold it."""
    from db import get_postgres_db

    agno = get_postgres_db()
    schema = agno.db_schema
    sql = text(f"""
        SELECT DISTINCT c.component_id
        FROM "{schema}"."{agno.components_table_name}" c
        JOIN "{schema}"."{agno.component_configs_table_name}" cc
          ON cc.component_id = c.component_id AND cc.version = c.current_version
        WHERE c.deleted_at IS NULL
          AND jsonb_typeof(cc.config->'knowledge') = 'object'
          AND cc.config->'knowledge'->>'name' = :name
        ORDER BY c.component_id
    """)
    with get_engine().connect() as conn:
        # agno creates its component tables on first use.
        tables = conn.execute(
            text("SELECT to_regclass(:a) IS NOT NULL AND to_regclass(:b) IS NOT NULL"),
            {
                "a": f'"{schema}"."{agno.components_table_name}"',
                "b": f'"{schema}"."{agno.component_configs_table_name}"',
            },
        ).scalar()
        found = (
            {str(r[0]) for r in conn.execute(sql, {"name": name})} if tables else set()
        )
    agent_os = _agent_os
    if agent_os is not None and knowledge is not None:
        for component in [*(agent_os.agents or []), *(agent_os.teams or [])]:
            component_id = getattr(component, "id", None)
            if component_id and getattr(component, "knowledge", None) is knowledge:
                found.add(component_id)
    return sorted(found)


def list_bases() -> list[KnowledgeBase]:
    """Every knowledge base, built-in first, with its document count."""
    custom_knowledge()
    bases = [_builtin_view(k) for k in _builtins()]
    for base, knowledge in zip(bases, _builtins(), strict=True):
        base.documents = document_count(knowledge)
    with get_engine().connect() as conn:
        for row in _rows(conn):
            base = _custom_view(row)
            base.documents = document_count(_custom.get(row.id))
            bases.append(base)
    return bases


def _find(ref: str) -> tuple[KnowledgeBase, Knowledge | None]:
    """The knowledge base ``ref`` names: its id, its display name (any case),
    or agno's ``knowledge_id`` for it."""
    custom_knowledge()
    wanted = ref.strip()
    lowered = wanted.lower()
    for knowledge in _builtins():
        base = _builtin_view(knowledge)
        if wanted in (base.id, base.knowledge_id) or base.name.lower() == lowered:
            return base, knowledge
    with get_engine().connect() as conn:
        for row in _rows(conn):
            base = _custom_view(row)
            if wanted in (base.id, base.knowledge_id) or base.name.lower() == lowered:
                return base, _custom.get(row.id)
    raise KnowledgeBaseNotFound(ref)


def get_base(ref: str) -> KnowledgeBase:
    """One knowledge base with its document count and the agents that use it."""
    base, knowledge = _find(ref)
    base.documents = document_count(knowledge)
    agno_name = base.name if base.builtin else base.id
    base.agents = used_by(knowledge, agno_name)
    return base


def resolve_name(ref: str) -> str | None:
    """agno's name for the knowledge base a manifest's ``knowledge:`` names
    (a display name in any case, or an id as ``bases`` lists it), or
    ``None``. An unavailable knowledge base resolves to ``None``."""
    custom_knowledge()
    wanted = ref.strip()
    lowered = wanted.lower()
    for knowledge in _builtins():
        if knowledge.name and lowered in (
            knowledge.name.lower(),
            builtin_id(knowledge),
        ):
            return knowledge.name
    with _lock:
        for slug, name in _display.items():
            if slug in _custom and (wanted == slug or name.lower() == lowered):
                return slug
    return None


def available_names() -> list[str]:
    """The names a manifest's ``knowledge:`` may use."""
    custom_knowledge()
    names = [k.name for k in _builtins() if k.name]
    with _lock:
        names += [name for slug, name in _display.items() if slug in _custom]
    return names


# -- writes -------------------------------------------------------------------


def _valid_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise InvalidKnowledgeBase("name: must not be empty")
    if len(name) > MAX_NAME:
        raise InvalidKnowledgeBase(f"name: at most {MAX_NAME} characters")
    if any(not c.isprintable() for c in name):
        raise InvalidKnowledgeBase("name: must not hold control characters")
    return name


def _valid_description(description: str | None) -> str:
    description = (description or "").strip()
    if len(description) > MAX_DESCRIPTION:
        raise InvalidKnowledgeBase(f"description: at most {MAX_DESCRIPTION} characters")
    if any(not c.isprintable() and c not in "\n\t" for c in description):
        raise InvalidKnowledgeBase("description: must not hold control characters")
    return description


def slugify(name: str) -> str:
    """The id of a knowledge base named ``name``: lowercase letters, digits and
    hyphens, starting with a letter."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:_SLUG_MAX].strip("-")
    if not slug or not slug[0].isalpha():
        slug = f"kb-{slug}".strip("-")[:_SLUG_MAX]
    return slug


def _probed_embedder(model: str) -> Any:
    """The embedder for ``model`` with dimensions from one test embedding, which
    also checks its key and server."""
    try:
        embedder = get_embedder(model)
    except ValueError as exc:
        raise InvalidEmbedder(str(exc)) from None
    try:
        dimensions = probe_dimensions(embedder)
    except Exception as exc:
        raise EmbedderUnreachable(
            f"Embedding model {model!r} did not answer a test embedding: {exc}"
        ) from None
    embedder.dimensions = dimensions
    return embedder


def _check_names(
    conn: Connection, name: str, slug: str | None, *, skip: str | None = None
) -> None:
    lowered = name.lower()
    taken: list[tuple[str, str]] = [
        (builtin_id(k), (k.name or "").lower()) for k in _builtins()
    ]
    taken += [
        (row.id, row.name.lower())
        for row in conn.execute(select(knowledge_bases.c.id, knowledge_bases.c.name))
        if row.id != skip
    ]
    for other_id, other_name in taken:
        if other_name == lowered or other_id == lowered:
            raise KnowledgeBaseNameTaken(
                f"A knowledge base named {name!r} exists ({other_id})."
            )
        if slug is not None and other_id == slug:
            raise KnowledgeBaseNameTaken(
                f"The name {name!r} gives the id {slug!r}, which knowledge base "
                f"{other_id!r} has; choose another name."
            )


def _record_embedder(conn: Connection, table: str, model: str, dims: int) -> None:
    from knowledge.embedding_guard import _record

    _record(conn, table, model, dims)


def create(
    principal: Principal,
    *,
    name: str,
    description: str | None = None,
    embedder: str | None = None,
) -> KnowledgeBase:
    """Create a knowledge base and serve it at once (no restart)."""
    name = _valid_name(name)
    description = _valid_description(description)
    model = (embedder or "").strip() or EMBEDDING_MODEL
    slug = slugify(name)
    custom_knowledge()
    built = _probed_embedder(model)
    table_name = f"kb_{uuid4().hex[:12]}"
    with get_engine().begin() as tx:
        tx.execute(text("LOCK TABLE ixora.knowledge_bases IN SHARE ROW EXCLUSIVE MODE"))
        _check_names(tx, name, slug)
        total = tx.execute(select(func.count()).select_from(knowledge_bases)).scalar()
        if (total or 0) >= MAX_KNOWLEDGE_BASES:
            raise KnowledgeBaseLimit(
                f"This instance has {MAX_KNOWLEDGE_BASES} knowledge bases, the most "
                "it keeps: remove one first."
            )
        mine = tx.execute(
            select(func.count())
            .select_from(knowledge_bases)
            .where(knowledge_bases.c.created_by == principal.id)
        ).scalar()
        if (mine or 0) >= MAX_PER_PERSON:
            raise KnowledgeBaseLimit(
                f"You created {MAX_PER_PERSON} knowledge bases, the most one person "
                "may create: remove one first."
            )
        tx.execute(
            insert(knowledge_bases).values(
                id=slug,
                name=name,
                description=description,
                created_by=principal.id,
                embedder=model,
                dimensions=built.dimensions,
                table_name=table_name,
            )
        )
        _record_embedder(tx, table_name, model, built.dimensions)
    knowledge = create_knowledge(
        name=slug,
        table_name=table_name,
        embedder=built,
        knowledge_class=SharedKnowledge,
    )
    knowledge.description = description or None
    assert isinstance(knowledge.vector_db, PgVector)
    knowledge.vector_db.create()
    with _lock:
        _custom[slug] = knowledge
        _display[slug] = name
        _unavailable.pop(slug, None)
    register(knowledge)
    logger.info(
        "Knowledge base %r (%s) created by %s with %s (%d dimensions)",
        slug,
        name,
        principal.name,
        model,
        built.dimensions,
    )
    return get_base(slug)


def _custom_row(conn: Connection, ref: str, action: str) -> Any:
    base, _ = _find(ref)
    if base.builtin:
        raise KnowledgeBaseBuiltin(base.id, action)
    rows = _rows(conn, knowledge_bases.c.id == base.id)
    if not rows:
        raise KnowledgeBaseNotFound(ref)
    return rows[0]


def update_base(
    principal: Principal,
    ref: str,
    *,
    name: str | None = None,
    description: str | None = None,
) -> KnowledgeBase:
    """Change a custom knowledge base's display name or description. Its id,
    which agents name it by, stays."""
    values: dict[str, Any] = {}
    if name is not None:
        values["name"] = _valid_name(name)
    if description is not None:
        values["description"] = _valid_description(description)
    if not values:
        raise InvalidKnowledgeBase("Nothing to update: give a name or a description.")
    with get_engine().begin() as tx:
        row = _custom_row(tx, ref, "updated")
        with _exclusive(row.id):
            tx.execute(
                text("LOCK TABLE ixora.knowledge_bases IN SHARE ROW EXCLUSIVE MODE")
            )
            if "name" in values:
                _check_names(tx, values["name"], None, skip=row.id)
            tx.execute(
                update(knowledge_bases)
                .where(knowledge_bases.c.id == row.id)
                .values(**values, updated_at=func.now())
            )
    if "name" in values:
        with _lock:
            _display[row.id] = values["name"]
    knowledge = _custom.get(row.id)
    if knowledge is not None and "description" in values:
        knowledge.description = values["description"] or None
    logger.info("Knowledge base %r updated by %s", row.id, principal.name)
    return get_base(row.id)


def set_embedder(
    principal: Principal, ref: str, model: str
) -> tuple[KnowledgeBase, int]:
    """Re-embed every chunk of a custom knowledge base with ``model`` and use
    it from now on. Returns the knowledge base and the chunks re-embedded."""
    model = (model or "").strip()
    if not model:
        raise InvalidEmbedder("embedder: give provider:model")
    with get_engine().connect() as conn:
        row = _custom_row(conn, ref, "given another embedder")
    with _exclusive(row.id):
        built = _probed_embedder(model)
        chunks = _reembed(_VECTOR_SCHEMA, row.table_name, built)
        with get_engine().begin() as tx:
            tx.execute(
                update(knowledge_bases)
                .where(knowledge_bases.c.id == row.id)
                .values(
                    embedder=model, dimensions=built.dimensions, updated_at=func.now()
                )
            )
            _record_embedder(tx, row.table_name, model, built.dimensions)
        fresh = create_knowledge(
            name=row.id,
            table_name=row.table_name,
            embedder=built,
            knowledge_class=SharedKnowledge,
        )
        knowledge = _custom.get(row.id)
        assert isinstance(fresh.vector_db, PgVector)
        if knowledge is None:
            # Unavailable at boot: it is built now.
            fresh.description = row.description or None
            if not fresh.vector_db.table_exists():
                fresh.vector_db.create()
            with _lock:
                _custom[row.id] = fresh
                _unavailable.pop(row.id, None)
            register(fresh)
        else:
            _swap_vector_db(knowledge, fresh.vector_db)
    logger.info(
        "Knowledge base %r: embedder set to %s (%d dimensions) by %s; %d chunks "
        "re-embedded",
        row.id,
        model,
        built.dimensions,
        principal.name,
        chunks,
    )
    return get_base(row.id), chunks


def _embed(embedder: Any, content: str, dimensions: int) -> list[float]:
    try:
        vector = embedder.get_embedding(content or " ")
    except Exception as exc:
        raise EmbedderUnreachable(f"Re-embedding failed: {exc}") from None
    if not vector or len(vector) != dimensions:
        raise EmbedderUnreachable(
            "Re-embedding failed: the embedder returned no vector, or one of other "
            "dimensions, for a chunk. Nothing was changed."
        )
    return list(vector)


def _reembed(schema: str, table_name: str, embedder: Any) -> int:
    """Replace every vector of ``<schema>.<table_name>`` with ``embedder``'s.

    Every vector is computed first; then one transaction, with uploads to the
    table held, embeds any chunk added meanwhile, changes the column to the
    new dimensions and writes the vectors."""
    table = f'"{schema}"."{table_name}"'
    dimensions = int(embedder.dimensions)
    with get_engine().connect() as conn:
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            return 0
        rows = conn.execute(text(f"SELECT id, content FROM {table}")).all()
    vectors = {row.id: _embed(embedder, row.content, dimensions) for row in rows}
    with get_engine().begin() as tx:
        tx.execute(text(f"LOCK TABLE {table} IN EXCLUSIVE MODE"))
        for row in tx.execute(text(f"SELECT id, content FROM {table}")).all():
            if row.id not in vectors:
                vectors[row.id] = _embed(embedder, row.content, dimensions)
        tx.execute(
            text(
                f"ALTER TABLE {table} ALTER COLUMN embedding TYPE vector({dimensions}) "
                "USING NULL"
            )
        )
        if vectors:
            tx.execute(
                text(
                    f"UPDATE {table} SET embedding = CAST(:v AS vector) WHERE id = :id"
                ),
                [
                    {"id": chunk_id, "v": "[" + ",".join(map(str, v)) + "]"}
                    for chunk_id, v in vectors.items()
                ],
            )
    return len(vectors)


def remove(principal: Principal, ref: str) -> tuple[KnowledgeBase, list[str]]:
    """Remove a custom knowledge base: out of the routes and the registry,
    then its vector and contents tables and its records. Returns it and the
    agents that used it (their next run finds it missing)."""
    base = get_base(ref)
    if base.builtin:
        raise KnowledgeBaseBuiltin(base.id, "removed")
    with _exclusive(base.id):
        knowledge = _custom.get(base.id)
        if knowledge is not None:
            unregister(knowledge)
        contents_db = knowledge.contents_db if knowledge is not None else None
        contents_schema = getattr(contents_db, "db_schema", None) or "ai"
        with get_engine().begin() as tx:
            tx.execute(
                text(f'DROP TABLE IF EXISTS "{_VECTOR_SCHEMA}"."{base.table_name}"')
            )
            tx.execute(
                text(
                    f'DROP TABLE IF EXISTS "{contents_schema}".'
                    f'"{base.table_name}_contents"'
                )
            )
            tx.execute(
                delete(knowledge_embedders).where(
                    knowledge_embedders.c.table_name == base.table_name
                )
            )
            tx.execute(delete(knowledge_bases).where(knowledge_bases.c.id == base.id))
        with _lock:
            _custom.pop(base.id, None)
            _display.pop(base.id, None)
            _unavailable.pop(base.id, None)
        if knowledge is not None and isinstance(knowledge.vector_db, PgVector):
            knowledge.vector_db.db_engine.dispose()
    logger.info(
        "Knowledge base %r removed by %s (used by: %s)",
        base.id,
        principal.name,
        ", ".join(base.agents) or "none",
    )
    return base, base.agents


def _reset_for_tests() -> None:
    """Forget the loaded knowledge bases and the AgentOS (tests only)."""
    global _loaded, _agent_os
    with _lock:
        _custom.clear()
        _display.clear()
        _unavailable.clear()
        _busy.clear()
        _loaded = False
        _agent_os = None


__all__ = [
    "BUILTIN_IDS",
    "MAX_DESCRIPTION",
    "MAX_KNOWLEDGE_BASES",
    "MAX_NAME",
    "MAX_PER_PERSON",
    "EmbedderUnreachable",
    "InvalidEmbedder",
    "InvalidKnowledgeBase",
    "KnowledgeBase",
    "KnowledgeBaseBuiltin",
    "KnowledgeBaseBusy",
    "KnowledgeBaseError",
    "KnowledgeBaseLimit",
    "KnowledgeBaseNameTaken",
    "KnowledgeBaseNotFound",
    "SharedKnowledge",
]
