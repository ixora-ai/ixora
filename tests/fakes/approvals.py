"""The approval-mode service (:class:`runtime.approvals.ApprovalWiring`) in
memory. Its database behaviour is covered in
``tests/integration/test_approval_mode.py``."""

from __future__ import annotations

from collections.abc import Iterable

from auth.principals import Principal
from runtime.approvals import (
    BUILTIN_MODE,
    ApprovalMode,
    DefaultMode,
    EffectiveMode,
)


class FakeApprovals:
    def __init__(self) -> None:
        # agent id -> its own mode
        self.modes: dict[str, ApprovalMode] = {}
        self.stored_default: ApprovalMode | None = None
        # A read raises this when set (the database is down).
        self.error: Exception | None = None
        # Every agent id the run-time patch read the mode of, in order.
        self.reads: list[str] = []

    def effective_mode(self, agent_id: str) -> EffectiveMode:
        self.reads.append(agent_id)
        return self.modes_of([agent_id])[agent_id]

    def modes_of(self, agent_ids: Iterable[str]) -> dict[str, EffectiveMode]:
        if self.error is not None:
            raise self.error
        default = self.default().mode
        return {
            agent_id: (
                EffectiveMode(self.modes[agent_id], "override")
                if agent_id in self.modes
                else EffectiveMode(default, "default")
            )
            for agent_id in agent_ids
        }

    def set(self, principal: Principal, agent_id: str, mode: ApprovalMode) -> None:
        self.modes[agent_id] = mode

    def clear(self, principal: Principal, agent_id: str) -> None:
        self.modes.pop(agent_id, None)

    def default(self) -> DefaultMode:
        if self.stored_default is None:
            return DefaultMode(BUILTIN_MODE, "builtin")
        return DefaultMode(self.stored_default, "api")

    def set_default(self, principal: Principal, mode: ApprovalMode) -> ApprovalMode:
        previous = self.default().mode
        self.stored_default = mode
        return previous

    def clear_default(self, principal: Principal) -> None:
        self.stored_default = None
