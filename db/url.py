"""
Database URL
============

Build database connection URL from environment variables.

Precedence:
  1. ``DATABASE_URL`` env var (full connection string)
  2. Individual ``DB_*`` env vars assembled into a URL
"""

from os import getenv
from urllib.parse import quote


def build_db_url() -> str:
    """Build database URL from environment variables."""
    full_url = getenv("DATABASE_URL")
    if full_url:
        # Normalize postgres:// → postgresql+psycopg:// for SQLAlchemy
        if full_url.startswith("postgres://"):
            full_url = "postgresql+psycopg://" + full_url[len("postgres://") :]
        elif full_url.startswith("postgresql://"):
            full_url = "postgresql+psycopg://" + full_url[len("postgresql://") :]
        return full_url

    driver = getenv("DB_DRIVER", "postgresql+psycopg")
    user = getenv("DB_USER", "ai")
    password = quote(getenv("DB_PASS", "ai"), safe="")
    host = getenv("DB_HOST", "localhost")
    port = getenv("DB_PORT", "5432")
    database = getenv("DB_DATABASE", "ai")

    return f"{driver}://{user}:{password}@{host}:{port}/{database}"


db_url = build_db_url()
