"""
Database Session
================

PostgreSQL database connection for AgentOS.

All ``PostgresDb`` instances are backed by the single shared SQLAlchemy
engine from ``db.engine`` so agents, teams, and workflows share one
connection pool instead of fragmenting capacity per-component.
"""

from agno.db.postgres import PostgresDb

from db.engine import get_engine
from db.url import db_url

__all__ = ["DB_ID", "db_url", "get_postgres_db"]

DB_ID = "agentos-db"


def get_postgres_db(contents_table: str | None = None) -> PostgresDb:
    """Create a PostgresDb bound to the shared SQLAlchemy engine.

    Args:
        contents_table: Optional table name for storing knowledge contents.

    Returns:
        Configured PostgresDb instance sharing the process-wide engine.
    """
    if contents_table is not None:
        return PostgresDb(
            id=DB_ID, db_engine=get_engine(), knowledge_table=contents_table
        )
    return PostgresDb(id=DB_ID, db_engine=get_engine())
