"""Tool-result offloading for manifest agents (:mod:`filesystems.offload`),
on a SQLite database standing in for the OS one: which tools a store
offloads, that agno's model layer asks it by the names the agent's tools
carry, that a payload is stored masked, and that a team member keeps its
store."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from agno.agent import Agent
from agno.db.sqlite import SqliteDb
from agno.fs import FileSystem
from agno.models.base import Model
from agno.offload.store import ResultStore
from agno.offload.tools import get_read_result_function
from agno.run.base import RunContext
from agno.team import Team
from agno.tools.function import Function, FunctionCall

from filesystems import masking
from db.redacted import mask_results, tool_result_row
from filesystems.offload import ManifestResultStore, store_for
from vault import redact

BIG = "row\n" * 50  # 200 characters, past a threshold of 100
SECRET = "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwx\n" * 5
RUN = RunContext(run_id="run-1", session_id="session-1", user_id="devuser@acmedev")


@pytest.fixture(autouse=True)
def installed() -> Iterator[None]:
    """The file masking installed for one test, and agno's methods put back."""
    saved = {name: FileSystem.__dict__[name] for name in masking._METHODS}
    masking.install()
    yield
    for name, method in saved.items():
        setattr(FileSystem, name, method)
    if hasattr(FileSystem, masking._PATCHED):
        delattr(FileSystem, masking._PATCHED)


@pytest.fixture
def db(tmp_path: Path) -> SqliteDb:
    return SqliteDb(db_file=str(tmp_path / "os.db"))


def _store(
    db: SqliteDb, default: bool, tools: list[str], yaml_tools: Sequence[str] = ()
) -> ManifestResultStore:
    return ManifestResultStore(
        default=default, tools=tools, yaml_tools=yaml_tools, threshold_chars=100
    ).bound(db)


def _result(
    store: ResultStore,
    name: str,
    output: str,
    args: dict[str, Any] | None = None,
    run: RunContext = RUN,
) -> str:
    """What agno's model layer puts in the transcript for one tool call."""
    function = Function(name=name)
    function._run_context = run
    call = FunctionCall(function=function, arguments=args or {}, call_id=f"c-{name}")
    return Model._substitute_tool_result(Model, store, call, True, output)  # type: ignore[arg-type]


def _stored(output: str) -> bool:
    return output.startswith("<result id=") and "read_result(" in output


# -- the masking finding -----------------------------------------------------


def test_agnos_own_store_writes_its_payload_masked(db: SqliteDb) -> None:
    """agno writes a payload through ``FileSystem.write`` / ``awrite``
    (agno/offload/store.py, ``offload`` and ``aoffload``), which
    :mod:`filesystems.masking` masks."""
    store = ResultStore(threshold_chars=100).bound(db)
    ref = store.offload(
        session_id="s",
        run_id="r",
        tool_call_id="c1",
        tool_name="t",
        tool_args={},
        output=SECRET,
    )
    aref = asyncio.run(
        store.aoffload(
            session_id="s",
            run_id="r",
            tool_call_id="c2",
            tool_name="t",
            tool_args={},
            output=SECRET,
        )
    )

    for result in (ref, aref):
        payload = store.payload(result.result_id)
        assert "sk-abcdef" not in payload
        assert "OPENAI_API_KEY=********" in payload


def test_the_manifest_store_masks_the_runs_own_sensitive_values(db: SqliteDb) -> None:
    value = "Hold-Reason-7f3a9c"
    redact.register_sensitive(value, principal=RUN.user_id, run_id=RUN.run_id)
    store = _store(db, True, [])

    envelope = _result(store, "list_orders", f"reason {value}\n" + BIG)

    [ref] = store.live_ids(RUN.session_id)
    assert _stored(envelope)
    assert value not in store.payload(ref.result_id)
    # agno's plain store masks the credential shapes, not a run's values.
    plain = ResultStore(threshold_chars=100).bound(db)
    plain_ref = plain.offload(
        session_id="other",
        run_id=RUN.run_id,
        tool_call_id="c",
        tool_name="t",
        tool_args={},
        output=f"reason {value}\n" + BIG,
        user_id=RUN.user_id,
    )
    assert value in plain.payload(plain_ref.result_id)


