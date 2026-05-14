"""Centralized environment-variable configuration.

All `.env`-driven settings live here in typed Pydantic Settings sub-classes.
Import the ``settings`` singleton and access via dotted paths::

    from config import settings
    log_level = settings.runtime.log_level
    db_url = settings.database.url

Validation runs at first attribute access — invalid combinations (e.g.,
``MCP_AUTH_MODE=ibmi`` without ``AUTH_ENCRYPTION_KEY``) raise then rather
than failing silently downstream.

``settings`` is a lazy proxy: the first attribute access constructs the
underlying :class:`Settings` instance and caches it. Subsequent accesses
read from the same cached instance — read once, frozen for the life of
the process. Tests can call :func:`reload` after monkeypatching ``.env``
state to drop the cache so the next access picks up new values.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .settings import Settings

_cached: Settings | None = None


def _get() -> Settings:
    """Return the cached Settings instance, building it on first access."""
    global _cached
    if _cached is None:
        _cached = Settings()
    return _cached


def reload() -> None:
    """Drop the cached singleton so the next attribute access rebuilds.

    Intended for tests that monkeypatch ``.env`` state — production code
    has no reason to call this since env is fixed for the life of the
    process. The rebuild is deferred to the next ``settings.X`` access so
    callers can set up env *after* calling ``reload()``.
    """
    global _cached
    _cached = None


class _SettingsProxy:
    """Lazy attribute proxy over the cached :class:`Settings` singleton.

    Each attribute access resolves against the current cached instance, so
    ``from config import settings`` consumers see fresh values after
    :func:`reload` is called (typically only in tests).
    """

    def __getattr__(self, name: str) -> Any:
        return getattr(_get(), name)

    def __repr__(self) -> str:
        return repr(_get())


if TYPE_CHECKING:
    # Tell type checkers `settings` has the Settings interface, while the
    # runtime keeps the proxy so reload() can swap the underlying instance.
    settings: Settings
else:
    settings = _SettingsProxy()


__all__ = ["Settings", "reload", "settings"]
