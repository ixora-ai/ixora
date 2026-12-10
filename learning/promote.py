"""Learned knowledge by namespace, and promotion into the instance base.

agno's ``/learnings`` routes read ``agno_learnings``, where entity memory
lives; learned knowledge lives only in the knowledge base
(``ibmi_learned_knowledge`` and its ``_contents`` table), which no agno route
lists by namespace. :func:`list_knowledge` lists it, one entry per content.

Promotion copies one learning from an agent's namespace into ``shared``
(:data:`learning.namespaces.SHARED_NAMESPACE`) and leaves the original where
it was. A copy carries the stored embedding, so no embedder runs, and the
namespace is rewritten in each place the boot rename rewrites it
(``db.migrate.rename_learning_namespace``):

- :func:`promote_entity` copies one entity-memory row of ``agno_learnings``
  under the id agno computes for the base (``build_learning_id``);
- :func:`promote_knowledge` copies one contents row and every vector row of
  that content, under ids derived from the originals, so promoting it again
  finds the copy.
"""

from __future__ import annotations

import json
import time
from typing import Any

from agno.learn.utils import build_learning_id
from agno.utils.string import generate_id
from sqlalchemy import text
from sqlalchemy.engine import Connection

from learning.namespaces import SHARED_NAMESPACE

ENTITY_MEMORY = "entity_memory"
# The learned-knowledge tables (learning.knowledge), in the database's schema.
VECTOR_TABLE = "ibmi_learned_knowledge"
CONTENTS_TABLE = f"{VECTOR_TABLE}_contents"


class LearningNotFound(LookupError):
    """No learning with that id (404)."""


class LearningAlreadyShared(ValueError):
    """The learning is already in the instance base (400)."""


class LearningExists(ValueError):
    """The base already holds that entity (409)."""


def _db() -> Any:
    from db.session import get_postgres_db

    return get_postgres_db()


def _exists(conn: Connection, schema: str, table: str) -> bool:
    return bool(
        conn.execute(
            text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f'"{schema}"."{table}"'}
        ).scalar_one()
    )


def _parsed(content: Any) -> dict[str, Any]:
    """A vector row's content as the learning it holds, or ``{}`` for a chunk
    of a long learning, which is not JSON."""
    try:
        value = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def list_knowledge(
    namespace: str, limit: int, page: int
) -> tuple[list[dict[str, Any]], int]:
    """The learned knowledge of ``namespace``, newest first, a page at a time,
    and how many there are."""
    db = _db()
    schema = db.db_schema
    with db.db_engine.connect() as conn:
        if not _exists(conn, schema, CONTENTS_TABLE):
            return [], 0
        contents = f'"{schema}"."{CONTENTS_TABLE}"'
        total = conn.execute(
            text(f"SELECT count(*) FROM {contents} WHERE metadata->>'namespace' = :ns"),
            {"ns": namespace},
        ).scalar_one()
        first_chunk = (
            f"""LEFT JOIN LATERAL (SELECT v.content FROM "{schema}"."{VECTOR_TABLE}" v
                WHERE v.content_id = c.id ORDER BY v.meta_data->>'chunk' LIMIT 1) v
                ON true"""
            if _exists(conn, schema, VECTOR_TABLE)
            else "LEFT JOIN (SELECT NULL::text AS content) v ON true"
        )
        rows = conn.execute(
            text(
                f"SELECT c.id, c.name, c.metadata, c.created_at, v.content "
                f"FROM {contents} c {first_chunk} "
                "WHERE c.metadata->>'namespace' = :ns "
                "ORDER BY c.created_at DESC, c.id LIMIT :limit OFFSET :offset"
            ),
            {"ns": namespace, "limit": limit, "offset": (page - 1) * limit},
        ).all()
    data = []
    for row in rows:
        learning = _parsed(row.content)
        data.append(
            {
                "content_id": row.id,
                "namespace": namespace,
                "title": learning.get("title") or row.name,
                "learning": learning.get("learning"),
                "context": learning.get("context"),
                "tags": learning.get("tags") or (row.metadata or {}).get("tags") or [],
                "created_at": row.created_at,
            }
        )
    return data, int(total)


