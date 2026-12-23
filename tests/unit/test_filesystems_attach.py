"""The file tools a manifest agent gets from ``dependencies.filesystem``
(:mod:`filesystems.attach`), on a SQLite database standing in for the OS one."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from agno.db.sqlite import SqliteDb
from agno.fs import FileSystem
from agno.fs.errors import InvalidPathError
from agno.fs.toolkit import FileSystemTools
from agno.run import RunContext
from agno.tools.company_files import CompanyFileTools
from agno.tools.function import FunctionCall

from config import settings
from filesystems import attach, stores
from runtime.agents import definition_surface


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SqliteDb:
    sqlite = SqliteDb(db_file=str(tmp_path / "os.db"))
    monkeypatch.setattr("db.get_postgres_db", lambda: sqlite)
    monkeypatch.setattr(settings.features, "company", True)
    return sqlite


def _names(toolkit: Any) -> set[str]:
    return set(toolkit.get_functions())


def _no_owner() -> str | None:
    raise AssertionError("the owner is read only for a shared store")


def test_nothing_turned_on_gives_no_tools(db: SqliteDb) -> None:
    assert attach.file_tools({}, "perf-watch", _no_owner) == []


def test_company_read_gives_the_read_tools_only(db: SqliteDb) -> None:
    [toolkit] = attach.file_tools({"company": "read"}, "perf-watch", _no_owner)

    assert isinstance(toolkit, CompanyFileTools)
    assert _names(toolkit) == set(attach.COMPANY_READ_TOOLS)
    assert toolkit.add_instructions and "write_company_file" not in (
        toolkit.instructions or ""
    )


def test_company_read_write_keeps_agnos_tools_without_notes(db: SqliteDb) -> None:
    [toolkit] = attach.file_tools({"company": "read_write"}, "perf-watch", _no_owner)

    assert _names(toolkit) == {
        *attach.COMPANY_READ_TOOLS,
        "write_company_file",
        "save_company_page",
    }
    assert "save_company_page" in toolkit.requires_confirmation_tools


def test_company_off_gives_no_company_tools(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.features, "company", False)

    assert attach.file_tools({"company": "read"}, "perf-watch", _no_owner) == []


@pytest.mark.parametrize(
    ("store", "namespace"),
    [
        ({"scope": "agent"}, "agent/perf-watch"),
        ({"scope": "user"}, "agent/perf-watch/{user_id}"),
        ({"scope": "shared", "name": "common1-perf"}, "shared/common1-perf"),
    ],
)
def test_each_scope_has_its_namespace(
    db: SqliteDb,
    monkeypatch: pytest.MonkeyPatch,
    store: dict[str, Any],
    namespace: str,
) -> None:
    monkeypatch.setattr(stores, "get", lambda name: None)
    [toolkit] = attach.file_tools(
        {"store": {**store, "access": "read_write"}}, "perf-watch", lambda: "alice"
    )

    assert isinstance(toolkit, FileSystemTools)
    assert toolkit.fs.namespace == namespace
    # AgentOS's user_isolation never partitions it: the namespace decides.
    assert toolkit.fs.user_scoped is False
    assert _names(toolkit) == {*FileSystemTools.DEFAULT_TOOLS, "check_lines"}
    assert toolkit.add_instructions


def test_a_read_store_has_the_read_tools_only(db: SqliteDb) -> None:
    [toolkit] = attach.file_tools(
        {"store": {"scope": "agent", "access": "read"}}, "perf-watch", _no_owner
    )

    assert _names(toolkit) == set(FileSystemTools.READ_ONLY_TOOLS)
    assert not toolkit.can_write


def test_an_agent_store_keeps_its_files_across_loads(db: SqliteDb) -> None:
    store = {"scope": "agent", "access": "read_write"}
    attach.store_filesystem(store, "perf-watch").write("snapshots/1.json", "{}")

    reloaded = attach.store_filesystem(store, "perf-watch")
    other = attach.store_filesystem(store, "perf-investigator")

    assert reloaded.read("snapshots/1.json") == "{}"
    assert other.read("snapshots/1.json") is None


def test_a_user_store_is_each_users_and_refuses_a_run_with_no_user(
    db: SqliteDb,
) -> None:
    fs = attach.store_filesystem({"scope": "user"}, "perf-watch")
    fs.resolve(user_id="alice").write("notes.md", "alice's")

    assert fs.resolve(user_id="alice").read("notes.md") == "alice's"
    assert fs.resolve(user_id="bob").read("notes.md") is None
    with pytest.raises(InvalidPathError):
        fs._resolve_from_context(agent_id="perf-watch")


def test_two_agents_attaching_one_shared_name_share_its_files(db: SqliteDb) -> None:
    store = {"scope": "shared", "name": "common1-perf"}
    attach.store_filesystem(store, "perf-watch").write("findings.md", "cpu")

    assert attach.store_filesystem(store, "perf-investigator").read("findings.md") == (
        "cpu"
    )


def _store(private: bool, owner: str = "alice") -> stores.FileStore:
    now = datetime.now(UTC)
    return stores.FileStore("common1-perf", owner, private, now, now)


@pytest.mark.parametrize(
    ("private", "agent_owner", "attached"),
    [
        (False, "bob", True),
        (True, "alice", True),
        (True, "bob", False),
    ],
)
def test_a_private_shared_store_attaches_only_to_its_owners_agents(
    db: SqliteDb,
    monkeypatch: pytest.MonkeyPatch,
    private: bool,
    agent_owner: str,
    attached: bool,
) -> None:
    monkeypatch.setattr(stores, "get", lambda name: _store(private))
    tools = attach.file_tools(
        {"store": {"scope": "shared", "name": "common1-perf"}},
        "perf-investigator",
        lambda: agent_owner,
    )

    assert bool(tools) is attached


def test_the_filesystem_is_in_the_surface_only_when_set() -> None:
    config: dict[str, Any] = {"tools": [], "dependencies": {}}
    with_files = {
        "tools": [],
        "dependencies": {"filesystem": {"company": "read"}},
    }

    assert definition_surface(config) == definition_surface(
        {"tools": [], "dependencies": {"filesystem": {}}}
    )
    assert definition_surface(config) != definition_surface(with_files)


def test_store_filesystem_is_an_agno_filesystem(db: SqliteDb) -> None:
    assert isinstance(
        attach.store_filesystem({"scope": "agent"}, "perf-watch"), FileSystem
    )


def test_agents_share_the_toolkit_of_a_shared_store(db: SqliteDb) -> None:
    """agno keeps a tool's schema and a file's write locks on the toolkit's
    objects; an agent's own store is still its own."""
    notes = {
        "company": "read",
        "store": {"scope": "shared", "name": stores.NOTES_STORE},
    }
    first = attach.file_tools(notes, "perf-watch", _no_owner)
    second = attach.file_tools(notes, "perf-report", _no_owner)
    assert [a is b for a, b in zip(first, second, strict=True)] == [True, True]

    own = {"store": {"scope": "agent"}}
    [mine] = attach.file_tools(own, "perf-watch", _no_owner)
    [other] = attach.file_tools(own, "perf-report", _no_owner)
    assert (mine.fs.namespace, other.fs.namespace) == (
        "agent/perf-watch",
        "agent/perf-report",
    )


