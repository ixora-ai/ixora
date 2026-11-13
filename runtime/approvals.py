"""The approval mode: whether an agent's confirmation-required tools pause for
approval (``confirm``) or run without pausing (``bypass``).

An agent's mode resolves in this order:

1. The agent's own setting (``PUT /agents/{id}/approval-mode``), stored in
   ``ixora.agent_wiring.approval_mode`` (rule ``override``). A ``bypass`` that
   the agent's owner set, not an admin, applies only to the owner's own runs
   (``approval_for`` holds the owner's run user id): the owner cannot remove
   the pause from another person's runs, which use that person's IBM i
   profile when the binding allows override. Every other run skips it.
2. The instance default (``PUT /approval-mode``), stored in
   ``ixora.runtime_settings`` under :data:`APPROVAL_MODE_KEY` (rule
   ``default``).
3. :data:`BUILTIN_MODE`, ``confirm`` (rule ``default``, source ``builtin``).

The mode is read from the database when an agent run starts or continues
(:func:`effective_mode`, called by :mod:`app._approval_mode`), with no cache,
so a change applies to the next run in every process. A stored value that is
not a known mode resolves to ``confirm``; so does a failed read.

The modes are :data:`ApprovalMode`; a new one is added there. ``bypass``
covers plain tool confirmations only (agno's ``requires_confirmation``): see
:mod:`app._approval_mode` for what it leaves in place.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any, Literal, NamedTuple, get_args

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection, Engine

from auth.principals import Principal
from db.engine import get_engine
from db.tables import agent_wiring, runtime_settings

logger = logging.getLogger(__name__)

ApprovalMode = Literal["confirm", "bypass"]
ApprovalRule = Literal["override", "default"]
DefaultSource = Literal["api", "builtin"]

MODES: tuple[str, ...] = get_args(ApprovalMode)
BUILTIN_MODE: ApprovalMode = "confirm"
# The ``ixora.runtime_settings`` key of the instance default.
APPROVAL_MODE_KEY = "approval_mode"


class EffectiveMode(NamedTuple):
    """The mode an agent runs with and the rule that chose it."""

    mode: ApprovalMode
    rule: ApprovalRule


class DefaultMode(NamedTuple):
    """The instance default and where it comes from."""

    mode: ApprovalMode
    source: DefaultSource


def _known(value: Any) -> ApprovalMode:
    """A stored value as a mode: an unknown one is ``confirm``."""
    return value if value in MODES else BUILTIN_MODE  # type: ignore[return-value]


def _read_default(db: Connection) -> DefaultMode:
    value = db.execute(
        select(runtime_settings.c.value).where(
            runtime_settings.c.key == APPROVAL_MODE_KEY
        )
    ).scalar_one_or_none()
    if value is None:
        return DefaultMode(BUILTIN_MODE, "builtin")
    mode = value.get("mode") if isinstance(value, Mapping) else None
    return DefaultMode(_known(mode), "api")


class ApprovalWiring:
    """Read and change the approval mode of agents and of the instance."""

    def __init__(self, engine: Engine | None = None) -> None:
        self._engine = engine

    def _db(self) -> Engine:
        return self._engine or get_engine()

    def effective_mode(
        self, agent_id: str, user_id: str | None = None
    ) -> EffectiveMode:
        """The mode the agent runs with now for a run by ``user_id``
        (:meth:`modes_of`)."""
        return self.modes_of([agent_id], user_id)[agent_id]

    def modes_of(
        self, agent_ids: Iterable[str], user_id: str | None = None
    ) -> dict[str, EffectiveMode]:
        """The mode of each agent for a run by ``user_id`` (agno's run
        ``user_id``), by agent id: its own setting, else the instance default.
        An owner's ``bypass`` (``approval_for`` set) counts only when
        ``user_id`` is that owner. One connection, two queries, whatever the
        number."""
        wanted = list(agent_ids)
        with self._db().connect() as db:
            default = _read_default(db).mode
            rows = (
                db.execute(
                    select(
                        agent_wiring.c.agent_id,
                        agent_wiring.c.approval_mode,
                        agent_wiring.c.approval_for,
                    ).where(
                        agent_wiring.c.agent_id.in_(wanted),
                        agent_wiring.c.approval_mode.is_not(None),
                    )
                ).all()
                if wanted
                else []
            )
        overrides: dict[str, Any] = {
            agent_id: mode
            for agent_id, mode, only_for in rows
            if only_for is None or only_for == user_id
        }
        return {
            agent_id: (
                EffectiveMode(_known(overrides[agent_id]), "override")
                if agent_id in overrides
                else EffectiveMode(default, "default")
            )
            for agent_id in wanted
        }

    def set(
        self,
        principal: Principal,
        agent_id: str,
        mode: ApprovalMode,
        only_for: str | None = None,
    ) -> None:
        """Set the agent's own mode; it applies from the agent's next run.
        ``only_for`` limits it to runs by that user id (an owner's
        ``bypass``); ``None`` applies it to every run."""
        upsert = insert(agent_wiring).values(
            agent_id=agent_id,
            approval_mode=mode,
            approval_set_by=principal.id,
            approval_set_at=func.now(),
            approval_for=only_for,
        )
        with self._db().begin() as db:
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=[agent_wiring.c.agent_id],
                    set_={
                        "approval_mode": upsert.excluded.approval_mode,
                        "approval_set_by": upsert.excluded.approval_set_by,
                        "approval_set_at": upsert.excluded.approval_set_at,
                        "approval_for": upsert.excluded.approval_for,
                    },
                )
            )
        logger.info(
            "Approval mode of agent %s set to %s by %s", agent_id, mode, principal.name
        )

    def clear(self, principal: Principal, agent_id: str) -> None:
        """Drop the agent's own mode: the instance default applies again. The
        model override (``runtime.models``) stays: the row goes only when it
        holds nothing else."""
        with self._db().begin() as db:
            cleared = db.execute(
                update(agent_wiring)
                .where(
                    agent_wiring.c.agent_id == agent_id,
                    agent_wiring.c.approval_mode.is_not(None),
                )
                .values(
                    approval_mode=None,
                    approval_set_by=None,
                    approval_set_at=None,
                    approval_for=None,
                )
            ).rowcount
            db.execute(
                delete(agent_wiring).where(
                    agent_wiring.c.agent_id == agent_id,
                    agent_wiring.c.model.is_(None),
                    agent_wiring.c.approval_mode.is_(None),
                )
            )
        if cleared:
            logger.info(
                "Approval mode of agent %s cleared by %s", agent_id, principal.name
            )

    def default(self) -> DefaultMode:
        """The instance default."""
        with self._db().connect() as db:
            return _read_default(db)

    def set_default(self, principal: Principal, mode: ApprovalMode) -> ApprovalMode:
        """Store the instance default and return the one before it."""
        upsert = insert(runtime_settings).values(
            key=APPROVAL_MODE_KEY,
            value={"mode": mode},
            updated_by=principal.id,
            updated_at=func.now(),
        )
        with self._db().begin() as db:
            previous = _read_default(db).mode
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=[runtime_settings.c.key],
                    set_={
                        "value": upsert.excluded.value,
                        "updated_by": upsert.excluded.updated_by,
                        "updated_at": upsert.excluded.updated_at,
                    },
                )
            )
        logger.info(
            "Default approval mode set to %s (was %s) by %s",
            mode,
            previous,
            principal.name,
        )
        return previous

    def clear_default(self, principal: Principal) -> None:
        """Drop the stored default (a no-op when none is stored): ``confirm``
        applies again."""
        with self._db().begin() as db:
            cleared = db.execute(
                delete(runtime_settings).where(
                    runtime_settings.c.key == APPROVAL_MODE_KEY
                )
            ).rowcount
        if cleared:
            logger.info("Default approval mode cleared by %s", principal.name)


@cache
def get_approval_wiring() -> ApprovalWiring:
    """The process service."""
    return ApprovalWiring()


def effective_mode(agent_id: str, user_id: str | None = None) -> EffectiveMode:
    """The mode the agent runs with now for a run by ``user_id``, read from
    the database."""
    return get_approval_wiring().effective_mode(agent_id, user_id)
