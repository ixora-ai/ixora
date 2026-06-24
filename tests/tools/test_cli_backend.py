"""Tests for the CLI execution backend (agents/tools/ibmi/backends/cli.py).

The CLI backend shells out to the bundled ``ibmi`` binary and is used only by
Agent-Builder agents. No real subprocess runs here: ``subprocess.run`` is
monkeypatched to record the assembled argv / env and replay a canned result.
The toolkit's preflight/scope/HITL prologue is exercised via
``IBMiToolkit(backend="cli")`` so the integration (gate → backend) is covered
too. ``asyncio_mode = "auto"`` lets the async backend be driven from plain
``async def test_*`` functions.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import agents.tools.ibmi.backends.cli as cli_mod
import agents.tools.ibmi.toolkit as toolkit_mod
from agents.tools.ibmi import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    RUNTIME_EXIT_CODE,
    IBMiToolkit,
)
from agents.tools.ibmi.backends import CLIBackend, MCPBackend
from agents.tools.ibmi.backends.cli import _parse_cli_envelope, _scrub_child_env

# ---------------------------------------------------------------------
# §A  subprocess.run recorder
# ---------------------------------------------------------------------


class _Recorder:
    """Captures the last ``subprocess.run`` call and replays a canned result."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    @property
    def cmd(self) -> list[str]:
        return self.calls[-1][0]

    @property
    def env(self) -> dict[str, str]:
        return self.calls[-1][1]["env"]


def _patch_run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stdout: str = "",
    stderr: str = "",
    returncode: int = 0,
    raises: BaseException | None = None,
) -> _Recorder:
    """Patch ``subprocess.run`` in the CLI module; return the call recorder."""
    rec = _Recorder()

    def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        rec.calls.append((cmd, kwargs))
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(
            cmd, returncode, stdout=stdout, stderr=stderr
        )

    monkeypatch.setattr(cli_mod.subprocess, "run", fake_run)
    return rec


def _ctx(dependencies: dict[str, Any] | None = None) -> Any:
    """A minimal run_context stand-in (dependencies + session_state)."""
    return SimpleNamespace(dependencies=dependencies, session_state={})


# ---------------------------------------------------------------------
# §B  argv mapping — (server_tool, params, label) -> ibmi argv
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("server_tool", "params", "label", "expected"),
    [
        (
            "execute_sql",
            {"sql": "SELECT 1"},
            "run_sql",
            ["sql", "SELECT 1", "--read-only"],
        ),
        (
            "execute_sql",
            {"sql": "CALL QCMD"},
            "run_cl",
            ["sql", "CALL QCMD", "--no-read-only"],
        ),
        (
            "execute_sql",
            {"sql": "SELECT * FROM SERVICES"},
            "discover_services",
            ["sql", "SELECT * FROM SERVICES", "--read-only"],
        ),
        (
            "validate_query",
            {"sql_statement": "SELECT 1"},
            "validate_sql",
            ["validate", "SELECT 1"],
        ),
        ("list_schemas", {"include_system": True}, "list_schemas", ["schemas"]),
        (
            "list_schemas",
            {"include_system": True, "filter": "Q%"},
            "list_schemas",
            ["schemas", "--filter", "Q%"],
        ),
        (
            "list_tables_in_schema",
            {"schema_name": "QSYS2"},
            "list_tables",
            ["tables", "QSYS2"],
        ),
        (
            "get_table_columns",
            {"schema_name": "QSYS2", "table_name": "SYSTABLES"},
            "list_columns",
            ["columns", "QSYS2", "SYSTABLES"],
        ),
        (
            "describe_sql_object",
            {"object_name": "T", "object_library": "QSYS2", "object_type": "TABLE"},
            "describe",
            ["describe", "QSYS2.T", "--type", "TABLE"],
        ),
        (
            "describe_sql_object",
            {"object_name": "T", "object_type": "VIEW"},
            "describe",
            ["describe", "T", "--type", "VIEW"],
        ),
    ],
)
async def test_argv_mapping(
    monkeypatch: pytest.MonkeyPatch,
    server_tool: str,
    params: dict[str, Any],
    label: str,
    expected: list[str],
) -> None:
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()

    await backend.dispatch(server_tool, params, label=label, run_context=None)

    assert rec.cmd == ["ibmi", *expected, "--format", "json"]


async def test_run_tool_argv_includes_read_only_and_dashed_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """run_tool always carries --read-only; underscore keys become --dashed."""
    monkeypatch.setattr(cli_mod, "PROJECT_TOOLS_DIR", tmp_path)
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()
    ctx = _ctx({"ibmi_tools_dir": str(tmp_path / "agent42")})

    await backend.dispatch(
        "my_tool", {"limit": 10, "schema_name": "X"}, label="run_tool", run_context=ctx
    )

    assert rec.cmd[:5] == ["ibmi", "tool", "my_tool", "--read-only", "--limit"]
    assert "--schema-name" in rec.cmd and "X" in rec.cmd


