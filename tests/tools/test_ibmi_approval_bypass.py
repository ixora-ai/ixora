"""The IBM i toolkit's own gates under the ``bypass`` approval mode
(``app._approval_mode``): an agent run with a scripted model, the real
``IBMiToolkit``, and the Mapepire pool and connection resolver faked as in
``test_mapepire_backend.py``.

``bypass`` removes the pause before ``validate_and_run_sql`` runs. The
statement gate inside it follows the connection's access, as under
``confirm``: ``read only`` refuses a CALL and a data change, ``read call``
refuses a data change and lets a CALL through (``QSYS2.QCMDEXC`` included),
``all`` lets any statement through. ``docs/agents.md`` documents what runs
without a person seeing it.
"""

from __future__ import annotations

import json
from typing import Any

from dataclasses import replace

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
from tests.tools.test_mapepire_backend import TARGET, _FakePool, _Resolver
from tests.unit.test_approval_mode import _Scripted


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> _Resolver:
    fake = _Resolver()
    monkeypatch.setattr(mp_mod, "resolve_target", fake)
    return fake


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch, resolver: _Resolver) -> _FakePool:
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


QCMDEXC = "CALL QSYS2.QCMDEXC('DLTLIB LIB(ACMEDEV)')"


@pytest.mark.parametrize(
    ("access", "statement", "runs"),
    [
        ("read only", QCMDEXC, False),
        ("read call", QCMDEXC, True),
        ("all", "DELETE FROM ACMEDEV.ORDERS", True),
    ],
)
async def test_under_bypass_the_statement_gate_follows_the_connections_access(
    pool: _FakePool,
    resolver: _Resolver,
    approval_modes: FakeApprovals,
    access: str,
    statement: str,
    runs: bool,
) -> None:
    resolver.target = replace(TARGET, access=access)
    approval_modes.modes["order-holds"] = "bypass"

    out = await _agent(statement).arun("go")

    assert out.status == RunStatus.completed
    assert [sql for sql, _ in pool.calls] == ([statement] if runs else [])


async def test_a_code_team_leader_runs_a_read_without_pausing_under_a_bypass_default(
    pool: _FakePool, approval_modes: FakeApprovals, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A code-defined team whose leader holds the IBM i toolkit: under an instance
    default of ``bypass`` its ``validate_and_run_sql`` runs without pausing,
    so Ixora Assistant has no ``continue_paused_run`` to ask."""
    from agno.team import Team

    import runtime.agents as agents_mod

    monkeypatch.setattr(agents_mod, "_code_components", {})
    team = Team(
        id="ops-team",
        members=[Agent(id="ops-agent", model=_Scripted([]))],
        tools=[IBMiToolkit(enable_yaml_tools=False)],
        model=_Scripted(
            [[("validate_and_run_sql", {"statement": "SELECT * FROM ACMEDEV.ORDERS"})]]
        ),
    )
    agents_mod.register_code_components([], [team], [])
    approval_modes.stored_default = "bypass"

    out: Any = await team.arun("go")

    assert out.status == RunStatus.completed, out
    assert [sql for sql, _ in pool.calls] == ["SELECT * FROM ACMEDEV.ORDERS"]
    assert "validate_and_run_sql" in out.metadata[METADATA_KEY]["tools"]
