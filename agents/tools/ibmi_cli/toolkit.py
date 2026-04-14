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
)
from .sql import (
    pase_call_wrap,
    qcmdexc_wrap,
    services_info_query,
)

logger = logging.getLogger(__name__)


def _walk_tool_dirs(tool_dirs: tuple[str, ...]) -> list[str]:
    """Discover YAML tool files under each configured directory.

    Walks one level deep — matches both flat layouts (``<dir>/*.yaml``)
    and the per-agent layout the builder writes
    (``<dir>/<agent_id>/tools.yaml``). Missing directories raise
    ``ValueError`` at construction so configuration errors are loud.
    """
    discovered: list[str] = []
    seen: set[str] = set()
    for raw in tool_dirs:
        path = Path(raw)
        if not path.is_dir():
            raise ValueError(f"tool_dirs entry is not a directory: {raw}")
        candidates: list[Path] = []
        candidates.extend(sorted(path.glob("*.yaml")))
        candidates.extend(sorted(path.glob("*.yml")))
        for sub in sorted(p for p in path.iterdir() if p.is_dir()):
            candidates.extend(sorted(sub.glob("*.yaml")))
            candidates.extend(sorted(sub.glob("*.yml")))
        for file in candidates:
            resolved = str(file.resolve())
            if resolved in seen:
                continue
            seen.add(resolved)
            discovered.append(resolved)
    return discovered


def _extract_tool_names(file_path: str) -> set[str]:
    """Load a YAML tool file and return the set of declared tool names."""
    try:
        with open(file_path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {file_path}: {exc}") from exc
    tools_section = data.get("tools") or {}
    if not isinstance(tools_section, dict):
        raise ValueError(
            f"tools section in {file_path} must be a mapping"
        )
    names: set[str] = set()
    for name, body in tools_section.items():
        if isinstance(body, dict):
            names.add(str(body.get("name", name)))
        else:
            names.add(str(name))
    return names


def _extract_tool_inventory(file_path: str) -> list[dict[str, Any]]:
    """Load a YAML tool file and return list-of-tool-dict inventory.

    Matches the shape produced by :func:`_list_tools_from_file`: one
    dict per tool with ``name``, ``description``, and flat
    ``parameters`` name list.
    """
    with open(file_path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    tools_section = data.get("tools") or {}
    if not isinstance(tools_section, dict):
        return []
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
    return inventory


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
        toolsets: list[str] | None = None,
        tool_dirs: list[str] | None = None,
        system: str | None = None,
        enable_pase: bool = False,
        **kwargs: Any,
    ) -> None:
        # --system: explicit param > IBMI_SYSTEM env > None (CLI default).
        self.system = system or os.environ.get("IBMI_SYSTEM") or None

        # Construction-time curation: toolkit's tool surface is locked
        # to the tools reachable via ``toolsets`` and/or ``tool_dirs``.
        # ``list_tools()`` is a zero-arg call that aggregates both.
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        self.tool_dirs: tuple[str, ...] = tuple(tool_dirs) if tool_dirs else ()

        allowed: set[str] = set()
        if self.toolsets:
            try:
                allowed.update(get_toolsets(*self.toolsets))
            except KeyError as exc:
                bad = exc.args[0] if exc.args else "?"
                raise ValueError(
                    f"Unknown toolset: {bad!r}. Available: {sorted(list_toolsets())}"
                ) from exc
        # Walk each configured tool_dir once at init to seed the
        # scope allowlist. Files that fail to parse raise loudly here
        # rather than crashing at run_tool time.
        self._tool_dir_files: tuple[str, ...] = tuple(
            _walk_tool_dirs(self.tool_dirs)
        )
        for file_path in self._tool_dir_files:
            allowed.update(_extract_tool_names(file_path))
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

        Precedence: explicit ``tool_dirs`` (comma-joined) wins.
        Otherwise return a comma-separated fallback path list that the
        CLI accepts natively — project tools first (where repo YAML
        lives), then user tools (where the agent builder writes new
        YAML at runtime). Both are optional; whichever exists
        contributes to the list.
        """
        if self.tool_dirs:
            return ",".join(self.tool_dirs)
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

    def list_tools(self) -> Envelope:
        """List available YAML-defined IBM i tools for this toolkit.

        Zero-argument: the tool surface is locked at construction by
        the ``toolsets`` and ``tool_dirs`` kwargs. This call aggregates
        tools from both sources into a single curated inventory.

        On name collisions, the toolset source wins; shadowed file
        entries are reported in ``data.collisions`` (omitted when
        empty). The ``data.tools`` list is sorted by name.

        Returns:
            Envelope with ``data.toolsets``, ``data.tool_dirs``,
            ``data.tools``, and optional ``data.collisions`` on
            success, or ``PREFLIGHT_NO_DISCOVERY_SOURCE`` when neither
            source is configured.
        """
        start = time.monotonic()

        if not self.toolsets and not self.tool_dirs:
            return PreflightError(
                code=PREFLIGHT_NO_DISCOVERY_SOURCE,
                message=(
                    "list_tools requires toolsets or tool_dirs to be "
                    "configured at IBMiCLITools construction."
                ),
            ).to_envelope(
                "list_tools",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        merged: dict[str, Any] = {}
        sources: dict[str, str] = {}
        collisions: list[dict[str, str]] = []

        # Toolsets first so they win deterministically on collision.
        if self.toolsets:
            try:
                toolset_inventory = get_toolsets_inventory(*self.toolsets)
            except KeyError as exc:
                bad = exc.args[0] if exc.args else "?"
                return PreflightError(
                    code=PREFLIGHT_UNKNOWN_TOOLSET,
                    message=f"Unknown toolset: {bad!r}",
                    details={
                        "requested": list(self.toolsets),
                        "available": sorted(list_toolsets()),
                    },
                ).to_envelope(
                    "list_tools",
                    elapsed_ms=(time.monotonic() - start) * 1000,
                )
            for entry in toolset_inventory:
                name = str(entry["name"])
                merged[name] = entry
                sources[name] = f"toolset:{','.join(self.toolsets)}"

        # Files second — toolset entries already in ``merged`` shadow
        # any duplicate; collisions are recorded but do not overwrite.
        for file_path in self._tool_dir_files:
            try:
                file_inventory = _extract_tool_inventory(file_path)
            except yaml.YAMLError as exc:
                return PreflightError(
                    code=PREFLIGHT_INVALID_YAML,
                    message=f"Invalid YAML: {exc}",
                    details={"file": file_path},
                ).to_envelope(
                    "list_tools",
                    elapsed_ms=(time.monotonic() - start) * 1000,
                )
            for file_entry in file_inventory:
                name = str(file_entry["name"])
                if name in merged:
                    collisions.append(
                        {
                            "name": name,
                            "winner": sources[name],
                            "shadowed": f"file:{file_path}",
                        }
                    )
                    continue
                merged[name] = file_entry
                sources[name] = f"file:{file_path}"

        inventory = sorted(merged.values(), key=lambda t: str(t["name"]))

        data: dict[str, Any] = {
            "toolsets": list(self.toolsets),
            "tool_dirs": list(self.tool_dirs),
            "tools": inventory,
        }
        if collisions:
            data["collisions"] = collisions

        return _python_success_envelope(
            "list_tools",
            data=data,
            rows=len(inventory),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )

