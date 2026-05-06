"""Explicit lifespan registry for ``ContextBackend`` instances.

Replaces the module-global ``_ACTIVE_PROVIDERS`` list in
``agents.utils.context_provider``. Backends register themselves through
the factory; ``app/factory.py`` iterates the default ``context_registry``
in its FastAPI lifespan to bring everything up at boot and tear it down
at shutdown.

Tests can construct a fresh ``ContextRegistry`` instance to avoid
process-wide state leaking between cases.
"""

from __future__ import annotations

import asyncio

from agno.context import ContextBackend


class ContextRegistry:
    """Holds the backends that share the FastAPI lifespan.

    ``register`` is idempotent — re-registering the same backend instance
    is a no-op. The lifespan helpers use ``gather(return_exceptions=True)``
    so one stuck backend never blocks the others; failures are surfaced
    by each backend's own logging.
    """

    def __init__(self) -> None:
        self._backends: list[ContextBackend] = []

    def register(self, backend: ContextBackend) -> ContextBackend:
        if backend not in self._backends:
            self._backends.append(backend)
        return backend

    def backends(self) -> list[ContextBackend]:
        """Snapshot — mutating the returned list does not affect the registry."""
        return list(self._backends)

    async def asetup_all(self) -> None:
        if not self._backends:
            return
        await asyncio.gather(
            *(b.asetup() for b in self._backends), return_exceptions=True
        )

    async def aclose_all(self) -> None:
        if not self._backends:
            return
        await asyncio.gather(
            *(b.aclose() for b in self._backends), return_exceptions=True
        )


# Process-default instance. Production code (factory + lifespan) uses this;
# tests construct their own ``ContextRegistry`` for isolation.
context_registry = ContextRegistry()
