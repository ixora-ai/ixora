"""Per-request auth state for code that has no ``Request`` (tools, services).

The caller middleware (:mod:`auth.caller`) sets :data:`current_principal` for
the life of each request; outside a request it is ``None``.
"""

from __future__ import annotations

from contextvars import ContextVar

from auth.principals import Principal

current_principal: ContextVar[Principal | None] = ContextVar(
    "current_principal", default=None
)