class MaskingDb(SqliteDb):
    """A SQLite database that writes an index row as ``RedactingPostgresDb``
    does (:func:`db.redacted.tool_result_row`)."""

    def upsert_tool_result(self, row: dict[str, Any]) -> None:
        super().upsert_tool_result(tool_result_row(row))


@pytest.mark.usefixtures("empty_redaction_registry")
def test_a_value_inside_an_identifier_leaves_the_row_readable(
    tmp_path: Path,
) -> None:
    """Only the preview of an index row is masked: a sensitive value that is
    part of the session id, the user id or the payload path keeps them."""
    run = RunContext(
        run_id="run-1", session_id="orders-review-2026", user_id="devuser@acmedev"
    )
    for value in ("devuser", "review", "results"):
        redact.register_sensitive(value, principal=run.user_id, run_id=run.run_id)
    db = MaskingDb(db_file=str(tmp_path / "os.db"))
    store = _store(db, True, [])

    envelope = _result(store, "list_orders", "payload\n" + BIG, run=run)

    result_id = envelope.split('id="')[1].split('"')[0]
    row = db.get_tool_result(result_id)
    assert row is not None
    assert (row["session_id"], row["user_id"]) == (run.session_id, run.user_id)
    assert "orders-review-2026" in row["namespace"]
    assert row["path"].startswith("results/")

    class Owner:
        _result_store = store

    page = get_read_result_function(Owner(), run).entrypoint(result_id)  # type: ignore[misc]
    assert "payload" in page

    db._cascade_tool_results([run.session_id])
    assert db.get_tool_result(result_id) is None
    assert store._fs_for_row(row).read(row["path"]) is None


@pytest.mark.usefixtures("empty_redaction_registry")
def test_a_value_passed_after_a_result_is_stored_is_masked_when_the_run_ends(
    tmp_path: Path,
) -> None:
    db = MaskingDb(db_file=str(tmp_path / "os.db"))
    store = _store(db, True, [])
    early, late = "Early-Value-91c2", "Late-Value-4be7"
    redact.register_sensitive(early, principal=RUN.user_id, run_id=RUN.run_id)

    _result(store, "list_orders", f"{early} {late}\n" + BIG)
    [ref] = store.live_ids(RUN.session_id)
    assert late in store.payload(ref.result_id)

    redact.register_sensitive(late, principal=RUN.user_id, run_id=RUN.run_id)
    mask_results(db, RUN.session_id, {RUN.run_id}, RUN.user_id)

    payload = store.payload(ref.result_id)
    row = db.get_tool_result(ref.result_id)
    assert row is not None
    assert early not in payload and late not in payload
    assert late not in row["preview"]


# -- which tools offload -----------------------------------------------------


def test_named_tools_only_offload_by_their_agno_names(db: SqliteDb) -> None:
    store = _store(db, False, ["list_orders", "execute_sql"], ["open_holds"])

    assert _stored(_result(store, "list_orders", BIG))
    assert _stored(_result(store, "execute_sql", BIG))
    assert _result(store, "list_tables", BIG) == BIG
    # An IBM i YAML tool runs through a runner, its name in the arguments.
    assert _stored(_result(store, "run_tool", BIG, {"tool_name": "open_holds"}))
    assert _result(store, "run_tool", BIG, {"tool_name": "other"}) == BIG
    assert _result(store, "run_write_tool", BIG, {"tool_name": "other"}) == BIG


def test_every_tool_but_the_opted_out_ones_offloads(db: SqliteDb) -> None:
    store = _store(db, True, ["list_tables"], ["open_holds"])

    assert _stored(_result(store, "list_orders", BIG))
    assert _result(store, "list_tables", BIG) == BIG
    assert _result(store, "run_tool", BIG, {"tool_name": "open_holds"}) == BIG
    assert _stored(_result(store, "run_write_tool", BIG, {"tool_name": "release"}))


