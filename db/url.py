"""
Database URL
============

Database connection URL — derived from :mod:`config.database` so the same
schema and precedence rules apply: ``DATABASE_URL`` overrides individual
``DB_*`` parts, and ``postgres://`` / ``postgresql://`` schemes get
normalized to ``postgresql+psycopg://`` for SQLAlchemy.
"""

from config import settings


def build_db_url() -> str:
    """Return the database URL from the centralized config."""
    return settings.database.url


db_url = build_db_url()
