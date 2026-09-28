"""
Database Session
================

PostgreSQL database connection for AgentOS.

One ``PostgresDb`` per contents table, memoized for the life of the process, all
backed by the single shared SQLAlchemy engine from ``db.engine``. AgentOS, every
agent, team and workflow, the learning machine and the registry therefore hold
the *same* main-db object, and each knowledge base holds the same contents-db
object — agno's registry dedupes databases by ``id`` and warns about every
distinct instance that shares one, so equal-but-distinct wrappers are not
harmless.

The main database is a :class:`~db.redacted.RedactingPostgresDb`: it masks
secrets out of the sessions, runs, traces and learnings agno stores. The
contents databases hold knowledge documents, stored as uploaded.
"""

from functools import cache

from agno.db.postgres import PostgresDb

from db.engine import get_engine
from db.redacted import RedactingPostgresDb
from db.url import db_url

__all__ = ["DB_ID", "db_url", "get_postgres_db"]

DB_ID = "agentos-db"


def get_postgres_db(contents_table: str | None = None) -> PostgresDb:
    """Return the process-wide PostgresDb for ``contents_table``.

    Args:
        contents_table: Optional table name for storing knowledge contents. Each
            distinct value gets its own wrapper, under its own id
            (``agentos-db:<contents_table>``); ``None`` is the main database,
            ``agentos-db``.

    Returns:
        The memoized PostgresDb sharing the process-wide engine.
    """
    return _postgres_db(contents_table)


@cache
def _postgres_db(contents_table: str | None) -> PostgresDb:
    """Build the wrapper for ``contents_table`` once; keyed on the value alone."""
    if contents_table is not None:
        return PostgresDb(
            id=f"{DB_ID}:{contents_table}",
            db_engine=get_engine(),
            knowledge_table=contents_table,
        )
    return RedactingPostgresDb(id=DB_ID, db_engine=get_engine())