def test_a_yaml_tool_and_a_built_in_tool_of_one_name_are_apart(
    db: SqliteDb,
) -> None:
    """An IBM i YAML tool may share a built-in IBM i tool's name."""
    opted_out = _store(db, True, [], ["list_tables"])
    named = _store(db, False, [], ["list_tables"])

    assert _stored(_result(opted_out, "list_tables", BIG))
    assert _result(opted_out, "run_tool", BIG, {"tool_name": "list_tables"}) == BIG
    assert _result(named, "list_tables", BIG) == BIG
    assert _stored(_result(named, "run_tool", BIG, {"tool_name": "list_tables"}))


def test_a_result_past_agnos_size_limit_is_refused_before_it_is_masked(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    from filesystems import offload

    monkeypatch.setattr(offload, "MAX_RESULT_BYTES", 150)
    monkeypatch.setattr(
        offload, "_masked", lambda *_: pytest.fail("masked an oversized result")
    )
    store = _store(db, True, [])

    envelope = _result(store, "list_orders", BIG)

    assert 'stored="false"' in envelope and "too large" in envelope
    assert store.live_ids(RUN.session_id) == []


def test_a_short_result_and_the_read_back_tools_stay_inline(db: SqliteDb) -> None:
    store = _store(db, True, [])

    assert _result(store, "list_orders", "short") == "short"
    assert not store.should_offload("read_result", BIG)


def test_the_async_path_keeps_an_unnamed_runner_inline(db: SqliteDb) -> None:
    store = _store(db, False, [], ["open_holds"])
    kwargs: dict[str, Any] = {
        "session_id": "s",
        "run_id": "r",
        "tool_call_id": "c",
        "tool_name": "run_tool",
        "output": BIG,
    }

    kept = asyncio.run(
        store.aoffload_for_model(**kwargs, tool_args={"tool_name": "other"})
    )
    stored = asyncio.run(
        store.aoffload_for_model(**kwargs, tool_args={"tool_name": "open_holds"})
    )

    assert kept == BIG
    assert _stored(stored)


# -- the marker, agno's binding, a team ------------------------------------------


def test_the_marker_builds_the_store_with_its_settings() -> None:
    store = store_for(
        {
            "default": True,
            "tools": ["list_tables"],
            "yaml_tools": ["open_holds"],
            "threshold_chars": 4000,
            "ttl_seconds": 3600,
        }
    )

    assert store is not None
    assert (store.default, store.tools) == (True, frozenset({"list_tables"}))
    assert store.yaml_tools == frozenset({"open_holds"})
    assert (store.threshold_chars, store.ttl_seconds) == (4000, 3600)
    assert store_for(None) is None


def test_the_agent_runs_the_manifest_store_on_its_db(db: SqliteDb) -> None:
    setting = ManifestResultStore(default=False, tools=["list_orders"])
    agent = Agent(id="sales", db=db, offload_tool_results=setting, telemetry=False)

    store = agent.result_store

    assert isinstance(store, ManifestResultStore)
    assert store is not setting and store.db is db and setting.db is None
    assert store.tools == frozenset({"list_orders"})


def test_a_team_member_keeps_its_store_under_a_leader_without_one(
    db: SqliteDb,
) -> None:
    member = Agent(
        id="sales",
        name="Sales",
        db=db,
        offload_tool_results=ManifestResultStore(default=True),
        telemetry=False,
    )
    team = Team(id="crew", members=[member], db=db, telemetry=False)

    team.initialize_team()
    store = member.result_store

    assert team.result_store is None
    assert isinstance(store, ManifestResultStore) and store.db is db


def test_the_names_the_store_reads_are_the_ones_the_toolkits_give() -> None:
    """The runners take the YAML tool's name as ``tool_name``, and Toolbox
    tools reach agno under their manifest names (no prefix)."""
    import inspect

    from agents.tools.ibmi import IBMiToolkit
    from agents.tools.ibmi.toolkit import YAML_TOOL_RUNNERS
    from toolbox.runtime import ToolboxMCPTools

    functions = IBMiToolkit(name="ibmi").functions
    for name in YAML_TOOL_RUNNERS:
        assert "tool_name" in inspect.signature(functions[name].entrypoint).parameters
    assert ToolboxMCPTools("sales", confirm=[]).tool_name_prefix is None