def test_a_user_store_keeps_people_apart_on_the_shared_toolkit(db: SqliteDb) -> None:
    """Two people run one agent at once, and another agent beside it: each
    reads back what they wrote, though the runs share one toolkit object."""
    marker = {"store": {"scope": "user"}}

    async def one(agent_id: str, user: str) -> str:
        [toolkit] = attach.file_tools(marker, agent_id, _no_owner)
        context = RunContext(run_id=f"{agent_id}-{user}", session_id="s", user_id=user)
        functions = toolkit.get_async_functions()
        mine = f"{agent_id} for {user}"
        for tool, arguments in (
            ("write_file", {"path": "a.md", "content": mine}),
            ("read_file", {"path": "a.md"}),
        ):
            function = functions[tool]._per_run_copy()
            function._run_context = context
            function.process_entrypoint()
            call = FunctionCall(function=function, arguments=arguments)
            await asyncio.sleep(0)
            result = await call.aexecute()
            assert result.status == "success", result.error
        return str(result.result)

    async def everyone() -> list[str]:
        runs = [one(a, u) for a in ("watch", "report") for u in ("adam", "eve")]
        return await asyncio.gather(*runs)

    found = asyncio.run(everyone())
    [first] = attach.file_tools(marker, "watch", _no_owner)
    [again] = attach.file_tools(marker, "watch", _no_owner)
    assert first is again
    for text, (agent_id, user) in zip(
        found,
        [(a, u) for a in ("watch", "report") for u in ("adam", "eve")],
        strict=True,
    ):
        assert f"{agent_id} for {user}" in text