def promote_entity(learning_id: str, replace: bool) -> dict[str, Any]:
    """Copy entity learning ``learning_id`` into the base; with ``replace``,
    over the base's own copy of that entity."""
    db = _db()
    schema = db.db_schema
    table = f'"{schema}"."{db.learnings_table_name}"'
    with db.db_engine.begin() as conn:
        if not _exists(conn, schema, db.learnings_table_name):
            raise LearningNotFound(learning_id)
        row = conn.execute(
            text(
                f"SELECT learning_type, namespace, entity_id, entity_type "
                f"FROM {table} WHERE learning_id = :id"
            ),
            {"id": learning_id},
        ).one_or_none()
        if row is None or row.learning_type != ENTITY_MEMORY:
            raise LearningNotFound(learning_id)
        if row.namespace == SHARED_NAMESPACE:
            raise LearningAlreadyShared(learning_id)
        new_id = build_learning_id(
            ENTITY_MEMORY,
            entity_id=row.entity_id,
            entity_type=row.entity_type,
            namespace=SHARED_NAMESPACE,
        )
        if new_id is None:
            raise LearningNotFound(learning_id)
        taken = conn.execute(
            text(f"SELECT 1 FROM {table} WHERE learning_id = :id"), {"id": new_id}
        ).first()
        if taken and not replace:
            raise LearningExists(new_id)
        if taken:
            conn.execute(
                text(f"DELETE FROM {table} WHERE learning_id = :id"), {"id": new_id}
            )
        now = int(time.time())
        conn.execute(
            text(
                f"INSERT INTO {table} (learning_id, learning_type, namespace, "
                "user_id, agent_id, team_id, workflow_id, session_id, entity_id, "
                "entity_type, content, metadata, created_at, updated_at) "
                "SELECT :new_id, learning_type, CAST(:ns AS varchar), NULL, agent_id, team_id, "
                "workflow_id, session_id, entity_id, entity_type, "
                "CASE WHEN content ? 'namespace' THEN jsonb_set(content, "
                "'{namespace}', to_jsonb(CAST(:ns AS text))) ELSE content END, "
                f"metadata, :now, :now FROM {table} WHERE learning_id = :id"
            ),
            {"new_id": new_id, "ns": SHARED_NAMESPACE, "now": now, "id": learning_id},
        )
    return {
        "learning_id": new_id,
        "namespace": SHARED_NAMESPACE,
        "replaced": bool(taken),
    }


def _columns(conn: Connection, schema: str, table: str) -> list[str]:
    return list(
        conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = :table "
                "ORDER BY ordinal_position"
            ),
            {"schema": schema, "table": table},
        ).scalars()
    )


def _copy(
    conn: Connection,
    schema: str,
    table: str,
    overrides: dict[str, str],
    where: str,
    params: dict[str, Any],
) -> int:
    """``INSERT … SELECT`` one table's rows matching ``where`` into the same
    table, each column copied unless ``overrides`` gives its SQL."""
    columns = _columns(conn, schema, table)
    names = ", ".join(f'"{c}"' for c in columns)
    values = ", ".join(overrides.get(c, f'"{c}"') for c in columns)
    return conn.execute(
        text(
            f'INSERT INTO "{schema}"."{table}" ({names}) SELECT {values} '
            f'FROM "{schema}"."{table}" WHERE {where}'
        ),
        params,
    ).rowcount


_SET_NAMESPACE = "jsonb_set({0}, '{{namespace}}', to_jsonb(CAST(:ns AS text)))"


def promote_knowledge(content_id: str) -> dict[str, Any]:
    """Copy learned knowledge ``content_id`` (a contents row and its vector
    rows, embeddings included) into the base."""
    db = _db()
    schema = db.db_schema
    new_id = generate_id(f"{content_id}:{SHARED_NAMESPACE}")
    with db.db_engine.begin() as conn:
        if not _exists(conn, schema, CONTENTS_TABLE):
            raise LearningNotFound(content_id)
        contents = f'"{schema}"."{CONTENTS_TABLE}"'
        metadata = conn.execute(
            text(f"SELECT metadata FROM {contents} WHERE id = :id"), {"id": content_id}
        ).one_or_none()
        if metadata is None:
            raise LearningNotFound(content_id)
        if (metadata[0] or {}).get("namespace") == SHARED_NAMESPACE:
            raise LearningAlreadyShared(content_id)
        if conn.execute(
            text(f"SELECT 1 FROM {contents} WHERE id = :id"), {"id": new_id}
        ).first():
            # Promoted before: the copy is there.
            return {"content_id": new_id, "namespace": SHARED_NAMESPACE}
        params = {"id": content_id, "new_id": new_id, "ns": SHARED_NAMESPACE}
        _copy(
            conn,
            schema,
            CONTENTS_TABLE,
            {
                "id": ":new_id",
                "metadata": _SET_NAMESPACE.format('"metadata"'),
                "access_count": "0",
            },
            "id = :id",
            params,
        )
        if _exists(conn, schema, VECTOR_TABLE):
            _copy(
                conn,
                schema,
                VECTOR_TABLE,
                {
                    # The copy's ids and hash follow from the original's, so
                    # deleting the original by its hash leaves the copy.
                    "id": "md5(\"id\" || ':' || :ns)",
                    "content_id": ":new_id",
                    "content_hash": "md5(coalesce(\"content_hash\", '') || ':' || :ns)",
                    "meta_data": _SET_NAMESPACE.format('"meta_data"'),
                    "filters": "CASE WHEN \"filters\" ? 'namespace' THEN "
                    + _SET_NAMESPACE.format('"filters"')
                    + ' ELSE "filters" END',
                    "content": "CASE WHEN pg_input_is_valid(\"content\", 'jsonb') "
                    "AND jsonb_typeof(\"content\"::jsonb) = 'object' THEN "
                    "(\"content\"::jsonb || jsonb_build_object('namespace', "
                    'CAST(:ns AS text)))::text ELSE "content" END',
                },
                "content_id = :id",
                params,
            )
    return {"content_id": new_id, "namespace": SHARED_NAMESPACE}
