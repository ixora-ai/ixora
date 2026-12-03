"""Per-request auth state for code that has no ``Request`` (tools, services).

The caller middleware (:mod:`auth.caller`) sets :data:`current_principal` and
:data:`client_ip` for the life of each request; outside a request they are
``None``. :data:`interface_run` is set for the life of a run that a chat
interface started (:mod:`interfaces.slack`), which has no request principal;
:func:`interface_origin` also finds such a run in agno's durable queue worker.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # auth.principals writes audit rows, which read these
    from auth.principals import Principal

current_principal: ContextVar[Principal | None] = ContextVar(
    "current_principal", default=None
)
# The request's client address (uvicorn applies FORWARDED_ALLOW_IPS), for the
# auth audit trail.
client_ip: ContextVar[str | None] = ContextVar("client_ip", default=None)
# The chat interface a run came in through (``"slack"``), else ``None``. Such a
# run has no caller: its tool calls use bindings only (runtime.resolve).
interface_run: ContextVar[str | None] = ContextVar("interface_run", default=None)

# The claim that marks the authority agno built for a chat interface's sender.
INTERFACE_CLAIM = "ixora_interface"


def mark_interface(authority: Any, interface: str) -> None:
    """Mark the current run, and ``authority`` (agno's, for the sender) when
    there is one, as started through chat ``interface``. agno saves an
    authority's claims on a durable queue ticket and on the work the run
    starts (a background run, a schedule, a Company Task), so the mark
    reaches the queue worker, which :data:`interface_run` does not."""
    interface_run.set(interface)
    claims = getattr(getattr(authority, "context", None), "claims", None)
    if isinstance(claims, dict):
        claims[INTERFACE_CLAIM] = interface


def interface_origin() -> str | None:
    """The chat interface the current run came in through, or was started
    from, else ``None``: :data:`interface_run` in the process that took the
    message, the mark on agno's authority (:func:`mark_interface`) in the
    durable queue worker."""
    here = interface_run.get()
    if here is not None:
        return here
    from agno.run.authorization import current_authorization

    claims = getattr(getattr(current_authorization(), "context", None), "claims", None)
    found = claims.get(INTERFACE_CLAIM) if isinstance(claims, dict) else None
    return found if isinstance(found, str) else None
