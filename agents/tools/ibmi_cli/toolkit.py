"""IBMiCLITools — Agno Toolkit for the ``ibmi`` CLI.

All methods return an :class:`Envelope` — a ``dict[str, Any]`` subclass
whose ``__str__`` emits canonical JSON at the Agno wire boundary.
Python callers access fields directly via ``env["ok"]``, ``env["data"]``,
etc.

SECURITY: SQL literals are escaped in :mod:`.sql`; subprocess calls
are list-of-args with ``shell=False`` always; ``list_tools`` refuses
paths outside the workspace.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import yaml

from agno.exceptions import AgentRunException
from agno.tools import Toolkit

from agents.config import (
    IBMI_CLI,
    IBMI_CLI_TIMEOUT,
    PROJECT_TOOLS_DIR,
    USER_TOOLS_DIR,
)
from agents.utils.tools import get_toolsets, get_toolsets_inventory, list_toolsets

from ._env import _scrub_child_env
from .dispatch import CommandSpec, _parse_cli_envelope
from .envelope import (
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_SCHEMA_NOT_DISCLOSED,
    PREFLIGHT_UNKNOWN_TOOLSET,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    Envelope,
    PreflightError,
    _error_envelope,
    _python_success_envelope,
)
from .preflight import (
    parse_tool_parameters,
    require_absolute_path,
    require_inquiry_verb,
    require_length_bounds,
    require_pase_enabled,
    require_toolset_scope,
    require_workspace_path,
)
from .sql import (
    pase_call_wrap,
    qcmdexc_wrap,
    services_info_query,
)

logger = logging.getLogger(__name__)


def _require_schema_disclosed(fc: Any, run_context: Any) -> None:
    """Pre-hook enforcing the list → describe → run workflow.

    Agno fires this before ``run_tool`` executes. It inspects the
    pending call's arguments and the per-session described-tool set
    carried in ``run_context.session_state``. If the target tool has
    not been described in this session, it raises
    :class:`AgentRunException` — Agno catches that, converts it to a
    recoverable tool failure, and surfaces it to the LLM so the model
    can correct course by calling ``describe_tool`` first.
    """
    arguments = getattr(fc, "arguments", None) or {}
    tool_name = arguments.get("tool_name")
    if not tool_name or not isinstance(tool_name, str):
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: run_tool requires a "
            f"'tool_name' argument. Call describe_tool(tool_name) "
            f"first to obtain the parameter schema, then call "
            f"run_tool(tool_name, parameters)."
        )

    session_state = getattr(run_context, "session_state", None)
    described: Any = None
    if isinstance(session_state, dict):
        described = session_state.get("ibmi_described")

    if not isinstance(described, (set, frozenset)) or tool_name not in described:
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: run_tool('{tool_name}', ...) "
            f"was called before describe_tool('{tool_name}'). "
            f"Call describe_tool('{tool_name}') first to see the "
            f"parameter schema (name, type, default, description), "
            f"then call run_tool with informed arguments."
        )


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
        extra_tools: list[str] | None = None,
        extra_tools_inventory: list[dict[str, Any]] | None = None,
        enable_pase: bool = False,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        # --system: explicit param > IBMI_SYSTEM env > None (CLI default).
        self.system = system or os.environ.get("IBMI_SYSTEM") or None
        # Toolset scoping mirrors ``mcp_tools([...])``. When set,
        # ``run_tool`` rejects tool names outside the allowlist.
        # ``extra_tools`` extends the allowlist with flat tool names
        # (used by the builder to whitelist a component's custom YAML).
        # ``extra_tools_inventory`` carries full per-tool metadata
        # (name, description, parameters) for ``list_tools``'s extras
        # fallback — optional, and if present its entries implicitly
        # extend ``extra_tools`` so the scope gate and the inventory
        # stay in sync.
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        inventory_meta: tuple[dict[str, Any], ...] = (
            tuple(extra_tools_inventory) if extra_tools_inventory else ()
        )
        self._extra_inventory: tuple[dict[str, Any], ...] = inventory_meta
        flat_extras: list[str] = list(extra_tools) if extra_tools else []
        for entry in inventory_meta:
            name = entry.get("name") if isinstance(entry, dict) else None
            if isinstance(name, str) and name not in flat_extras:
                flat_extras.append(name)
        self.extra_tools: tuple[str, ...] = tuple(flat_extras)
        allowed: set[str] = set()
        if self.toolsets:
            try:
                allowed.update(get_toolsets(*self.toolsets))
            except KeyError as exc:
                bad = exc.args[0] if exc.args else "?"
                raise ValueError(
                    f"Unknown toolset: {bad!r}. Available: {sorted(list_toolsets())}"
                ) from exc
        allowed.update(self.extra_tools)
        self.allowed_tools: frozenset[str] = frozenset(allowed)
        # PASE shell execution — opt-in because ``sample.pase_call`` can
        # install packages, modify IFS, start/stop services, and run
        # arbitrary scripts. Unlike ``run_cl``, there is no verb
        # allowlist that cleanly separates reads from writes for PASE.
        self.enable_pase = enable_pase

        exposed_tools: list[Any] = [
            self.run_sql,
            self.run_tool,
            self.describe_tool,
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
            exposed_tools.insert(4, self.run_pase)  # after run_cl
            confirmation_tools.append("run_pase")

        super().__init__(
            name="ibmi_cli",
            tools=exposed_tools,
            requires_confirmation_tools=confirmation_tools,
            **kwargs,
        )

        # Hard gate: run_tool must be preceded by describe_tool in the
        # same session. Agno fires pre_hook before the entrypoint;
        # raising AgentRunException from the hook produces a recoverable
        # tool failure the LLM can correct by calling describe_tool first.
        run_tool_fn = self.functions.get("run_tool")
        if run_tool_fn is not None:
            run_tool_fn.pre_hook = _require_schema_disclosed

    # ------------------------------------------------------------------
    # Internal: tools path + dispatcher
    # ------------------------------------------------------------------

    def _resolve_tools_path(self) -> str | None:
        """Resolve ``--tools <path>`` for CLI subcommands that need YAML lookup.

        Precedence: explicit ``tools_dir`` wins. Otherwise return a
        comma-separated path list that the CLI accepts natively —
        project tools first (where repo YAML lives), then user tools
        (where the agent builder writes new YAML at runtime). Both are
        optional; whichever exists contributes to the list.
        """
        if self.tools_dir:
            return self.tools_dir
        candidates: list[str] = []
        if PROJECT_TOOLS_DIR.is_dir():
            candidates.append(str(PROJECT_TOOLS_DIR))
        if USER_TOOLS_DIR.is_dir():
            candidates.append(str(USER_TOOLS_DIR))
        return ",".join(candidates) if candidates else None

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
            Envelope with rows on success or a canonical error on
            failure.
        """
        return self._dispatch(
            CommandSpec(
                tool_name="run_sql",
                argv=("sql", statement, "--read-only"),
            )
        )

    def run_tool(self, tool_name: str, parameters: str = "") -> Envelope:
        """Execute a named YAML-defined tool.

        **You MUST call describe_tool(tool_name) first in the same session.**
        Calling run_tool before describe_tool for a given tool_name raises
        PREFLIGHT_SCHEMA_NOT_DISCLOSED. The workflow is:
        list_tools → describe_tool(name) → run_tool(name, parameters).

        When the instance was constructed with a ``toolsets`` scope,
        ``tool_name`` must belong to the resolved allowlist.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: JSON object of key-value pairs, e.g.
                ``'{"limit": 10, "schema": "QSYS2"}'``. Defaults to
                ``""`` (no parameters).

        Returns:
            Envelope with the tool execution result on success or a
            canonical error on failure.
        """
        scope_err = require_toolset_scope(tool_name, self.toolsets, self.allowed_tools)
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

    def describe_tool(
        self,
        tool_name: str,
        run_context: Any = None,
    ) -> Envelope:
        """Return the parameter schema for a YAML-defined IBM i tool.

        **You MUST call this before calling run_tool for the same tool name.**
        run_tool enforces this via a pre-hook gate. The workflow is:

            1. list_tools(...)              # get available names
            2. describe_tool(name)          # get parameter schema
            3. run_tool(name, parameters)   # execute with informed arguments

        Internally wraps ``ibmi tools show <name>`` and returns the CLI
        envelope unchanged. The response's ``data`` field contains:
        ``{name, description, source, toolsets, readOnly, parameters, sql}``
        where ``parameters`` is a list of ``{name, type, default, description}``
        objects describing each argument run_tool expects.

        Args:
            tool_name: Name of the YAML tool to describe.

        Returns:
            Envelope with the tool's schema on success or a canonical
            error on failure.
        """
        scope_err = require_toolset_scope(tool_name, self.toolsets, self.allowed_tools)
        if scope_err is not None:
            return scope_err.to_envelope("describe_tool")

        envelope = self._dispatch(
            CommandSpec(
                tool_name="describe_tool",
                argv=("tools", "show", tool_name),
                use_tools_path=True,
            )
        )

        # Side effect: record successful disclosure so the run_tool
        # pre_hook gate can verify the schema was seen this session.
        # Guarded so a missing/None run_context or session_state is a
        # safe no-op (direct Python tests construct without a context).
        if envelope.get("ok") is True and run_context is not None:
            session_state = getattr(run_context, "session_state", None)
            if isinstance(session_state, dict):
                described = session_state.get("ibmi_described")
                if not isinstance(described, set):
                    described = set()
                described.add(tool_name)
                session_state["ibmi_described"] = described

        return envelope

    def list_schemas(self, filter_pattern: str = "") -> Envelope:
        """List database schemas (optional SQL LIKE pattern).

        Args:
            filter_pattern: SQL LIKE pattern (OBJECT%) to filter schema names.
                Defaults to ``""`` (no filter).

        Returns:
            Envelope with the list of schemas on success or a canonical
            error on failure.
        """
        argv: tuple[str, ...] = ("schemas",)
        if filter_pattern:
            argv = ("schemas", "--filter", filter_pattern)
        return self._dispatch(CommandSpec(tool_name="list_schemas", argv=argv))

    def list_tables(self, schema: str) -> Envelope:
        """List tables in a database schema.

        Args:
            schema: The schema name to list tables for.

        Returns:
            Envelope with the list of tables on success or a canonical
            error on failure.
        """
        return self._dispatch(
            CommandSpec(tool_name="list_tables", argv=("tables", schema))
        )

    def list_columns(self, schema: str, table: str) -> Envelope:
        """List columns for a table.

        Args:
            schema: The schema name.
            table: The table name.

        Returns:
            Envelope with the list of columns on success or a canonical
            error on failure.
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
                Defaults to ``"TABLE"``.

        Returns:
            Envelope with the object's DDL on success or a canonical
            error on failure.
        """
        return self._dispatch(
            CommandSpec(
                tool_name="describe",
                argv=("describe", object_name, "--type", object_type),
            )
        )

    def validate_sql(self, statement: str) -> Envelope:
        """Validate a SQL statement without executing it.

        Args:
            statement: The SQL statement to validate.

        Returns:
            Envelope with validation results on success or a canonical
            error on failure.
        """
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
            read_only: If True, enforce the inquiry allowlist. Defaults
                to ``True``.

        Returns:
            Envelope with the command execution result on success or a
            canonical error on failure.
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

        Returns:
            Envelope with the PASE command output on success or a
            canonical error on failure.
        """
        pase_err = require_pase_enabled(self.enable_pase)
        if pase_err is not None:
            return pase_err.to_envelope("run_pase")

        trimmed = pase_command.strip()
        length_err = require_length_bounds(trimmed, min_len=1, max_len=5000)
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
            service_name_filter: SQL LIKE pattern for ``SERVICE_NAME``
                (e.g., ``'SYSTEM_%'``). Defaults to ``""`` (no filter).

        Returns:
            Envelope with the list of SQL Services on success or a
            canonical error on failure.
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
        toolsets: list[str] | None = None,
    ) -> Envelope:
        """List available YAML-defined IBM i tools.

        Sources (``tool_path`` and ``toolsets`` are mutually exclusive):

        - ``tool_path``: inspect a specific YAML file. Returns full
          inventory with names, descriptions, and parameter schemas.
        - ``toolsets``: enumerate tools in one or more named toolsets.
          Falls back to this instance's construction-time ``toolsets``
          scope when omitted.

        When neither is given and the instance has no ``toolsets``
        scope, the fallback enumerates ``self.extra_tools`` (names
        added via the ``extra_tools`` constructor kwarg — e.g. the
        per-component custom YAML tools the builder whitelisted). If
        even that is empty, returns
        ``PREFLIGHT_NO_DISCOVERY_SOURCE``.

        Args:
            tool_path: Path to a YAML tool file inside the workspace.
                Defaults to ``None``.
            toolsets: One or more toolset names to enumerate. Defaults
                to ``None`` (falls back to instance-level scope when
                set).

        Returns:
            Envelope with ``data.source`` (``"file"``, ``"scope"``,
            or ``"extras"``) and ``data.tools`` on success or a
            canonical error on failure.
        """
        start = time.monotonic()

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

        resolved_toolsets: list[str] | None
        if toolsets is not None:
            resolved_toolsets = list(toolsets)
        elif self.toolsets:
            resolved_toolsets = list(self.toolsets)
        else:
            resolved_toolsets = None

        if tool_path:
            return self._list_tools_from_file(tool_path, start=start)
        if resolved_toolsets:
            return self._list_tools_from_scope(resolved_toolsets, start=start)

        # Fallback: surface construction-time extras as a flat
        # inventory so per-component agents whose scope is purely
        # extras (no curated toolset) can still enumerate their
        # allowed tools. Prefer the richer ``_extra_inventory`` when
        # present (carries description + parameter names from the
        # original YAML); otherwise fall back to the flat name list.
        if self._extra_inventory:
            inventory = sorted(
                (dict(entry) for entry in self._extra_inventory),
                key=lambda t: str(t.get("name", "")),
            )
            return _python_success_envelope(
                "list_tools",
                data={
                    "source": "extras",
                    "tools": inventory,
                },
                rows=len(inventory),
                elapsed_ms=(time.monotonic() - start) * 1000,
            )
        if self.extra_tools:
            flat_inventory = [
                {
                    "name": name,
                    "description": "",
                    "parameters": [],
                }
                for name in sorted(self.extra_tools)
            ]
            return _python_success_envelope(
                "list_tools",
                data={
                    "source": "extras",
                    "tools": flat_inventory,
                },
                rows=len(flat_inventory),
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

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
            inventory = get_toolsets_inventory(*toolsets)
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

        inventory.sort(key=lambda t: t["name"])

        return _python_success_envelope(
            "list_tools",
            data={
                "source": "scope",
                "toolsets": list(toolsets),
                "tools": inventory,
            },
            rows=len(inventory),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )
