"""A schedule older than its owner never fires (``app._schedule_owner``, F29)."""

from __future__ import annotations

from typing import Any

import pytest
from agno.db.schemas.scheduler import Schedule
from agno.scheduler.executor import ScheduleExecutor

import app._schedule_owner  # noqa: F401  (the patch)
import auth.principals as principals_mod

OWNER_SINCE = 1_800_000_000


class _Owners:
    def owner_since(self, owner: str) -> int | None:
        return {"alice": OWNER_SINCE, "sa:ci": OWNER_SINCE}.get(owner)


@pytest.fixture
def executor(monkeypatch: pytest.MonkeyPatch) -> tuple[ScheduleExecutor, list[str]]:
    monkeypatch.setattr(principals_mod, "get_principal_service", _Owners)
    fired: list[str] = []
    executor = ScheduleExecutor("http://127.0.0.1:1", "internal")

    async def request(_client: Any, _method: str, url: str, *_: Any) -> dict[str, Any]:
        fired.append(url)
        return {"status": "success"}

    monkeypatch.setattr(executor, "_simple_request", request)
    return executor, fired


def _schedule(owner: str | None, created_at: int) -> Schedule:
    return Schedule(
        id="s1",
        name="s1",
        cron_expr="* * * * *",
        endpoint="/connections",
        method="POST",
        user_id=owner,
        created_at=created_at,
    )


@pytest.mark.parametrize("owner", ["alice", "sa:ci"])
async def test_a_schedule_older_than_its_owner_is_refused(
    executor: tuple[ScheduleExecutor, list[str]], owner: str
) -> None:
    """A removed user's late schedule cannot fire as the next holder of the
    name (or of the freed ``sa:<name>`` account)."""
    runner, fired = executor
    with pytest.raises(ValueError, match="predates its owner"):
        await runner._call_endpoint(_schedule(owner, OWNER_SINCE - 1))
    assert fired == []


@pytest.mark.parametrize(
    ("owner", "created_at"),
    [
        ("alice", OWNER_SINCE),  # the owner's own, in the same second
        ("alice", OWNER_SINCE + 60),
        ("nobody", 0),  # no such owner: the caller middleware refuses it
        (None, 0),  # unowned
    ],
)
async def test_other_schedules_fire(
    executor: tuple[ScheduleExecutor, list[str]], owner: str | None, created_at: int
) -> None:
    runner, fired = executor
    await runner._call_endpoint(_schedule(owner, created_at))
    assert fired == ["http://127.0.0.1:1/connections"]
