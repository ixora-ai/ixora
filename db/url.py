"""
Database URL
============

Database connection URL — derived from :mod:`config.database` so the same
schema and precedence rules apply: ``DATABASE_URL`` overrides individual
``DB_*`` parts, and ``postgres://`` / ``postgresql://`` schemes get
normalized to ``postgresql+psycopg://`` for SQLAlchemy.
"""

from config.database import DatabaseSettings


def build_db_url() -> str:
    """Build database URL from environment variables.

    Re-reads :class:`DatabaseSettings` on each call so tests that monkeypatch
    the env after import see fresh values. Production hits it once at startup
    via the module-level ``db_url`` below.
    """
    return DatabaseSettings().url


db_url = build_db_url()
