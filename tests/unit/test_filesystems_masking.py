"""Secrets masked out of every file agno writes (:mod:`filesystems.masking`),
on a SQLite database standing in for the OS one."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from agno.company.files import CompanyFiles
from agno.db.sqlite import SqliteDb
from agno.fs import FileSystem

from filesystems import masking
from vault import redact

# Password syntax and an OpenAI key shape that skills.secret_scan recognizes.
SECRET = (
    "CHGUSRPRF USRPRF(ALICE) PASSWORD(Secr3t)\n"
    "OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwx\n"
)
MASKED = "CHGUSRPRF USRPRF(ALICE) PASSWORD(********)\nOPENAI_API_KEY=********\n"
PLAIN = "acmedev nightly backup ran at 02:00 on ACMEDEV.\n"


@pytest.fixture(autouse=True)
def installed() -> Iterator[None]:
    """The masking installed for one test, and agno's methods put back after."""
    saved = {name: FileSystem.__dict__[name] for name in masking._METHODS}
    masking.install()
    yield
    for name, method in saved.items():
        setattr(FileSystem, name, method)
    if hasattr(FileSystem, masking._PATCHED):  # a test may have taken it off
        delattr(FileSystem, masking._PATCHED)


@pytest.fixture
def db(tmp_path: Path) -> SqliteDb:
    return SqliteDb(db_file=str(tmp_path / "os.db"))


@pytest.fixture
def store(db: SqliteDb) -> FileSystem:
    return FileSystem(db=db, namespace="shared/team-notes", user_scoped=False)


def _tool(fs: FileSystem, name: str) -> Any:
    return fs.tools().get_functions()[name].entrypoint


def test_the_write_tool_stores_the_text_masked(store: FileSystem) -> None:
    _tool(store, "write_file")(path="ops.md", content=SECRET)

    assert store.read("ops.md") == MASKED


def test_the_append_tool_stores_the_text_masked(store: FileSystem) -> None:
    _tool(store, "append_file")(path="log.md", content=SECRET)

    assert store.read("log.md") == MASKED


def test_replace_lines_stores_the_text_masked(store: FileSystem) -> None:
    store.write("ops.md", PLAIN)
    store.replace_lines("ops.md", 1, 1, SECRET)

    assert store.read("ops.md") == MASKED


def test_async_writes_store_the_text_masked(store: FileSystem) -> None:
    asyncio.run(store.awrite("ops.md", SECRET))
    asyncio.run(store.aappend("log.md", SECRET))

    assert store.read("ops.md") == MASKED
    assert store.read("log.md") == MASKED


def test_a_unique_append_of_a_secret_line_adds_it_once(store: FileSystem) -> None:
    store.append("log.md", SECRET, unique=True)
    store.append("log.md", SECRET, unique=True)

    assert store.read("log.md") == MASKED


def test_an_instance_value_is_masked(store: FileSystem) -> None:
    value = "acmedev-provider-key-" + uuid4().hex
    owner = uuid4()
    redact.register(value, owner=owner, instance=True)
    try:
        store.write("ops.md", f"key {value}\n")
    finally:
        redact.forget(owner)

    assert store.read("ops.md") == "key ********\n"


def test_ordinary_text_is_stored_as_written(store: FileSystem) -> None:
    store.write("ops.md", PLAIN)
    store.append("log.md", PLAIN)

    assert store.read("ops.md") == PLAIN
    assert store.read("log.md") == PLAIN


def test_company_files_store_the_text_masked(db: SqliteDb) -> None:
    files = CompanyFiles(db=db)

    files.write("wiki/ops.md", SECRET, expected_version=0)
    asyncio.run(files.awrite("wiki/async.md", SECRET, expected_version=0))

    assert files.read("wiki/ops.md")["content"] == MASKED
    assert files.read("wiki/async.md")["content"] == MASKED
    files.write("wiki/plain.md", PLAIN, expected_version=0)
    assert files.read("wiki/plain.md")["content"] == PLAIN


def test_install_runs_once() -> None:
    write = FileSystem.write
    masking.install()

    assert FileSystem.write is write


@pytest.mark.parametrize("name", masking._METHODS)
def test_install_fails_loudly_when_a_wrapped_method_is_gone(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Not through monkeypatch: its undo would set the flag back after the
    # fixture took the masking off, and a later test would find it installed.
    delattr(FileSystem, masking._PATCHED)
    monkeypatch.delattr(FileSystem, name)

    with pytest.raises(RuntimeError, match=f"FileSystem.{name}"):
        masking.install()


def test_install_fails_loudly_when_a_signature_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Not through monkeypatch: its undo would set the flag back after the
    # fixture took the masking off, and a later test would find it installed.
    delattr(FileSystem, masking._PATCHED)
    monkeypatch.setattr(FileSystem, "write", lambda self, content, path: None)

    with pytest.raises(RuntimeError, match="FileSystem.write"):
        masking.install()
