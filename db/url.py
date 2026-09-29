"""
Database URL
============

Database connection URL — derived from :mod:`config.database` so the same
schema and precedence rules apply: ``DATABASE_URL`` overrides individual
``DB_*`` parts, and ``postgres://`` / ``postgresql://`` schemes get
normalized to ``postgresql+psycopg://`` for SQLAlchemy.
"""

from sqlalchemy.engine import make_url

from config import settings


def build_db_url() -> str:
    """Return the database URL from the centralized config."""
    return settings.database.url


db_url = build_db_url()


# The dev stack's old default password; refused outside RUNTIME_ENV=dev.
DEV_DB_PASSWORD = "ai"


def refuse_default_db_password() -> None:
    """Refuse to boot on the database password ``ai`` unless ``RUNTIME_ENV=dev``."""
    if settings.runtime.runtime_env == "dev":
        return
    if make_url(settings.database.url).password == DEV_DB_PASSWORD:
        raise RuntimeError(
            f"The database password is {DEV_DB_PASSWORD!r}, the old dev default. "
            "Set a strong DB_PASS (and change it in Postgres), or RUNTIME_ENV=dev "
            "for local development."
        )
