"""A stand-in for agno's audit sink that keeps every event."""

from __future__ import annotations

from agno.os.authz.audit import AuditEvent, AuditSink

from auth.audit import ANY_CALLER, is_passthrough


class RecordingSink(AuditSink):
    """An audit sink that keeps every event, as agno's gates and ixora's
    middleware write it. Put it on ``app.state.authz_audit``, where AgentOS
    puts the sink of ``Authorization(audit=...)``."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)

    async def arecord(self, event: AuditEvent) -> None:
        self.record(event)

    def decisions(self) -> list[tuple[str, str | None, str, list[str], str | None]]:
        """``(action, actor, target, required, reason)`` of each decision the
        real sink keeps: agno's passthrough row for a route it maps to no scope
        is left out, as ``auth.audit`` drops it, and so is ixora's own mark on
        a row that needs no scope, which is never stored."""
        return [
            (
                e.action,
                e.actor,
                e.target,
                e.metadata["required"],
                None if (r := e.metadata.get("reason")) == ANY_CALLER else r,
            )
            for e in self.events
            if e.action.startswith("access.") and not is_passthrough(e)
        ]
