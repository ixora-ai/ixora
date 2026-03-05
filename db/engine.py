"""
Shared SQLAlchemy Engine
========================

Single connection pool for all auth/connection services.
"""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from db.url import db_url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Return a cached SQLAlchemy engine with connection pooling."""
    return create_engine(db_url, pool_pre_ping=True, pool_size=5, max_overflow=2)
