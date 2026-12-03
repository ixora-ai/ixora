"""A stand-in for agno's audit sink that keeps every event."""

from __future__ import annotations

from agno.os.authz.audit import AuditEvent, AuditSink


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
        (``no_scopes_required``) is left out, as ``auth.audit`` drops it."""
        return [
            (
                e.action,
                e.actor,
                e.target,
                e.metadata["required"],
                e.metadata.get("reason"),
            )
            for e in self.events
            if e.action.startswith("access.")
            and e.metadata.get("reason") != "no_scopes_required"
        ]
