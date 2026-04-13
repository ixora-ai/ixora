"""IBM i CLI toolkit — wraps the ``ibmi`` binary for DB and CL interaction.

Tools cover SQL execution, CL commands via QCMDEXC, YAML tool invocation,
schema introspection, SQL Services discovery, and YAML tool introspection.
Subprocess calls use list-of-args with ``shell`` disabled. Multi-system
routing via the ``--system`` flag (explicit param > ``IBMI_SYSTEM`` env >
CLI default). Credentials load from ``~/.ibmi/config.yaml`` (bind-mounted)
or env var fallback (``IBMI_HOST``/``USER``/``PASS``/``SYSTEM``).

SECURITY: SQL literals are escaped by doubling single quotes (Db2 rule);
f-string SQL is prohibited. Read-only is a method-signature default.
``list_tools`` refuses paths outside the project workspace.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any

import yaml

from agno.tools import Toolkit

from agents.config import IBMI_CLI, IBMI_CLI_TIMEOUT, USER_TOOLS_DIR
from agents.utils.tools import get_toolsets, list_toolsets

logger = logging.getLogger(__name__)

# CLI exit codes (semantic)
_EXIT_SUCCESS = 0
_EXIT_GENERAL = 1
_EXIT_USAGE = 2
_EXIT_QUERY = 3
_EXIT_SECURITY = 4
_EXIT_AUTH = 5

_EXIT_MESSAGES = {
    _EXIT_GENERAL: "Connection or unexpected error",
    _EXIT_USAGE: "Invalid arguments",
    _EXIT_QUERY: "SQL execution error",
    _EXIT_SECURITY: "Read-only violation",
    _EXIT_AUTH: "Authentication failure",
}

# MCP-server-only env vars that leak into the child ``ibmi`` CLI and
# cause a startup crash when ``.env`` sets them without matching key
# paths (the CLI and server share env-var namespace via the
# ``@ibm/ibmi-mcp-server`` npm package). Stripped from child env so
# the CLI falls back to ``~/.ibmi/config.yaml``.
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


class IBMiCLITools(Toolkit):
    """IBM i CLI toolkit for database introspection and SQL execution.

    Each method invokes the ``ibmi`` CLI as a subprocess and returns a
    JSON string.  When *tools_dir* is set, ``run_tool`` loads YAML tool
    definitions from that directory via ``--tools <dir>``.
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
        # --system precedence: explicit param > IBMI_SYSTEM env > None (CLI default).
        self.system = system or os.environ.get("IBMI_SYSTEM") or None
        # Toolset scoping — mirrors ``mcp_tools([...])`` shape. When set,
        # ``run_tool`` rejects tool names outside the allowlist and
        # ``list_tools()`` returns a scoped inventory instead of requiring
        # a YAML path. Empty ``toolsets`` => unrestricted (legacy behavior).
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
        # PASE shell execution — opt-in because the ``sample.pase_call``
        # UDTF can install packages, modify IFS, start/stop services, and
        # run arbitrary scripts. Unlike ``run_cl``, there is no verb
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
    # Internal helper
    # ------------------------------------------------------------------

    def _run_cli(
        self,
        *args: str,
        tools_path: str | None = None,
        system: str | None = None,
    ) -> str:
        """Execute an ``ibmi`` CLI command and return the JSON output.

        Args:
            *args: CLI subcommand args (e.g., ``"sql"``, statement).
            tools_path: Optional ``--tools`` path passthrough.
            system: Optional ``--system`` flag value. Precedence:
                explicit method param > ``self.system``.

        SECURITY: Uses list-of-args subprocess with ``shell`` disabled.
        NEVER string concat into a shell command.
        """
        cmd = [IBMI_CLI, *args, "--format", "json"]

        # Resolve --system: method param > instance default.
        # Commander parses flags anywhere, so trailing position is safe.
        resolved_system = system or self.system
        if resolved_system:
            cmd.extend(["--system", resolved_system])

        if tools_path:
            cmd.extend(["--tools", tools_path])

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
            return json.dumps(
                {"ok": False, "error": f"CLI binary not found: {IBMI_CLI}"}
            )
        except subprocess.TimeoutExpired:
            return json.dumps(
                {"ok": False, "error": f"Command timed out after {IBMI_CLI_TIMEOUT}s"}
            )

        if result.returncode == _EXIT_SUCCESS:
            return result.stdout.strip() or json.dumps({"ok": True})

        error_msg = _EXIT_MESSAGES.get(result.returncode, "Unknown error")
        stderr = result.stderr.strip()
        # CLI sometimes returns JSON errors on stdout
        if result.stdout.strip():
            return result.stdout.strip()
        return json.dumps({"ok": False, "error": error_msg, "details": stderr})

    def _resolve_tools_path(self) -> str | None:
        """Return the tools path for ``run_tool``.

        Uses the explicit ``tools_dir`` if set, otherwise searches
        ``USER_TOOLS_DIR`` for any YAML files.
        """
        if self.tools_dir:
            return self.tools_dir
        if USER_TOOLS_DIR.is_dir():
            return str(USER_TOOLS_DIR)
        return None

    # ------------------------------------------------------------------
    # Tools
    # ------------------------------------------------------------------

    def run_sql(self, statement: str) -> str:
        """Execute a SQL statement against the IBM i system.

        Runs in read-only mode. Requires user confirmation.

        Args:
            statement: The SQL statement to execute.

        Returns:
            JSON result with rows or error message.
        """
        return self._run_cli("sql", statement, "--read-only")

    def run_tool(self, tool_name: str, parameters: str = "") -> str:
        """Execute a named YAML-defined tool.

        When the instance was constructed with a ``toolsets`` scope,
        ``tool_name`` must belong to the resolved allowlist. The agent
        gets a self-correcting error that names the scope and points
        at ``list_tools`` for discovery.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: JSON string of key-value pairs for tool parameters,
                e.g. '{"limit": 10, "schema": "QSYS2"}'.

        Returns:
            JSON result from the tool execution.
        """
        if self.toolsets and tool_name not in self.allowed_tools:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Tool '{tool_name}' is not in the configured "
                        f"toolsets {list(self.toolsets)}. Call "
                        f"list_tools() to see the allowed set."
                    ),
                    "toolsets": list(self.toolsets),
                    "allowed_tools": sorted(self.allowed_tools),
                }
            )

        cmd_args = ["tool", tool_name]

        if parameters:
            try:
                params: dict[str, Any] = json.loads(parameters)
            except json.JSONDecodeError:
                return json.dumps(
                    {"ok": False, "error": f"Invalid parameters JSON: {parameters}"}
                )
            for key, value in params.items():
                cmd_args.extend([f"--{key.replace('_', '-')}", str(value)])

        return self._run_cli(*cmd_args, tools_path=self._resolve_tools_path())

    def list_schemas(self, filter_pattern: str = "") -> str:
        """List available database schemas on the IBM i system.

        Args:
            filter_pattern: Optional SQL LIKE pattern for schema names.

        Returns:
            JSON list of schemas.
        """
        args = ["schemas"]
        if filter_pattern:
            args.extend(["--filter", filter_pattern])
        return self._run_cli(*args)

    def list_tables(self, schema: str) -> str:
        """List tables in a database schema.

        Args:
            schema: The schema name to list tables for.

        Returns:
            JSON list of tables.
        """
        return self._run_cli("tables", schema)

    def list_columns(self, schema: str, table: str) -> str:
        """List columns for a table.

        Args:
            schema: The schema name.
            table: The table name.

        Returns:
            JSON list of column definitions.
        """
        return self._run_cli("columns", schema, table)

    def describe(self, object_name: str, object_type: str = "TABLE") -> str:
        """Generate DDL for a database object.

        Args:
            object_name: Fully qualified name (SCHEMA.OBJECT).
            object_type: Object type — TABLE, VIEW, INDEX, PROCEDURE, etc.

        Returns:
            JSON with DDL statement.
        """
        return self._run_cli("describe", object_name, "--type", object_type)

    def validate_sql(self, statement: str) -> str:
        """Validate a SQL statement without executing it.

        Args:
            statement: The SQL statement to validate.

        Returns:
            JSON validation result.
        """
        return self._run_cli("validate", statement)

    # ------------------------------------------------------------------
    # v1.1 Phase 4 additions — CL commands, service discovery, YAML
    # tool introspection, and multi-system routing primitives.
    # ------------------------------------------------------------------

    @staticmethod
    def _escape_sql_literal(value: str) -> str:
        """Double single quotes (Db2 SQL literal escape).

        The only sanctioned way to embed untrusted text into a SQL
        literal in this module; f-string interpolation is prohibited.
        """
        return value.replace("'", "''")

    def run_cl(self, command: str, *, read_only: bool = True) -> str:
        """Execute an IBM i CL command via ``QSYS2.QCMDEXC``.

        Read-only by default — the flag is on the method signature, not
        a runtime toggle. Requires user confirmation. The CLI does not
        expose parameter binding (see open-questions.md Q1), so the
        command is embedded into SQL with single-quote doubling
        (``_escape_sql_literal``) and passed to ``ibmi sql`` via
        list-of-args subprocess.

        Args:
            command: CL command text (e.g., ``"DSPSYSVAL SYSVAL(QMODEL)"``).
            read_only: If True (default), rejects CL verbs outside the
                inquiry allowlist (DSP/RTV/PRT/CHK) at the Python boundary.

        Returns:
            JSON result. QCMDEXC returns ``1`` on success; raw CL output
            goes to the joblog — QCMDEXC limitation, acceptable for R&D.
        """
        if read_only and not self._is_inquiry_cl(command):
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "Read-only mode: CL command does not match inquiry "
                        "verb allowlist. Set read_only=False to override."
                    ),
                    "command": command,
                }
            )

        escaped = self._escape_sql_literal(command)
        # String concat deliberately — f-string SQL is prohibited.
        statement = (
            "SELECT QSYS2.QCMDEXC('"
            + escaped
            + "') AS QCMDEXC_OK FROM SYSIBM.SYSDUMMY1"
        )
        # QCMDEXC is write-classified by the CLI gate; --no-read-only
        # is required. Python-side read-only is enforced above.
        return self._run_cli("sql", statement, "--no-read-only")

    @staticmethod
    def _is_inquiry_cl(command: str) -> bool:
        """True if the CL command starts with an inquiry verb prefix."""
        token = command.strip().upper().split(None, 1)[0] if command.strip() else ""
        return any(token.startswith(pref) for pref in ("DSP", "RTV", "PRT", "CHK"))

    def run_pase(self, pase_command: str) -> str:
        """Execute a shell command in IBM i PASE via ``sample.pase_call``.

        WRITE operation — requires confirmation at the agent layer. Only
        exposed when the toolkit was constructed with ``enable_pase=True``.

        Mirrors the archived ``execute_pase_command`` MCP tool from
        ``tools/system-actions.yaml``. Dispatches through the
        ``sample.pase_call`` UDTF, which shells out to PASE and returns
        stdout as result rows.

        **Prerequisite:** The ``sample.pase_call`` UDTF must be installed
        on the target system. If it is missing, the underlying SQL call
        fails with a Db2 catalog error — surface that error to the user
        so they know to install the UDTF.

        **PASE has no PATH set**, so commands MUST use absolute paths
        (e.g. ``/QOpenSys/pkgs/bin/yum list installed``,
        ``/QOpenSys/pkgs/bin/node --version``,
        ``/QOpenSys/usr/bin/ls /QOpenSys/pkgs/bin``). Relative commands
        like ``yum list`` will silently fail — reject them at the
        Python boundary with a helpful hint.

        Args:
            pase_command: Full path to the PASE command to execute.
                Length must be 1-5000 characters (matches the archived
                YAML constraint). Must begin with ``/``.

        Returns:
            JSON with stdout rows from the PASE command, or a structured
            error describing the failure (validation, UDTF-missing, or
            non-zero exit from the command itself).
        """
        if not self.enable_pase:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "run_pase is disabled on this IBMiCLITools "
                        "instance. Construct with enable_pase=True to "
                        "allow PASE shell execution."
                    ),
                }
            )

        trimmed = pase_command.strip()
        if not trimmed or len(trimmed) > 5000:
            return json.dumps(
                {
                    "ok": False,
                    "error": "pase_command must be 1-5000 characters.",
                }
            )

        if not trimmed.startswith("/"):
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "pase_command must be an absolute path — PASE "
                        "has no PATH set, so relative commands silently "
                        "fail."
                    ),
                    "hint": (
                        "Use full paths like '/QOpenSys/pkgs/bin/yum "
                        "list installed' or '/QOpenSys/usr/bin/ls "
                        "/QOpenSys/pkgs/bin'."
                    ),
                }
            )

        escaped = self._escape_sql_literal(trimmed)
        # String concat deliberately — f-string SQL is prohibited
        # (same rule as ``run_cl``). The UDTF signature takes a single
        # string argument and returns a result set of stdout lines.
        statement = (
            "SELECT * FROM TABLE(sample.pase_call('" + escaped + "'))"
        )
        # sample.pase_call is write-classified by the CLI gate because
        # it can mutate system state; ``--no-read-only`` is required.
        return self._run_cli("sql", statement, "--no-read-only")

    def discover_services(self, service_name_filter: str = "") -> str:
        """Enumerate IBM i SQL Services via the catalog view.

        Progressive disclosure primitive — agent-facing "grep" for IBM i
        capabilities without a hand-curated tool registry. Pure read.
        The LIKE pattern is sanitized via ``_escape_sql_literal``.

        Args:
            service_name_filter: Optional SQL LIKE pattern for
                ``SERVICE_NAME`` (e.g., ``'SYSTEM_%'``).

        Returns:
            JSON list with schema/name/example columns.
        """
        # Column names verified against the catalog view on an i 7.5
        # system (TR notes: SERVICE_SCHEMA_NAME, not SERVICE_SCHEMA).
        base_select = (
            "SELECT SERVICE_SCHEMA_NAME, SERVICE_NAME, "
            "SERVICE_CATEGORY, EXAMPLE FROM QSYS2.SERVICES_INFO "
        )
        order_by = "ORDER BY SERVICE_SCHEMA_NAME, SERVICE_NAME"
        if service_name_filter:
            escaped = self._escape_sql_literal(service_name_filter)
            statement = (
                base_select
                + "WHERE SERVICE_NAME LIKE '"
                + escaped
                + "' "
                + order_by
            )
        else:
            statement = base_select + order_by
        return self._run_cli("sql", statement, "--read-only")

    def list_tools(self, yaml_path: str = "") -> str:
        """Return the inventory of a YAML toolset file (meta-introspection).

        Two modes:

        1. **Scoped view** — called with no ``yaml_path`` while the
           instance has a configured ``toolsets`` scope. Returns the
           resolved allowlist so the agent can discover the tools it is
           allowed to run without hitting the filesystem.
        2. **File view** — called with a ``yaml_path``. Resolves the
           path under ``Path.cwd()`` and refuses paths outside the
           workspace. Does NOT execute the tools (use ``run_tool``).

        Args:
            yaml_path: Path to a tool YAML file. Leave empty to get the
                scoped inventory (requires ``toolsets`` at construction).

        Returns:
            JSON with the scoped view or a ``file`` + ``tools`` inventory.
        """
        if not yaml_path:
            if self.toolsets:
                return json.dumps(
                    {
                        "ok": True,
                        "toolsets": list(self.toolsets),
                        "tools": sorted(self.allowed_tools),
                    }
                )
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "No yaml_path provided and this toolkit has no "
                        "configured toolsets scope. Either pass a path "
                        "to a YAML file or construct IBMiCLITools with "
                        "toolsets=[...]."
                    ),
                }
            )

        target = Path(yaml_path).resolve()
        cwd = Path.cwd().resolve()
        try:
            target.relative_to(cwd)
        except ValueError:
            return json.dumps(
                {"ok": False, "error": f"Path outside workspace: {yaml_path}"}
            )

        if not target.is_file():
            return json.dumps(
                {"ok": False, "error": f"File not found: {yaml_path}"}
            )

        try:
            with target.open("r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        except yaml.YAMLError as exc:
            return json.dumps({"ok": False, "error": f"Invalid YAML: {exc}"})

        # Canonical ixora/ibmi YAML shape: tools is a mapping of
        # tool-name -> body (description, parameters, ...).
        tools_section = data.get("tools") or {}
        inventory: list[dict[str, Any]] = []
        if not isinstance(tools_section, dict):
            return json.dumps(
                {
                    "ok": False,
                    "error": "tools section must be a mapping",
                    "file": str(target),
                }
            )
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
        return json.dumps(
            {"ok": True, "file": str(target), "tools": inventory}
        )
