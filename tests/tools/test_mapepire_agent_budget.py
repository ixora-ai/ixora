"""The shared result budget on agno's real parallel tool-call path.

agno runs every tool call of one model turn at once and keeps each finished
result, the parsed ``Envelope``, until the last call returns. The budget must
bound those live results, not only the calls still reading their replies.

Each test runs a real agno ``Agent`` with a scripted model, the real
``IBMiToolkit`` and Mapepire pool, against a daemon a member runs: for
``ALICE`` it answers every statement with one row estimated at about 40 MiB
parsed; for ``BOB`` with 1,000 rows of 32 columns, like ``QSYS2.SYSTABLES``
(about 10 MiB estimated). Each run's person is ALICE or BOB.
"""

from __future__ import annotations

import asyncio
import base64
import contextvars
import gc
import json
from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from agno.agent import Agent
from agno.models.base import Model
from agno.models.response import ModelResponse
from agno.run.base import RunStatus
from pydantic import SecretStr
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

import agents.tools.ibmi.backends.mapepire as mp_mod
import mapepire.connection as connection_mod
from agents.tools.ibmi.toolkit import IBMiToolkit
from connections.service import ConnectionTarget
from mapepire import DaemonServer, close_all_pools
from runtime.resolve import Resolved

# One row of 32,768 one-key objects: about 256 KiB on the wire, estimated at
# about 40 MiB once parsed, so about 39 MiB of it is borrowed.
WIDE_ROW = '[{"r":[' + ",".join(['{"A":1}'] * 32768) + "]}]"
# 1,000 rows of 32 columns, as SELECT * FROM QSYS2.SYSTABLES returns them.
BOB_ROWS = json.dumps(
    [{f"COLUMN_{i:02d}": f"QGPL VALUE {i:02d}" for i in range(32)}] * 1000
)
TOO_LARGE = "RUNTIME_RESULT_TOO_LARGE"


def _held() -> int:
    return int(connection_mod._budget_used)


def _share(person: str) -> int:
    return int(connection_mod._share_used.get(person, 0))


# The person whose request runs an agent: what the backend reads through
# runtime.resolve.acting_principal.
_PERSON: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "person", default=None
)


async def _run(person: str, agent: Agent) -> Any:
    _PERSON.set(person)  # this task's context, which agno's tasks copy
    return await agent.arun("go")


async def _held_after_a_turn() -> int:
    """The budget once the loop has run the gather's done callbacks, which
    hold the finished results for one turn after ``arun`` returns."""
    await asyncio.sleep(0)
    return _held()


class _Daemon:
    """Answers ``ALICE`` with :data:`WIDE_ROW`, ``BOB`` with :data:`BOB_ROWS`.
    ALICE's ``gate_at``-th statement waits for ``gate``."""

    def __init__(self) -> None:
        self.port = 0
        self.gate = asyncio.Event()
        self.gate_at = 0
        self.alice_statements = 0

    async def handler(self, ws: ServerConnection) -> None:
        assert ws.request is not None
        basic = ws.request.headers["Authorization"].split()[1]
        user = base64.b64decode(basic).decode().split(":")[0]
        try:
            async for raw in ws:
                msg = json.loads(raw)
                kind = msg["type"]
                if kind == "exit":
                    await ws.send(json.dumps({"id": msg["id"], "success": True}))
                    await ws.close()
                    return
                if kind in ("sql", "prepare_sql_execute"):
                    rows = BOB_ROWS
                    if user == "ALICE":
                        rows = WIDE_ROW
                        self.alice_statements += 1
                        if self.alice_statements == self.gate_at:
                            await self.gate.wait()
                    await ws.send(
                        '{"id":"%s","success":true,"has_results":true,'
                        '"is_done":true,"data":%s}' % (msg["id"], rows)
                    )
                else:
                    await ws.send(
                        json.dumps({"id": msg["id"], "success": True, "job": "1/Q/J"})
                    )
        except ConnectionClosed:
            pass


def _target(daemon: _Daemon, user: str, number: int) -> ConnectionTarget:
    return ConnectionTarget(
        connection_id=UUID(int=number),
        name=f"{user.lower()}@dev",
        user=user,
        system_name="DEV",
        server=DaemonServer(
            host="127.0.0.1",
            port=daemon.port,
            user=user,
            password=SecretStr("pw"),
            tls=False,
        ),
        jdbc_options={"access": "read call"},
        access="read call",
        pool_key=f"conn:{UUID(int=number)}:v1",
        owner="test",
    )


class _Scripted(Model):
    """Calls the tools of each scripted turn, then answers ``DONE``; a turn
    that is an exception is raised instead."""

    def __init__(self, script: list[Any]) -> None:
        super().__init__(id="scripted", name="Scripted", provider="Scripted")
        self.script = script

    def _next(self) -> ModelResponse:
        if not self.script:
            return ModelResponse(role="assistant", content="DONE")
        turn = self.script.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return ModelResponse(
            role="assistant",
            tool_calls=[
                {
                    "id": f"call_{uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for name, args in turn
            ],
        )

    def invoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    async def ainvoke(self, *args: Any, **kwargs: Any) -> ModelResponse:
        return self._next()

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Iterator[ModelResponse]:
        yield self._next()

    async def ainvoke_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ModelResponse]:
        yield self._next()

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]

    def _parse_provider_response_delta(self, response: Any) -> ModelResponse:
        return response  # type: ignore[no-any-return]


@pytest.fixture
async def daemon(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Daemon]:
    fake = _Daemon()
    async with serve(fake.handler, "127.0.0.1", 0, compression=None) as server:
        fake.port = next(iter(server.sockets)).getsockname()[1]
        targets = {"alice": _target(fake, "ALICE", 1), "bob": _target(fake, "BOB", 2)}

        def resolve(agent: Any, tool_name: str | None, **_: Any) -> Resolved:
            return Resolved(targets[agent.id], "binding")

        monkeypatch.setattr(mp_mod, "resolve_target", resolve)
        monkeypatch.setattr(
            mp_mod,
            "acting_principal",
            lambda: (
                None if _PERSON.get() is None else SimpleNamespace(id=_PERSON.get())
            ),
        )
        try:
            yield fake
        finally:
            fake.gate.set()
            await close_all_pools()
    gc.collect()
    assert _held() == 0


def _agent(person: str, script: list[Any]) -> Agent:
    return Agent(id=person, model=_Scripted(script), tools=[IBMiToolkit()])


def _results(run: Any) -> list[str]:
    return [str(t.result) for t in run.tools or [] if t.result is not None]


LIST_SCHEMAS = ("list_schemas", {})


async def test_parallel_tool_calls_stop_at_the_budget(daemon: _Daemon) -> None:
    """16 calls in one turn: agno keeps every finished result until the last
    returns, so 3 fit in Alice's 128 MiB share (39 MiB each) and the rest are
    told to run again later."""
    run = await _run("alice", _agent("alice", [[LIST_SCHEMAS] * 16]))
    results = _results(run)
    refused = [r for r in results if TOO_LARGE in r]
    assert len(results) == 16
    assert refused
    assert "your other queries" in refused[0]
    assert "run it again" in refused[0]
    assert len(results) - len(refused) <= 3
    # The run is over and its output (strings) is still referenced here:
    # every parsed result is freed.
    assert await _held_after_a_turn() == 0


async def test_another_persons_query_runs_while_one_persons_share_is_full(
    daemon: _Daemon,
) -> None:
    """Review R4: Alice's turn holds her whole share; Bob's ordinary 1,000-row
    catalog result (about 10 MiB estimated) still runs. Under one shared
    budget, Alice's results held 507 of its 512 MiB and Bob's was refused."""
    daemon.gate_at = 15  # 14 statements answer; the 15th waits
    alice = asyncio.create_task(_run("alice", _agent("alice", [[LIST_SCHEMAS] * 15])))
    share = connection_mod.RESULT_SHARE_BYTES
    for _ in range(500):
        if daemon.alice_statements >= 15 and _held() > share - 40 * 2**20:
            break
        await asyncio.sleep(0.01)
    assert _held() > share - 40 * 2**20  # Alice's results agno still holds
    bob = await _run("bob", _agent("bob", [[LIST_SCHEMAS]]))
    assert TOO_LARGE not in _results(bob)[0]
    assert "QGPL VALUE" in _results(bob)[0]
    daemon.gate.set()
    run = await alice
    assert any(TOO_LARGE in r for r in _results(run))
    assert await _held_after_a_turn() == 0


@pytest.mark.parametrize("ending", ["error", "cancel", "pause"])
async def test_the_budget_comes_back_however_the_run_ends(
    daemon: _Daemon, ending: str
) -> None:
    if ending == "error":
        script: list[Any] = [[LIST_SCHEMAS] * 4, RuntimeError("model failed")]
        run = await _run("alice", _agent("alice", script))
        assert run.status == RunStatus.error
        # The error's traceback keeps the tool phase's frames, and their
        # results, in a reference cycle: they are live until the cyclic GC
        # frees them, and the budget counts them until then.
        gc.collect()
    elif ending == "cancel":
        daemon.gate_at = 4
        task = asyncio.create_task(_run("alice", _agent("alice", [[LIST_SCHEMAS] * 4])))
        for _ in range(500):
            if _held() > 0 and daemon.alice_statements >= 4:
                break
            await asyncio.sleep(0.01)
        assert _held() > 0
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        confirm = ("validate_and_run_sql", {"statement": "SELECT 1 FROM T"})
        run = await _run("alice", _agent("alice", [[LIST_SCHEMAS] * 3 + [confirm]]))
        assert run.status == RunStatus.paused
        assert len([r for r in _results(run) if "ok" in r]) == 3
    assert await _held_after_a_turn() == 0
