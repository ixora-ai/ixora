"""The IBM i toolkit's own gates under the ``bypass`` approval mode
(``app._approval_mode``): an agent run with a scripted model, the real
``IBMiToolkit``, and the Mapepire pool and connection resolver faked as in
``test_mapepire_backend.py``.

``bypass`` removes the pause before ``validate_and_run_sql`` runs, never the
read-only gate inside it: a data change is refused before any round trip.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from agno.agent import Agent
from agno.run.base import RunStatus

import agents.tools.ibmi.backends.mapepire as mp_mod
import app._approval_mode  # noqa: F401 — installs the run-time patch
from agents.tools.ibmi import IBMiToolkit
from agents.tools.ibmi.envelope import PREFLIGHT_READ_ONLY_VIOLATION
from app._approval_mode import METADATA_KEY
from runtime.agents import SURFACE_KEY
from tests.fakes.approvals import FakeApprovals
from tests.tools.test_mapepire_backend import _FakePool, _Resolver
from tests.unit.test_approval_mode import _Scripted


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> _FakePool:
    monkeypatch.setattr(mp_mod, "resolve_target", _Resolver())
    fake = _FakePool()
    monkeypatch.setattr(mp_mod, "get_pool", lambda server, **kw: fake)
    return fake


def _agent(statement: str) -> Agent:
    return Agent(
        id="order-holds",
        tools=[IBMiToolkit(enable_yaml_tools=False)],
        model=_Scripted([[("validate_and_run_sql", {"statement": statement})]]),
        dependencies={SURFACE_KEY: "sha256:x"},
    )


async def test_bypass_keeps_the_read_only_sql_gate(
    pool: _FakePool, approval_modes: FakeApprovals
) -> None:
    approval_modes.modes["order-holds"] = "bypass"

    out = await _agent("DELETE FROM ACMEDEV.ORDERS").arun("go")

    assert out.status == RunStatus.completed
    assert "validate_and_run_sql" in out.metadata[METADATA_KEY]["tools"]
    [call] = [t for t in out.tools if t.tool_name == "validate_and_run_sql"]
    assert json.loads(str(call.result))["error"]["code"] == (
        PREFLIGHT_READ_ONLY_VIOLATION
    )
    assert pool.calls == []


async def test_bypass_runs_a_read_without_pausing(
    pool: _FakePool, approval_modes: FakeApprovals
) -> None:
    approval_modes.modes["order-holds"] = "bypass"

    out = await _agent("SELECT * FROM ACMEDEV.ORDERS").arun("go")

    assert out.status == RunStatus.completed
    assert [sql for sql, _ in pool.calls] == ["SELECT * FROM ACMEDEV.ORDERS"]


async def test_confirm_pauses_before_the_read(
    pool: _FakePool, approval_modes: FakeApprovals
) -> None:
    out: Any = await _agent("SELECT * FROM ACMEDEV.ORDERS").arun("go")

    assert out.status == RunStatus.paused
    assert pool.calls == []
