"""Catch a knowledge base whose vectors another embedder built.

A vector table must be searched with the embedder that built it: another
model's vectors make every search return nothing useful, and other dimensions
make every insert fail. ``ixora.knowledge_embedders`` records, per vector
table, the embedder (``provider:model``) and dimensions that built it. At boot
(:func:`check_knowledge_embedders`), for each knowledge base:

- no table yet: record the current embedder, which builds it on first insert;
- an empty table: create it again when its dimensions differ, and record the
  current embedder;
- a table with rows: warn when the record, or the table's own dimensions,
  differ from the current embedder. A table from before the record existed is
  recorded when its dimensions match.

An embedder whose test embedding failed at this boot (dimensions unknown)
is not checked. Nothing is re-embedded: the warning says to re-ingest.
"""

from __future__ import annotations

import logging

from agno.knowledge import Knowledge
from agno.vectordb.pgvector import PgVector
from sqlalchemy import func, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Connection

from agents.base import DIMENSIONS_UNKNOWN, EMBEDDER_MODEL
from db.engine import get_engine
from db.tables import knowledge_embedders

logger = logging.getLogger(__name__)


def check_knowledge_embedders(knowledge_bases: list[Knowledge]) -> None:
    """Record or check the embedder of each knowledge base's vector table."""
    for knowledge in knowledge_bases:
        vector_db = knowledge.vector_db
        if isinstance(vector_db, PgVector):
            _check(knowledge.name or vector_db.table_name, vector_db)


def _check(name: str, vector_db: PgVector) -> None:
    if getattr(vector_db.embedder, DIMENSIONS_UNKNOWN, False):
        logger.warning(
            "Knowledge base %r: its embedder's dimensions are unknown, so the "
            "embedder that built its table is not checked at this boot",
            name,
        )
        return
    embedder = (
        getattr(vector_db.embedder, EMBEDDER_MODEL, None)
        or type(vector_db.embedder).__name__
    )
    # PgVector refuses an embedder without dimensions.
    dimensions = vector_db.dimensions or 0
    current = (embedder, dimensions)
    table = f'"{vector_db.schema}"."{vector_db.table_name}"'
    with get_engine().begin() as conn:
        built = conn.execute(
            text(
                "SELECT a.atttypmod FROM pg_attribute a "
                "WHERE a.attrelid = to_regclass(:t) AND a.attname = 'embedding' "
                "AND NOT a.attisdropped"
            ),
            {"t": table},
        ).scalar()
        empty = (
            built is None
            or not conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar()
        )
        record = conn.execute(
            select(
                knowledge_embedders.c.embedder, knowledge_embedders.c.dimensions
            ).where(knowledge_embedders.c.table_name == vector_db.table_name)
        ).first()
        if empty and built is not None and built != dimensions:
            conn.execute(text(f"DROP TABLE {table}"))
        if empty or (record is None and built == dimensions):
            _record(conn, vector_db.table_name, embedder, dimensions)
    if empty:
        if built is not None and built != dimensions:
            # An insert does not create a table the knowledge base already
            # found, so it is created again here.
            vector_db.create()
            logger.info(
                "Knowledge base %r: its empty vector table of %d dimensions "
                "was created again for %s (%d dimensions)",
                name,
                built,
                embedder,
                dimensions,
            )
        return
    if built == dimensions and (record is None or tuple(record) == current):
        return
    was = (
        f"{record.embedder} ({record.dimensions} dimensions)"
        if record is not None and tuple(record) != current
        else f"an embedder of {built} dimensions"
    )
    logger.warning(
        "Knowledge base %r was built with %s, and the embedder is now %s (%d "
        "dimensions): re-ingest it. Its search finds nothing useful until you "
        "delete its content, restart, and upload the content again.",
        name,
        was,
        embedder,
        dimensions,
    )


def _record(conn: Connection, table_name: str, embedder: str, dimensions: int) -> None:
    values = {"embedder": embedder, "dimensions": dimensions, "updated_at": func.now()}
    conn.execute(
        postgresql.insert(knowledge_embedders)
        .values(table_name=table_name, **values)
        .on_conflict_do_update(
            index_elements=[knowledge_embedders.c.table_name], set_=values
        )
    )