async def test_dispatch_appends_system_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = _patch_run(monkeypatch)
    backend = CLIBackend(system="LARK")

    await backend.dispatch(
        "execute_sql", {"sql": "SELECT 1"}, label="run_sql", run_context=None
    )

    assert "--system" in rec.cmd
    assert rec.cmd[rec.cmd.index("--system") + 1] == "LARK"


async def test_unknown_label_returns_runtime_error_without_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()

    env = await backend.dispatch("weird", {}, label="weird_label", run_context=None)

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_EXIT_CODE
    assert rec.calls == []  # never shelled out


# ---------------------------------------------------------------------
# §C  --tools scoping — per-agent dir (scoped); no whole-tree leak
# ---------------------------------------------------------------------


async def test_run_tool_tools_path_is_agent_scoped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project = tmp_path / "tools"
    project.mkdir()
    agent_dir = tmp_path / "user_tools" / "agent42"
    monkeypatch.setattr(cli_mod, "PROJECT_TOOLS_DIR", project)
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()
    ctx = _ctx({"ibmi_tools_dir": str(agent_dir)})

    await backend.dispatch("my_tool", {}, label="run_tool", run_context=ctx)

    tools_arg = rec.cmd[rec.cmd.index("--tools") + 1]
    assert tools_arg == f"{project},{agent_dir}"
    # The whole user_tools tree is never exposed.
    assert str(tmp_path / "user_tools") not in tools_arg.split(",")


async def test_run_tool_tools_path_no_custom_tools_uses_project_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No ibmi_tools / ibmi_tools_dir → only the curated repo tools, no leak."""
    project = tmp_path / "tools"
    project.mkdir()
    monkeypatch.setattr(cli_mod, "PROJECT_TOOLS_DIR", project)
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()

    await backend.dispatch("my_tool", {}, label="run_tool", run_context=_ctx(None))

    assert rec.cmd[rec.cmd.index("--tools") + 1] == str(project)


async def test_run_tool_tools_path_materializes_db_yaml(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Custom tools in dependencies.ibmi_tools materialize to the RAM dir."""
    project = tmp_path / "tools"
    project.mkdir()
    ramdir = tmp_path / "ram"
    monkeypatch.setattr(cli_mod, "PROJECT_TOOLS_DIR", project)
    monkeypatch.setattr(cli_mod, "IBMI_TOOLS_RAMDIR", ramdir)
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()
    ctx = _ctx({"ibmi_tools": "tools:\n  t:\n    source: default\n    statement: x\n"})

    await backend.dispatch("t", {}, label="run_tool", run_context=ctx)

    tools_arg = rec.cmd[rec.cmd.index("--tools") + 1].split(",")
    assert str(project) in tools_arg
    # A content-addressed subdir of the ram dir is on the path.
    assert any(p.startswith(str(ramdir)) for p in tools_arg)


# ---------------------------------------------------------------------
# §D  Credential isolation — scrub MCP-server-only env vars
# ---------------------------------------------------------------------


def test_scrub_child_env_strips_mcp_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_AUTH_MODE", "ibmi")
    monkeypatch.setenv("IBMI_AUTH_PRIVATE_KEY_PATH", "/secret")
    monkeypatch.setenv("IBMI_HTTP_AUTH_ENABLED", "true")
    monkeypatch.setenv("PATH_KEEPS", "yes")

    scrubbed = _scrub_child_env()

    assert "MCP_AUTH_MODE" not in scrubbed
    assert "IBMI_AUTH_PRIVATE_KEY_PATH" not in scrubbed
    assert "IBMI_HTTP_AUTH_ENABLED" not in scrubbed
    assert scrubbed["PATH_KEEPS"] == "yes"


async def test_dispatch_uses_scrubbed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_AUTH_MODE", "ibmi")
    rec = _patch_run(monkeypatch)
    backend = CLIBackend()

    await backend.dispatch(
        "execute_sql", {"sql": "SELECT 1"}, label="run_sql", run_context=None
    )

    assert "MCP_AUTH_MODE" not in rec.env


# ---------------------------------------------------------------------
# §E  Subprocess failure modes -> RUNTIME_* envelopes
# ---------------------------------------------------------------------


async def test_filenotfound_maps_to_cli_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_run(monkeypatch, raises=FileNotFoundError("ibmi"))
    backend = CLIBackend()

    env = await backend.dispatch(
        "execute_sql", {"sql": "X"}, label="run_sql", run_context=None
    )

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_CLI_NOT_FOUND
    assert env["ixora"]["source"] == "runtime"


async def test_timeout_maps_to_cli_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_run(monkeypatch, raises=subprocess.TimeoutExpired(cmd="ibmi", timeout=120))
    backend = CLIBackend()

    env = await backend.dispatch(
        "execute_sql", {"sql": "X"}, label="run_sql", run_context=None
    )

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_CLI_TIMEOUT


# ---------------------------------------------------------------------
# §F  _parse_cli_envelope — trust the CLI's own ``ok`` field
# ---------------------------------------------------------------------


def test_parse_trusts_ok_true() -> None:
    env = _parse_cli_envelope('{"ok": true, "data": [1, 2]}', "", 0, "run_sql", 1.0)
    assert env["ok"] is True
    assert env["data"] == [1, 2]
    assert env["ixora"]["source"] == "cli"
    assert env["ixora"]["tool"] == "run_sql"


def test_parse_trusts_ok_false() -> None:
    env = _parse_cli_envelope(
        '{"ok": false, "error": {"code": "SQL_ERROR", "message": "boom"}}',
        "",
        1,
        "run_sql",
        1.0,
    )
    assert env["ok"] is False
    assert env["error"]["code"] == "SQL_ERROR"
    assert env["ixora"]["source"] == "cli"


def test_parse_empty_stdout_rc0_is_synth_success() -> None:
    env = _parse_cli_envelope("", "", 0, "run_cl", 1.0)
    assert env["ok"] is True
    assert env["data"] is None
    assert env["ixora"]["source"] == "cli"


def test_parse_empty_stdout_nonzero_is_exit_code_error() -> None:
    env = _parse_cli_envelope("", "boom", 2, "run_sql", 1.0)
    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_EXIT_CODE
    assert env["error"]["details"]["exit_code"] == 2
    assert env["ixora"]["source"] == "runtime"


def test_parse_non_json_is_parse_failure() -> None:
    env = _parse_cli_envelope("not json", "", 0, "run_sql", 1.0)
    assert env["error"]["code"] == ENVELOPE_PARSE_FAILURE


def test_parse_non_object_is_parse_failure() -> None:
    env = _parse_cli_envelope("[1, 2, 3]", "", 0, "run_sql", 1.0)
    assert env["error"]["code"] == ENVELOPE_PARSE_FAILURE


def test_parse_missing_ok_is_missing_ok() -> None:
    env = _parse_cli_envelope('{"data": []}', "", 0, "run_sql", 1.0)
    assert env["error"]["code"] == ENVELOPE_MISSING_OK


# ---------------------------------------------------------------------
# §G  Toolkit integration — IBMiToolkit(backend="cli")
# ---------------------------------------------------------------------


def test_backend_selection() -> None:
    assert isinstance(IBMiToolkit()._backend, MCPBackend)
    assert isinstance(IBMiToolkit(backend="cli")._backend, CLIBackend)
    # The static path keeps MCPTools in the MRO (Agno connect/teardown).
    assert any(c.__name__ == "MCPTools" for c in type(IBMiToolkit()).__mro__)


def test_cli_toolkit_registers_contract_tool_names() -> None:
    """The rehydration contract names must register identically to the MCP path."""
    contract = {
        "validate_and_run_sql",
        "run_cl",
        "run_tool",
        "describe_tool",
        "list_tools",
        "list_schemas",
        "list_tables",
        "list_columns",
        "describe",
        "validate_sql",
    }
    assert contract <= set(IBMiToolkit(backend="cli").functions)


def test_confirmation_gating_preserved_on_cli_toolkit() -> None:
    tk = IBMiToolkit(backend="cli")
    assert tk.functions["validate_and_run_sql"].requires_confirmation is True
    assert tk.functions["run_cl"].requires_confirmation is True
    assert tk.functions["run_tool"].requires_confirmation is False


async def test_cli_toolkit_run_tool_dispatches_with_read_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = _patch_run(monkeypatch)
    tk = IBMiToolkit(backend="cli")  # unscoped -> unrestricted

    env = await tk.run_tool("system_status", {"limit": 10})

    assert env["ok"] is True
    assert env["ixora"]["source"] == "cli"
    assert rec.cmd[:4] == ["ibmi", "tool", "system_status", "--read-only"]


async def test_cli_toolkit_run_tool_write_block_skips_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A readOnlyHint=false tool is refused by the toolkit before any subprocess."""
    monkeypatch.setattr(toolkit_mod, "read_only_hint", lambda *a, **k: False)
    rec = _patch_run(monkeypatch)
    tk = IBMiToolkit(backend="cli")

    env = await tk.run_tool("write_tool", {"x": 1})

    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_READ_ONLY_VIOLATION
    assert rec.calls == []  # the gate fired before dispatch


async def test_cli_toolkit_never_opens_mcp_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI backend must not touch the MCP session machinery."""

    async def _boom(*a: Any, **k: Any) -> Any:
        raise AssertionError("CLI backend must not open an MCP session")

    monkeypatch.setattr(IBMiToolkit, "get_session_for_run", _boom, raising=False)
    _patch_run(monkeypatch)
    tk = IBMiToolkit(backend="cli")

    env = await tk.run_cl("DSPLIBL")

    assert env["ok"] is True
    assert env["ixora"]["source"] == "cli"


async def test_cli_validate_and_run_sql_runs_two_subprocess_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """validate_and_run_sql validates first, then executes — two CLI calls."""
    rec = _patch_run(monkeypatch, stdout='{"ok": true, "data": []}')
    tk = IBMiToolkit(backend="cli")

    await tk.validate_and_run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")

    assert len(rec.calls) == 2
    assert rec.calls[0][0][:2] == ["ibmi", "validate"]
    assert rec.calls[1][0][1] == "sql"
    assert "--read-only" in rec.calls[1][0]
