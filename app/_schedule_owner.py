"""A schedule older than its owner never fires.

agno keys a schedule's owner by name (``user_id``: a person's name, or
``sa:<account>``). Removing a user deletes their schedules once, then frees the
name; a request that authenticated before the removal can still write a
schedule after that delete. Without this patch, the schedule fired as the next
person or account given that name. The caller middleware sees only the owner's
name, so the check sits where the schedule is in hand: before agno's
``ScheduleExecutor._call_endpoint`` calls the endpoint, a schedule created
before its owner was is refused (the attempt fails). The company schedulers
call it through ``super()``, so they are covered too.

Remove once agno ties a schedule to its owner's identity, not only the name.
"""

from __future__ import annotations

import asyncio
from typing import Any


def _install() -> None:
    from agno.scheduler.executor import ScheduleExecutor

    original = ScheduleExecutor._call_endpoint
    if getattr(original, "_ixora_owner_checked", False):
        return

    async def call_endpoint(self: ScheduleExecutor, schedule: Any) -> Any:
        if schedule.user_id is not None:
            from auth.principals import get_principal_service

            since = await asyncio.to_thread(
                get_principal_service().owner_since, schedule.user_id
            )
            if since is not None and (schedule.created_at or 0) < since:
                raise ValueError(
                    f"Schedule {schedule.id} predates its owner "
                    f"{schedule.user_id!r} and is refused"
                )
        return await original(self, schedule)

    call_endpoint._ixora_owner_checked = True  # type: ignore[attr-defined]
    ScheduleExecutor._call_endpoint = call_endpoint  # type: ignore[method-assign]


_install()
