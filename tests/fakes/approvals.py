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
        # agent id -> the only run user id its own mode applies to (an
        # owner's bypass)
        self.only_for: dict[str, str] = {}
        self.stored_default: ApprovalMode | None = None
        # A read raises this when set (the database is down).
        self.error: Exception | None = None
        # Every agent id the run-time patch read the mode of, in order.
        self.reads: list[str] = []

    def effective_mode(
        self, agent_id: str, user_id: str | None = None
    ) -> EffectiveMode:
        self.reads.append(agent_id)
        return self.modes_of([agent_id], user_id)[agent_id]

    def modes_of(
        self, agent_ids: Iterable[str], user_id: str | None = None
    ) -> dict[str, EffectiveMode]:
        if self.error is not None:
            raise self.error
        default = self.default().mode
        return {
            agent_id: (
                EffectiveMode(self.modes[agent_id], "override")
                if agent_id in self.modes
                and self.only_for.get(agent_id, user_id) == user_id
                else EffectiveMode(default, "default")
            )
            for agent_id in agent_ids
        }

    def set(
        self,
        principal: Principal,
        agent_id: str,
        mode: ApprovalMode,
        only_for: str | None = None,
    ) -> None:
        self.modes[agent_id] = mode
        if only_for is None:
            self.only_for.pop(agent_id, None)
        else:
            self.only_for[agent_id] = only_for

    def clear(self, principal: Principal, agent_id: str) -> None:
        self.modes.pop(agent_id, None)
        self.only_for.pop(agent_id, None)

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
