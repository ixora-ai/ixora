"""Per-request auth state for code that has no ``Request`` (tools, services).

The caller middleware (:mod:`auth.caller`) sets :data:`current_principal` and
:data:`client_ip` for the life of each request; outside a request they are
``None``.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # auth.principals writes audit rows, which read these
    from auth.principals import Principal

current_principal: ContextVar[Principal | None] = ContextVar(
    "current_principal", default=None
)
# The request's client address (uvicorn applies FORWARDED_ALLOW_IPS), for the
# auth audit trail.
client_ip: ContextVar[str | None] = ContextVar("client_ip", default=None)
