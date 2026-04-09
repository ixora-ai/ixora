"""IBM i CLI toolkit — wraps the ``ibmi`` binary for database interaction.

Provides 7 tools for SQL execution, YAML tool invocation, and schema
introspection.  All tools call the CLI via :func:`subprocess.run` and
return structured JSON strings.
"""

from __future__ import annotations

import json
import logging
import subprocess
from typing import Any

from agno.tools import Toolkit

from agents.config import IBMI_CLI, IBMI_CLI_TIMEOUT, USER_TOOLS_DIR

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


class IBMiCLITools(Toolkit):
    """IBM i CLI toolkit for database introspection and SQL execution.

    Each method invokes the ``ibmi`` CLI as a subprocess and returns a
    JSON string.  When *tools_dir* is set, ``run_tool`` loads YAML tool
    definitions from that directory via ``--tools <dir>``.
    """

    def __init__(self, *, tools_dir: str | None = None, **kwargs: Any) -> None:
        self.tools_dir = tools_dir
        super().__init__(
            name="ibmi_cli",
            tools=[
                self.run_sql,
                self.run_tool,
                self.list_schemas,
                self.list_tables,
                self.list_columns,
                self.describe,
                self.validate_sql,
            ],
            requires_confirmation_tools=["run_sql"],
            **kwargs,
        )

    # ------------------------------------------------------------------
    # Internal helper
    # ------------------------------------------------------------------

    def _run_cli(self, *args: str, tools_path: str | None = None) -> str:
        """Execute an ``ibmi`` CLI command and return the JSON output."""
        cmd = [IBMI_CLI, *args, "--format", "json"]
        # TODO: add --system flag for multi-system support (SYSTEM_ID from config)
        if tools_path:
            cmd.extend(["--tools", tools_path])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=IBMI_CLI_TIMEOUT,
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

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: JSON string of key-value pairs for tool parameters,
                e.g. '{"limit": 10, "schema": "QSYS2"}'.

        Returns:
            JSON result from the tool execution.
        """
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
