"""IBM i CLI toolkit — wraps the ``ibmi`` binary for DB and CL interaction.

SECURITY: SQL literals are escaped by doubling single quotes (Db2 rule);
f-string SQL is prohibited. Subprocess calls are list-of-args with
``shell`` disabled. ``list_tools`` refuses paths outside the workspace.

Every tool returns an :class:`Envelope` — a ``dict[str, Any]`` subclass
that stringifies to canonical JSON at the Agno wire boundary. Every
failure path produces the same nested shape:
``{ok: False, command, error: {code, message, details?}, ixora}``.
``ixora.source`` is one of ``"preflight"``, ``"cli"``, or ``"runtime"``.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agno.tools import Toolkit

from agents.config import IBMI_CLI, IBMI_CLI_TIMEOUT, USER_TOOLS_DIR
from agents.utils.tools import get_toolsets, list_toolsets

logger = logging.getLogger(__name__)


# =====================================================================
# §A  CLI constants + child-env scrubbing
# =====================================================================

_EXIT_SUCCESS = 0

# MCP-server-only env vars that leak into the child ``ibmi`` CLI and
# crash startup when ``.env`` sets them without matching key paths.
# Stripped so the CLI falls back to ``~/.ibmi/config.yaml``.
_IBMI_MCP_SERVER_ENV_VARS = frozenset(
    {
        "IBMI_HTTP_AUTH_ENABLED",
        "IBMI_AUTH_PRIVATE_KEY_PATH",
        "IBMI_AUTH_PUBLIC_KEY_PATH",
        "IBMI_AUTH_KEY_ID",
        "IBMI_AUTH_ALLOW_HTTP",
        "IBMI_AUTH_TOKEN_EXPIRY_SECONDS",
        "IBMI_AUTH_MAX_CONCURRENT_SESSIONS",
        "MCP_AUTH_MODE",
    }
)


def _scrub_child_env() -> dict[str, str]:
    """Copy of ``os.environ`` with MCP-server-only vars removed."""
    return {
        k: v
        for k, v in os.environ.items()
        if k not in _IBMI_MCP_SERVER_ENV_VARS
    }


# =====================================================================
# §B  Envelope + error codes + factories
# =====================================================================

# Python-synthesized error codes. CLI-origin codes (SQL_ERROR, AUTH_ERROR,
# etc.) pass through unchanged on the envelope. The LLM can branch on the
# prefix: PREFLIGHT_* = Python-side mistake; RUNTIME_* = subprocess itself
# failed; ENVELOPE_* = CLI spoke but in a malformed shape.

PREFLIGHT_TOOL_NOT_IN_SCOPE = "PREFLIGHT_TOOL_NOT_IN_SCOPE"
PREFLIGHT_INVALID_JSON = "PREFLIGHT_INVALID_JSON"
PREFLIGHT_READ_ONLY_VIOLATION = "PREFLIGHT_READ_ONLY_VIOLATION"
PREFLIGHT_PASE_DISABLED = "PREFLIGHT_PASE_DISABLED"
PREFLIGHT_PASE_RELATIVE_PATH = "PREFLIGHT_PASE_RELATIVE_PATH"
PREFLIGHT_PASE_LENGTH = "PREFLIGHT_PASE_LENGTH"
PREFLIGHT_PATH_OUTSIDE_WORKSPACE = "PREFLIGHT_PATH_OUTSIDE_WORKSPACE"
PREFLIGHT_NO_DISCOVERY_SOURCE = "PREFLIGHT_NO_DISCOVERY_SOURCE"
PREFLIGHT_AMBIGUOUS_DISCOVERY = "PREFLIGHT_AMBIGUOUS_DISCOVERY"
PREFLIGHT_UNKNOWN_TOOLSET = "PREFLIGHT_UNKNOWN_TOOLSET"
PREFLIGHT_FILE_NOT_FOUND = "PREFLIGHT_FILE_NOT_FOUND"
PREFLIGHT_INVALID_YAML = "PREFLIGHT_INVALID_YAML"

RUNTIME_CLI_NOT_FOUND = "RUNTIME_CLI_NOT_FOUND"
RUNTIME_CLI_TIMEOUT = "RUNTIME_CLI_TIMEOUT"
RUNTIME_EXIT_CODE = "RUNTIME_EXIT_CODE"

ENVELOPE_PARSE_FAILURE = "ENVELOPE_PARSE_FAILURE"
ENVELOPE_MISSING_OK = "ENVELOPE_MISSING_OK"


class Envelope(dict):
    """Dict subclass that stringifies to canonical JSON.

    Agno calls ``str(result)`` at ``models/base.py:2186``, which invokes
    this ``__str__`` override and emits canonical JSON. Python callers
    get native dict access (``env["ok"]``, ``env["data"]``).
    """

    __slots__ = ()

    def __str__(self) -> str:
        return json.dumps(self, ensure_ascii=False, default=str)


def _error_envelope(
    command: str,
    code: str,
    message: str,
    *,
    source: str,
    elapsed_ms: float = 0.0,
    details: Mapping[str, Any] | None = None,
) -> Envelope:
    """Build a canonical failure envelope (source: preflight/runtime/cli)."""
    error_obj: dict[str, Any] = {"code": code, "message": message}
    if details:
        error_obj["details"] = dict(details)
    return Envelope(
        {
            "ok": False,
            "command": command,
            "error": error_obj,
            "ixora": {
                "tool": command,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": source,
            },
        }
    )


def _python_success_envelope(
    command: str,
    data: Any,
    *,
    rows: int,
    elapsed_ms: float,
) -> Envelope:
    """Build a success envelope for Python-only code paths (no subprocess)."""
    return Envelope(
        {
            "ok": True,
            "command": command,
            "data": data,
            "meta": {"rows": rows},
            "ixora": {
                "tool": command,
                "elapsed_ms": round(elapsed_ms, 2),
                "source": "python",
            },
        }
    )


@dataclass(frozen=True)
class PreflightError:
    """Validator return value — converted to an Envelope at the call site."""

    code: str
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_envelope(self, command: str, *, elapsed_ms: float = 0.0) -> Envelope:
        return _error_envelope(
            command,
            self.code,
            self.message,
            source="preflight",
            elapsed_ms=elapsed_ms,
            details=self.details,
        )


# =====================================================================
# §C  SQL builders (pure functions, unit-testable without subprocess)
# =====================================================================


def _escape_sql_literal(value: str) -> str:
    """Double single quotes — the Db2 SQL literal escape rule.

    The only sanctioned way to embed untrusted text into a SQL literal
    in this module; f-string interpolation into SQL is prohibited.
    """
    return value.replace("'", "''")


def qcmdexc_wrap(command: str) -> str:
    """Wrap a CL command for execution via QSYS2.QCMDEXC."""
    escaped = _escape_sql_literal(command)
    return (
        "SELECT QSYS2.QCMDEXC('"
        + escaped
        + "') AS QCMDEXC_OK FROM SYSIBM.SYSDUMMY1"
    )


def pase_call_wrap(pase_command: str) -> str:
    """Wrap a PASE shell command for the sample.pase_call UDTF."""
    escaped = _escape_sql_literal(pase_command)
    return "SELECT * FROM TABLE(sample.pase_call('" + escaped + "'))"


def services_info_query(filter_pattern: str | None) -> str:
    """Build a QSYS2.SERVICES_INFO discovery query, optional SERVICE_NAME LIKE."""
    base_select = (
        "SELECT SERVICE_SCHEMA_NAME, SERVICE_NAME, "
        "SERVICE_CATEGORY, EXAMPLE FROM QSYS2.SERVICES_INFO "
    )
    order_by = "ORDER BY SERVICE_SCHEMA_NAME, SERVICE_NAME"
    if filter_pattern:
        escaped = _escape_sql_literal(filter_pattern)
        return (
            base_select
            + "WHERE SERVICE_NAME LIKE '"
            + escaped
            + "' "
            + order_by
        )
    return base_select + order_by


# =====================================================================
# §D  Preflight validators (pure functions → PreflightError | None)
# =====================================================================

_CL_INQUIRY_PREFIXES = ("DSP", "RTV", "PRT", "CHK")


def _is_inquiry_cl(command: str) -> bool:
    token = command.strip().upper().split(None, 1)[0] if command.strip() else ""
    return any(token.startswith(pref) for pref in _CL_INQUIRY_PREFIXES)


def require_toolset_scope(
    tool_name: str,
    toolsets: tuple[str, ...],
    allowed: frozenset[str],
) -> PreflightError | None:
    if not toolsets or tool_name in allowed:
        return None
    return PreflightError(
        code=PREFLIGHT_TOOL_NOT_IN_SCOPE,
        message=(
            f"Tool '{tool_name}' is not in the configured "
            f"toolsets {list(toolsets)}. Call list_tools() to "
            f"see the allowed set."
        ),
        details={
            "toolsets": list(toolsets),
            "allowed_tools": sorted(allowed),
        },
    )


def require_inquiry_verb(command: str) -> PreflightError | None:
    if _is_inquiry_cl(command):
        return None
    return PreflightError(
        code=PREFLIGHT_READ_ONLY_VIOLATION,
        message=(
            "Read-only mode: CL command does not match inquiry verb "
            "allowlist. Set read_only=False to override."
        ),
        details={"command": command},
    )


def require_pase_enabled(enabled: bool) -> PreflightError | None:
    if enabled:
        return None
    return PreflightError(
        code=PREFLIGHT_PASE_DISABLED,
        message=(
            "run_pase is disabled on this IBMiCLITools instance. "
            "Construct with enable_pase=True to allow PASE shell execution."
        ),
    )


def require_length_bounds(
    value: str,
    *,
    min_len: int,
    max_len: int,
) -> PreflightError | None:
    if min_len <= len(value) <= max_len:
        return None
    return PreflightError(
        code=PREFLIGHT_PASE_LENGTH,
        message=f"pase_command must be {min_len}-{max_len} characters.",
    )


def require_absolute_path(value: str) -> PreflightError | None:
    if value.startswith("/"):
        return None
    return PreflightError(
        code=PREFLIGHT_PASE_RELATIVE_PATH,
        message=(
            "pase_command must be an absolute path — PASE has no "
            "PATH set, so relative commands silently fail."
        ),
        details={
            "hint": (
                "Use full paths like '/QOpenSys/pkgs/bin/yum "
                "list installed' or '/QOpenSys/usr/bin/ls "
                "/QOpenSys/pkgs/bin'."
            ),
        },
    )


def require_workspace_path(path: Path, cwd: Path) -> PreflightError | None:
    try:
        path.relative_to(cwd)
    except ValueError:
        return PreflightError(
            code=PREFLIGHT_PATH_OUTSIDE_WORKSPACE,
            message=f"Path outside workspace: {path}",
        )
    return None


def parse_tool_parameters(
    parameters: str,
) -> tuple[dict[str, Any] | None, PreflightError | None]:
    """Parse ``run_tool`` parameters JSON. Returns ``(params, error)``."""
    if not parameters:
        return {}, None
    try:
        parsed = json.loads(parameters)
    except json.JSONDecodeError:
        return None, PreflightError(
            code=PREFLIGHT_INVALID_JSON,
            message=f"Invalid parameters JSON: {parameters}",
        )
    if not isinstance(parsed, dict):
        return None, PreflightError(
            code=PREFLIGHT_INVALID_JSON,
            message="Parameters must be a JSON object (mapping).",
        )
    return parsed, None


# =====================================================================
# §E  CommandSpec + CLI envelope parser
# =====================================================================


@dataclass(frozen=True)
class CommandSpec:
    """The invariants of one ``ibmi`` CLI invocation."""

    tool_name: str
    argv: tuple[str, ...]
    use_tools_path: bool = False


def _parse_cli_envelope(
    stdout: str,
    stderr: str,
    returncode: int,
    tool_name: str,
    elapsed_ms: float,
) -> tuple[Envelope, str | None]:
    """Parse CLI stdout into an Envelope, trust its ``ok`` field.

    Returns ``(envelope, parse_error_code_or_None)``. The CLI emits an
    envelope on both success and failure — we trust stdout when it
    contains one and only synthesize a runtime/envelope error when the
    CLI produced nothing parseable.
    """
    stripped = stdout.strip()

    if not stripped:
        if returncode == _EXIT_SUCCESS:
            return (
                Envelope(
                    {
                        "ok": True,
                        "command": tool_name,
                        "data": None,
                        "meta": {"rows": 0},
                        "ixora": {
                            "tool": tool_name,
                            "elapsed_ms": round(elapsed_ms, 2),
                            "source": "cli",
                        },
                    }
                ),
                None,
            )
        return (
            _error_envelope(
                tool_name,
                RUNTIME_EXIT_CODE,
                stderr.strip()
                or f"CLI exited with code {returncode} and no output",
                source="runtime",
                elapsed_ms=elapsed_ms,
                details={"exit_code": returncode},
            ),
            RUNTIME_EXIT_CODE,
        )

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return (
            _error_envelope(
                tool_name,
                ENVELOPE_PARSE_FAILURE,
                "CLI output was not valid JSON",
                source="runtime",
                elapsed_ms=elapsed_ms,
                details={
                    "stdout": stripped[:500],
                    "stderr": stderr.strip()[:500],
                },
            ),
            ENVELOPE_PARSE_FAILURE,
        )

    if not isinstance(parsed, dict):
        return (
            _error_envelope(
                tool_name,
                ENVELOPE_PARSE_FAILURE,
                "CLI output was not a JSON object",
                source="runtime",
                elapsed_ms=elapsed_ms,
                details={"stdout": stripped[:500]},
            ),
            ENVELOPE_PARSE_FAILURE,
        )

    if "ok" not in parsed:
        return (
            _error_envelope(
                tool_name,
                ENVELOPE_MISSING_OK,
                "CLI envelope missing 'ok' field",
                source="runtime",
                elapsed_ms=elapsed_ms,
                details={"stdout": stripped[:500]},
            ),
            ENVELOPE_MISSING_OK,
        )

    # Merge Ixora metadata without disturbing CLI-native fields.
    parsed["ixora"] = {
        "tool": tool_name,
        "elapsed_ms": round(elapsed_ms, 2),
        "source": "cli",
    }
    return Envelope(parsed), None


# =====================================================================
# §F  Toolkit — thin method wrappers over _dispatch
# =====================================================================


class IBMiCLITools(Toolkit):
    """IBM i CLI toolkit for database introspection and SQL execution.

    All methods return an :class:`Envelope` — a ``dict[str, Any]``
    subclass whose ``__str__`` emits canonical JSON at the Agno wire
    boundary. Python callers access fields directly.
    """

    def __init__(
        self,
        *,
        tools_dir: str | None = None,
        system: str | None = None,
        toolsets: list[str] | None = None,
        enable_pase: bool = False,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        # --system: explicit param > IBMI_SYSTEM env > None (CLI default).
        self.system = system or os.environ.get("IBMI_SYSTEM") or None
        # Toolset scoping mirrors ``mcp_tools([...])``. When set,
        # ``run_tool`` rejects tool names outside the allowlist and
        # ``list_tools()`` returns a scoped inventory without needing a
        # YAML path. Empty => unrestricted (legacy behavior).
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        if self.toolsets:
            try:
                self.allowed_tools: frozenset[str] = frozenset(
                    get_toolsets(*self.toolsets)
                )
            except KeyError as exc:
                bad = exc.args[0] if exc.args else "?"
                raise ValueError(
                    f"Unknown toolset: {bad!r}. "
                    f"Available: {sorted(list_toolsets())}"
                ) from exc
        else:
            self.allowed_tools = frozenset()
        # PASE shell execution — opt-in because ``sample.pase_call`` can
        # install packages, modify IFS, start/stop services, and run
        # arbitrary scripts. Unlike ``run_cl``, there is no verb
        # allowlist that cleanly separates reads from writes for PASE.
        self.enable_pase = enable_pase

        exposed_tools: list[Any] = [
            self.run_sql,
            self.run_tool,
            self.run_cl,
            self.list_schemas,
            self.list_tables,
            self.list_columns,
            self.describe,
            self.validate_sql,
            self.discover_services,
            self.list_tools,
        ]
        confirmation_tools: list[str] = ["run_sql", "run_cl"]
        if self.enable_pase:
            exposed_tools.insert(3, self.run_pase)  # after run_cl
            confirmation_tools.append("run_pase")

        super().__init__(
            name="ibmi_cli",
            tools=exposed_tools,
            requires_confirmation_tools=confirmation_tools,
            **kwargs,
        )

    # ------------------------------------------------------------------
    # Internal: tools path + dispatcher
    # ------------------------------------------------------------------

    def _resolve_tools_path(self) -> str | None:
        """Explicit ``tools_dir`` if set, else ``USER_TOOLS_DIR`` if it exists."""
        if self.tools_dir:
            return self.tools_dir
        if USER_TOOLS_DIR.is_dir():
            return str(USER_TOOLS_DIR)
        return None

    def _dispatch(self, spec: CommandSpec) -> Envelope:
        """Run the CLI subprocess for ``spec`` and normalize the response.

        Owns argv assembly, env scrubbing, elapsed-time tracking, one
        structured log line, and CLI envelope parsing into an
        :class:`Envelope`.
        """
        cmd: list[str] = [IBMI_CLI, *spec.argv, "--format", "json"]
        if self.system:
            cmd.extend(["--system", self.system])
        if spec.use_tools_path:
            tools_path = self._resolve_tools_path()
            if tools_path:
                cmd.extend(["--tools", tools_path])

        start = time.monotonic()
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=IBMI_CLI_TIMEOUT,
                shell=False,  # explicit: never spawn a shell
                env=_scrub_child_env(),
            )
        except FileNotFoundError:
            elapsed_ms = (time.monotonic() - start) * 1000
            self._log(spec, None, elapsed_ms, False, RUNTIME_CLI_NOT_FOUND, "error")
            return _error_envelope(
                spec.tool_name,
                RUNTIME_CLI_NOT_FOUND,
                f"CLI binary not found: {IBMI_CLI}",
                source="runtime",
                elapsed_ms=elapsed_ms,
            )
        except subprocess.TimeoutExpired:
            elapsed_ms = (time.monotonic() - start) * 1000
            self._log(spec, None, elapsed_ms, False, RUNTIME_CLI_TIMEOUT, "error")
            return _error_envelope(
                spec.tool_name,
                RUNTIME_CLI_TIMEOUT,
                f"Command timed out after {IBMI_CLI_TIMEOUT}s",
                source="runtime",
                elapsed_ms=elapsed_ms,
            )

        elapsed_ms = (time.monotonic() - start) * 1000
        envelope, parse_err = _parse_cli_envelope(
            result.stdout,
            result.stderr,
            result.returncode,
            spec.tool_name,
            elapsed_ms,
        )

        ok = bool(envelope.get("ok", False))
        err_obj = envelope.get("error")
        error_code: str | None = None
        if isinstance(err_obj, dict):
            code_val = err_obj.get("code")
            error_code = str(code_val) if code_val is not None else None
        self._log(
            spec,
            result.returncode,
            elapsed_ms,
            parse_err is None,
            error_code,
            "info" if ok else "warning",
        )
        return envelope

    def _log(
        self,
        spec: CommandSpec,
        exit_code: int | None,
        elapsed_ms: float,
        envelope_parsed: bool,
        error_code: str | None,
        level: str,
    ) -> None:
        """Structured log line per dispatch. Never logs raw SQL or params."""
        extra = {
            "ibmi_tool": spec.tool_name,
            "ibmi_subcommand": spec.argv[0] if spec.argv else "",
            "ibmi_argc": len(spec.argv),
            "ibmi_system": self.system,
            "ibmi_exit_code": exit_code,
            "ibmi_elapsed_ms": round(elapsed_ms, 2),
            "ibmi_envelope_parsed": envelope_parsed,
            "ibmi_error_code": error_code,
        }
        getattr(logger, level)("ibmi_cli.invoke", extra=extra)

    # ------------------------------------------------------------------
    # §G  Tool wrappers
    # ------------------------------------------------------------------

    def run_sql(self, statement: str) -> Envelope:
        """Execute a SQL statement against the IBM i system.

        Runs in read-only mode. Requires user confirmation.

        Args:
            statement: The SQL statement to execute.

        Returns:
            Envelope with rows on success or a canonical error.
        """
        return self._dispatch(
            CommandSpec(
                tool_name="run_sql",
                argv=("sql", statement, "--read-only"),
            )
        )

    def run_tool(self, tool_name: str, parameters: str = "") -> Envelope:
        """Execute a named YAML-defined tool.

        When the instance was constructed with a ``toolsets`` scope,
        ``tool_name`` must belong to the resolved allowlist.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: JSON object of key-value pairs, e.g.
                ``'{"limit": 10, "schema": "QSYS2"}'``.

        Returns:
            Envelope with the tool execution result.
        """
        scope_err = require_toolset_scope(
            tool_name, self.toolsets, self.allowed_tools
        )
        if scope_err is not None:
            return scope_err.to_envelope("run_tool")

        params, parse_err = parse_tool_parameters(parameters)
        if parse_err is not None:
            return parse_err.to_envelope("run_tool")

        argv: list[str] = ["tool", tool_name]
        for key, value in (params or {}).items():
            argv.extend([f"--{key.replace('_', '-')}", str(value)])

        return self._dispatch(
            CommandSpec(
                tool_name="run_tool",
                argv=tuple(argv),
                use_tools_path=True,
            )
        )

    def list_schemas(self, filter_pattern: str = "") -> Envelope:
        """List database schemas (optional SQL LIKE pattern)."""
        argv: tuple[str, ...] = ("schemas",)
        if filter_pattern:
            argv = ("schemas", "--filter", filter_pattern)
        return self._dispatch(
            CommandSpec(tool_name="list_schemas", argv=argv)
        )

    def list_tables(self, schema: str) -> Envelope:
        """List tables in a database schema.

        Args:
            schema: The schema name to list tables for.
        """
        return self._dispatch(
            CommandSpec(tool_name="list_tables", argv=("tables", schema))
        )

    def list_columns(self, schema: str, table: str) -> Envelope:
        """List columns for a table.

        Args:
            schema: The schema name.
            table: The table name.
        """
        return self._dispatch(
            CommandSpec(
                tool_name="list_columns",
                argv=("columns", schema, table),
            )
        )

    def describe(
        self,
        object_name: str,
        object_type: str = "TABLE",
    ) -> Envelope:
        """Generate DDL for a database object.

        Args:
            object_name: Fully qualified name (SCHEMA.OBJECT).
            object_type: TABLE, VIEW, INDEX, PROCEDURE, ...
        """
        return self._dispatch(
            CommandSpec(
                tool_name="describe",
                argv=("describe", object_name, "--type", object_type),
            )
        )

    def validate_sql(self, statement: str) -> Envelope:
        """Validate a SQL statement without executing it."""
        return self._dispatch(
            CommandSpec(
                tool_name="validate_sql",
                argv=("validate", statement),
            )
        )

    def run_cl(self, command: str, *, read_only: bool = True) -> Envelope:
        """Execute an IBM i CL command via ``QSYS2.QCMDEXC``.

        Read-only by default — rejects CL verbs outside the inquiry
        allowlist (DSP/RTV/PRT/CHK) at the Python boundary. Requires
        user confirmation. QCMDEXC returns ``1`` on success; raw CL
        output goes to the joblog — QCMDEXC limitation, acceptable
        for R&D.

        Args:
            command: CL command text (e.g. ``"DSPSYSVAL SYSVAL(QMODEL)"``).
            read_only: If True (default), enforce the inquiry allowlist.
        """
        if read_only:
            err = require_inquiry_verb(command)
            if err is not None:
                return err.to_envelope("run_cl")
        # QCMDEXC is write-classified by the CLI gate; --no-read-only
        # is required. Python-side read-only is enforced above.
        return self._dispatch(
            CommandSpec(
                tool_name="run_cl",
                argv=("sql", qcmdexc_wrap(command), "--no-read-only"),
            )
        )

    def run_pase(self, pase_command: str) -> Envelope:
        """Execute a shell command in IBM i PASE via ``sample.pase_call``.

        WRITE operation — requires confirmation at the agent layer.
        Only exposed when constructed with ``enable_pase=True``.

        **Prerequisite:** the ``sample.pase_call`` UDTF must be
        installed on the target system. If missing, the underlying SQL
        call fails with a Db2 catalog error — surface that error to the
        user so they know to install the UDTF.

        **PASE has no PATH set**, so commands MUST use absolute paths
        (e.g. ``/QOpenSys/pkgs/bin/yum list installed``). Relative
        commands fail silently — rejected at the Python boundary.

        Args:
            pase_command: Full path to the PASE command. 1-5000 chars.
                Must begin with ``/``.
        """
        pase_err = require_pase_enabled(self.enable_pase)
        if pase_err is not None:
            return pase_err.to_envelope("run_pase")

        trimmed = pase_command.strip()
        length_err = require_length_bounds(
            trimmed, min_len=1, max_len=5000
        )
        if length_err is not None:
            return length_err.to_envelope("run_pase")

        path_err = require_absolute_path(trimmed)
        if path_err is not None:
            return path_err.to_envelope("run_pase")

        # sample.pase_call is write-classified by the CLI gate because
        # it can mutate system state; ``--no-read-only`` is required.
        return self._dispatch(
            CommandSpec(
                tool_name="run_pase",
                argv=(
                    "sql",
                    pase_call_wrap(trimmed),
                    "--no-read-only",
                ),
            )
        )

    def discover_services(self, service_name_filter: str = "") -> Envelope:
        """Enumerate IBM i SQL Services via ``QSYS2.SERVICES_INFO``.

        Progressive disclosure primitive — agent-facing "grep" for IBM i
        capabilities without a hand-curated tool registry. Pure read.

        Args:
            service_name_filter: Optional SQL LIKE pattern for
                ``SERVICE_NAME`` (e.g., ``'SYSTEM_%'``).
        """
        query = services_info_query(service_name_filter or None)
        return self._dispatch(
            CommandSpec(
                tool_name="discover_services",
                argv=("sql", query, "--read-only"),
            )
        )

    def list_tools(
        self,
        tool_path: str | None = None,
        toolsets: Sequence[str] | None = None,
    ) -> Envelope:
        """List available YAML-defined IBM i tools.

        Provide ONE source:

        - ``tool_path``: inspect a specific YAML file. Returns full
          inventory with names, descriptions, and parameter schemas.
        - ``toolsets``: enumerate tools in one or more named toolsets.
          Falls back to this instance's construction-time toolsets
          scope when omitted.

        Args:
            tool_path: Path to a YAML tool file inside the workspace.
            toolsets: One or more toolset names to enumerate.

        Returns:
            Envelope with ``data.source`` (``"file"`` or ``"scope"``)
            and ``data.tools``.
        """
        start = time.monotonic()

        resolved_toolsets: list[str] | None
        if toolsets is not None:
            resolved_toolsets = list(toolsets)
        elif self.toolsets:
            resolved_toolsets = list(self.toolsets)
        else:
            resolved_toolsets = None

        if tool_path and toolsets:
            return PreflightError(
                code=PREFLIGHT_AMBIGUOUS_DISCOVERY,
                message="Provide tool_path or toolsets, not both.",
                details={
                    "tool_path": tool_path,
                    "toolsets": list(toolsets),
                },
            ).to_envelope(
                "list_tools",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        if not tool_path and not resolved_toolsets:
            return PreflightError(
                code=PREFLIGHT_NO_DISCOVERY_SOURCE,
                message=(
                    "list_tools requires tool_path or toolsets "
                    "(or an instance-level scope)."
                ),
            ).to_envelope(
                "list_tools",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        if tool_path:
            return self._list_tools_from_file(tool_path, start=start)
        assert resolved_toolsets is not None
        return self._list_tools_from_scope(resolved_toolsets, start=start)

    def _list_tools_from_file(
        self,
        tool_path: str,
        *,
        start: float,
    ) -> Envelope:
        """Inspect a YAML tool file inside the workspace."""
        target = Path(tool_path).resolve()
        cwd = Path.cwd().resolve()

        def _env(err: PreflightError) -> Envelope:
            return err.to_envelope(
                "list_tools",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        path_err = require_workspace_path(target, cwd)
        if path_err is not None:
            return _env(path_err)

        if not target.is_file():
            return _env(
                PreflightError(
                    code=PREFLIGHT_FILE_NOT_FOUND,
                    message=f"File not found: {tool_path}",
                )
            )

        try:
            with target.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        except yaml.YAMLError as exc:
            return _env(
                PreflightError(
                    code=PREFLIGHT_INVALID_YAML,
                    message=f"Invalid YAML: {exc}",
                    details={"file": str(target)},
                )
            )

        tools_section = data.get("tools") or {}
        if not isinstance(tools_section, dict):
            return _env(
                PreflightError(
                    code=PREFLIGHT_INVALID_YAML,
                    message="tools section must be a mapping",
                    details={"file": str(target)},
                )
            )

        inventory: list[dict[str, Any]] = []
        for name, body in tools_section.items():
            if not isinstance(body, dict):
                continue
            params_obj = body.get("parameters") or {}
            if isinstance(params_obj, dict):
                param_names = list(params_obj.keys())
            elif isinstance(params_obj, list):
                param_names = [str(p) for p in params_obj]
            else:
                param_names = []
            inventory.append(
                {
                    "name": str(body.get("name", name)),
                    "description": body.get("description", ""),
                    "parameters": param_names,
                }
            )

        return _python_success_envelope(
            "list_tools",
            data={
                "source": "file",
                "file": str(target),
                "tools": inventory,
            },
            rows=len(inventory),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )

    def _list_tools_from_scope(
        self,
        toolsets: list[str],
        *,
        start: float,
    ) -> Envelope:
        """Enumerate tools from one or more named toolsets."""
        try:
            tool_names = sorted(get_toolsets(*toolsets))
        except KeyError as exc:
            bad = exc.args[0] if exc.args else "?"
            return PreflightError(
                code=PREFLIGHT_UNKNOWN_TOOLSET,
                message=f"Unknown toolset: {bad!r}",
                details={
                    "requested": list(toolsets),
                    "available": sorted(list_toolsets()),
                },
            ).to_envelope(
                "list_tools",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        return _python_success_envelope(
            "list_tools",
            data={
                "source": "scope",
                "toolsets": list(toolsets),
                "tools": tool_names,
            },
            rows=len(tool_names),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )
