"""Centralized environment-variable configuration.

All `.env` driven settings live here in typed Pydantic Settings sub-classes.
Import the singleton `settings` instance and access via dotted paths:

    from config import settings
    log_level = settings.runtime.log_level
    db_url = settings.database.url

Validation runs at first import — invalid combinations (e.g.,
``MCP_AUTH_MODE=ibmi`` without ``AUTH_ENCRYPTION_KEY``) raise at startup
rather than failing silently downstream.
"""

from .settings import Settings

settings = Settings()

__all__ = ["Settings", "settings"]
