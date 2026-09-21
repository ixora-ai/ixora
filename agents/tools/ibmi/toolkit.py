"""IBMiToolkit — Agno toolkit that runs IBM i tools through the MCP server.

A fixed, small surface of progressive-disclosure methods
(``list_tools`` → ``describe_tool`` → ``run_tool``, plus SQL and introspection
helpers). Discovery reads the local ``toolsets.json`` (see :mod:`.discovery`);
execution dispatches to ``ibmi-mcp-server`` via ``tools/call``.

The class subclasses :class:`~agno.tools.mcp.MCPTools` so Agno drives its
connection lifecycle, but it registers **only its own methods** as agent
functions — never the server's tools. Every method returns an
:class:`~.envelope.Envelope`. The heavy lifting lives in collaborators:

- :mod:`.scope` — resolve the per-call tool scope.
- :mod:`.discovery` — answer list/describe from ``toolsets.json`` (no MCP).
- :mod:`.dispatch` — parse a ``CallToolResult`` / exception into an Envelope.
- :mod:`.preflight` / :mod:`.sql` — pure validators and SQL builders.

This module is left with the Agno wiring (registration, the describe→run gate),
the MCP dispatch chokepoint, and thin per-tool methods.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Literal

from agno.exceptions import AgentRunException
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.utils.tools import get_toolsets, list_toolsets
from auth.context import MCP_AUTH_MODE
from config import settings

from .backends import CLIBackend, IBMiBackend, MapepireBackend, MCPBackend
from .discovery import (
    describe_tool_schema,
    list_tools_envelope,
    list_toolsets_envelope,
    read_only_hint,
)
from .envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_SCHEMA_NOT_DISCLOSED,
    RUNTIME_CL_COMMAND_FAILED,
    Envelope,
    PreflightError,
    Source,
    _error_envelope,
    _python_success_envelope,
    elapsed_ms_since,
)
from .preflight import (
    DESCRIBE_OBJECT_TYPES,
    RELATED_OBJECT_TYPES,
    coerce_tool_parameters,
    require_identifier,
    require_inquiry_verb,
    require_nonempty,
    require_object_type,
    require_read_only_sql,
    require_toolset_scope,
    split_object_name,
)
from .scope import Scope, resolve_scope
from .sql import qcmdexc_wrap, services_info_query

logger = logging.getLogger(__name__)

_CONFIRMATION_TOOLS = ("validate_and_run_sql", "run_cl")


def _has_control_char(text: str) -> bool:
    """True if ``text`` carries any control char — C0 (incl. tab/newline), DEL,
    or the C1 range. A CL command is a single line, so any of these can only
    smuggle a second command past the inquiry-verb gate."""
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in text)


def _require_schema_disclosed(fc: Any, run_context: Any) -> None:
    """Pre-hook enforcing the list → describe → run workflow.

    Agno fires this before ``run_tool`` executes. It inspects the pending
    call's arguments and the per-session described-tool set in
    ``run_context.session_state``. If the target tool has not been described
    this session, it raises :class:`AgentRunException` — Agno converts that to a
    recoverable tool failure so the model self-corrects by calling
    ``describe_tool`` first.
    """
    arguments = getattr(fc, "arguments", None) or {}
    tool_name = arguments.get("tool_name")
    if not tool_name or not isinstance(tool_name, str):
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: run_tool requires a 'tool_name' "
            f"argument. Call describe_tool(tool_name) first to obtain the "
            f"parameter schema, then call run_tool(tool_name, parameters)."
        )

    if tool_name not in _disclosed_tools(run_context):
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: run_tool('{tool_name}', ...) was "
            f"called before describe_tool('{tool_name}'). Call "
            f"describe_tool('{tool_name}') first to see the parameter schema "
            f"(name, type, default, description), then call run_tool with "
            f"informed arguments."
        )


def _disclosed_tools(run_context: Any) -> list[str] | set[Any] | frozenset[Any]:
    """The tools described this session.

    ``ibmi_described`` round-trips to the DB as JSON, so it is normally a list;
    set/frozenset are accepted for the direct-Python test path. A missing
    run_context or session_state reads as "nothing described".
    """
    session_state = getattr(run_context, "session_state", None)
    described = (
        session_state.get("ibmi_described") if isinstance(session_state, dict) else None
    )
    return described if isinstance(described, (list, set, frozenset)) else []


def _record_disclosure(run_context: Any, tool_name: str) -> None:
    """Record a successful ``describe_tool`` so the run_tool gate can verify it.

    ``ibmi_described`` is a list (not a set) because session_state is
    JSON-serialized to the DB on pause/resume. A missing/None run_context or
    session_state is a safe no-op (direct-Python tests construct without one).
    """
    session_state = getattr(run_context, "session_state", None)
    if not isinstance(session_state, dict):
        return
    described = session_state.get("ibmi_described")
    if not isinstance(described, list):
        described = []
    if tool_name not in described:
        described.append(tool_name)
    session_state["ibmi_described"] = described


def _qcmdexc_failed(data: Any) -> bool:
    """QCMDEXC returns 1 on success, -1 on failure; the wrapping SELECT succeeds
    either way, so a -1 row must be reported as a failure."""
    row = data[0] if isinstance(data, list) and data else None
    return isinstance(row, dict) and -1 in row.values()


class IBMiToolkit(MCPTools):
    """IBM i toolkit — a fixed progressive-disclosure surface over MCP.

    Subclasses :class:`~agno.tools.mcp.MCPTools` so Agno drives the connection
    lifecycle, but registers **only its own methods** as agent functions (never
    the server's tools). Every method returns an :class:`~.envelope.Envelope`
    whose ``__str__`` emits canonical JSON at the Agno wire boundary; Python
    callers access fields directly.
    """

    def __init__(
        self,
        *,
        tools_dir: str | None = None,
        system: str | None = None,
        toolsets: list[str] | None = None,
        enable_yaml_tools: bool = True,
        backend: Literal["mcp", "cli", "mapepire"] = "mcp",
        url: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        self._enable_yaml_tools = enable_yaml_tools
        # ``system`` is retained for logging/identity only. The MCP server binds
        # its IBM i pool at the connection level (one pool per deployment), so
        # per-call ``--system`` selection has no MCP equivalent.
        self.system = system or settings.system.ibmi_system or None
        # Construction-time scope is the static-agent path — an agent passes a
        # curated ``toolsets`` list and shares one instance. Per-call dynamic
        # scope (builder-registered agents) comes from run_context.dependencies
        # and overrides these defaults when present (see :func:`resolve_scope`).
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        self.allowed_tools: frozenset[str] = self._resolve_static_allowed()

        # Per-request IBM i auth (ibmi mode) rides on a header_provider that
        # reads the request's bearer token from a contextvar; static mode uses
        # one shared anonymous session. Either way the methods call
        # ``get_session_for_run`` so the correct session is used.
        mcp_kwargs: dict[str, Any] = dict(kwargs)
        if MCP_AUTH_MODE == "ibmi" and "header_provider" not in mcp_kwargs:
            from auth.mcp_tokens import mcp_header_provider

            mcp_kwargs["header_provider"] = mcp_header_provider
            mcp_kwargs.setdefault("refresh_connection", True)
        # Source the per-call timeout from config so every construction path —
        # including the raw ``IBMiToolkit()`` builder path — honors
        # ``MCP_TOOL_TIMEOUT_SECONDS`` instead of falling back to MCPTools' 10s.
        mcp_kwargs.setdefault("timeout_seconds", settings.mcp.tool_timeout_seconds)
        # Without an explicit name MCPTools derives one from the URL, and
        # ``Toolkit.__init__`` freezes ``id`` from whatever name it was built
        # with — so the id would vary by endpoint. Callers needing a distinct
        # registry identity (the builder's CLI-backed instance) pass ``name=``.
        mcp_kwargs.setdefault("name", "ibmi")

        super().__init__(
            url=url or settings.mcp.url,
            transport="streamable-http",
            include_tools=None,  # never auto-register the server's tools
            **mcp_kwargs,
        )

        # Execution backend. "mcp" (the default) dispatches through this
        # instance's inherited MCPTools session — every static / curated agent
        # and the builder meta-agent. "cli" (the registry's builder singleton)
        # shells out to the bundled ``ibmi`` binary. "mapepire" (prototype)
        # runs the statement in-process over the Mapepire WebSocket protocol.
        # Neither of the latter opens an MCP connection. The preflight/scope/
        # HITL prologue stays in this class, so every backend inherits
        # identical gating.
        self._backend_kind = backend
        self._backend: IBMiBackend
        if backend == "cli":
            self._backend = CLIBackend(system=self.system)
        elif backend == "mapepire":
            self._backend = MapepireBackend(
                request_timeout=float(mcp_kwargs["timeout_seconds"])
            )
        else:
            self._backend = MCPBackend(self)

        # Register our own methods immediately so the surface is available for
        # introspection without a live connection. ``build_tools`` re-runs this
        # when Agno connects — but never lists server tools.
        self._register_own_methods()

    def _resolve_static_allowed(self) -> frozenset[str]:
        """Flat allow-set from the construction-time ``toolsets`` (may be empty)."""
        if not self.toolsets:
            return frozenset()
        try:
            return frozenset(get_toolsets(*self.toolsets))
        except KeyError as exc:
            bad = exc.args[0] if exc.args else "?"
            raise ValueError(
                f"Unknown toolset: {bad!r}. Available: {sorted(list_toolsets())}"
            ) from exc

    # ------------------------------------------------------------------
    # Registration — only our own methods, never the server's tools
    # ------------------------------------------------------------------

    async def connect(self, force: bool = False) -> None:  # type: ignore[override]
        """Connect only when a per-request token is available (ibmi mode).

        In ibmi (per-request auth) mode the real MCP session needs a Bearer token
        that only exists during a run — the auth middleware resolves it into the
        ``mcp_auth_token`` contextvar, read by the ``header_provider``. Our fixed
        tool methods don't thread ``run_context``, so agno's temporary-session
        path isn't used; dispatch falls back to ``self.session``, which therefore
        must carry the request's token.

        So in ibmi mode: when no token is available (app startup) skip the eager
        connect — otherwise it opens an unauthenticated session, 401s, and crashes
        the lifespan via an anyio cross-task teardown. When a token IS available
        (inside a run — the backend retries ``connect(force=True)`` in the run
        task), do the real connect; ``_connect`` injects the token via the
        header_provider, binding ``self.session`` to this request's connection.
        Static (none) mode keeps the eager startup connect unchanged.

        The mapepire backend never needs the MCP session at all — it only
        registers the method surface. (The cli backend keeps the legacy eager
        connect so its behavior is unchanged.)
        """
        if self._backend_kind == "mapepire" or (
            MCP_AUTH_MODE == "ibmi" and not self._call_header_provider()
        ):
            await self.build_tools()
            self._initialized = True
            return
        await super().connect(force=force)

    async def build_tools(self) -> None:  # type: ignore[override]
        """Agno calls this on connect — register OUR methods, not the server's."""
        self._register_own_methods()

    def _register_own_methods(self) -> None:
        """Populate ``self.functions`` with the fixed toolkit surface.

        ``run_sql`` is intentionally omitted — the LLM-facing SQL entry is
        ``validate_and_run_sql`` (validates first, confirmation-gated). Exposing
        both would let the model bypass validation + confirmation. Schemas are
        derived from each method's signature/docstring via
        ``Function.process_entrypoint``, so the advertised surface is identical
        regardless of backend.
        """
        method_map: dict[str, Any] = {
            "run_cl": self.run_cl,
            "list_schemas": self.list_schemas,
            "list_tables": self.list_tables,
            "list_columns": self.list_columns,
            "list_related": self.list_related,
            "describe": self.describe,
            "validate_sql": self.validate_sql,
            "discover_services": self.discover_services,
            "validate_and_run_sql": self.validate_and_run_sql,
        }
        if self._enable_yaml_tools:
            method_map["describe_tool"] = self.describe_tool
            method_map["run_tool"] = self.run_tool
            method_map["list_tools"] = self.list_tools
            if self.toolsets:
                method_map["list_toolsets"] = self.list_toolsets

        self.functions.clear()
        for name, entrypoint in method_map.items():
            function = Function(
                name=name,
                entrypoint=entrypoint,
                requires_confirmation=name in _CONFIRMATION_TOOLS,
            )
            # process_entrypoint derives the JSON schema but unbinds the method;
            # re-attach the bound method so ``entrypoint.__self__`` is this
            # toolkit (the registry's rehydrate path binds DB agents this way).
            function.process_entrypoint()
            function.entrypoint = entrypoint
            self.functions[name] = function

        # Hard gate: run_tool must be preceded by describe_tool in the same
        # session. Raising AgentRunException from the pre_hook produces a
        # recoverable failure the LLM corrects by calling describe_tool first.
        run_tool_function = self.functions.get("run_tool")
        if run_tool_function is not None:
            run_tool_function.pre_hook = _require_schema_disclosed

    # ------------------------------------------------------------------
    # Per-call scope
    # ------------------------------------------------------------------

    def _resolve_scope(self, run_context: Any) -> Scope:
        """Resolve the per-call :class:`Scope` (builder deps override __init__ scope)."""
        return resolve_scope(run_context, self.toolsets, self.allowed_tools)

    # ------------------------------------------------------------------
    # Backend dispatch
    # ------------------------------------------------------------------

    async def _dispatch(
        self,
        tool_name: str,
        params: dict[str, Any],
        *,
        run_context: Any = None,
        envelope_tool: str | None = None,
    ) -> Envelope:
        """Dispatch one tool call through the active backend and log the outcome.

        ``tool_name`` is the server tool to invoke (or the YAML tool name for
        ``run_tool``); ``envelope_tool`` is the toolkit method label recorded in
        ``ixora.tool`` (e.g. ``run_cl`` dispatches ``execute_sql``). The backend
        (MCP or CLI) owns the transport and returns a fully-formed Envelope for
        both success and failure; this method only labels, logs, and returns it.
        """
        label = envelope_tool or tool_name
        envelope = await self._backend.dispatch(
            tool_name, params, label=label, run_context=run_context
        )
        if envelope.ok:
            level = "info"
        elif (envelope.error_code or "").startswith(("RUNTIME_", "ENVELOPE_")):
            level = "error"
        else:
            level = "warning"
        self._log(
            label,
            tool_name,
            len(params),
            envelope.elapsed_ms,
            envelope.error_code,
            level,
        )
        return envelope

    def _log(
        self,
        tool_label: str,
        mcp_tool: str,
        param_count: int,
        elapsed_ms: float,
        error_code: str | None,
        level: str,
    ) -> None:
        """Structured log line per dispatch. Never logs raw SQL or params."""
        getattr(logger, level)(
            "ibmi.invoke",
            extra={
                "ibmi_tool": tool_label,
                "ibmi_mcp_tool": mcp_tool,
                "ibmi_param_count": param_count,
                "ibmi_system": self.system,
                "ibmi_elapsed_ms": round(elapsed_ms, 2),
                "ibmi_error_code": error_code,
            },
        )

    # ------------------------------------------------------------------
    # SQL + CL methods
    # ------------------------------------------------------------------

    async def run_sql(self, statement: str) -> Envelope:
        """Execute a SQL statement against the IBM i system (read-only).

        NOT registered with the toolkit — see ``_register_own_methods``. The
        LLM-facing SQL entry is :meth:`validate_and_run_sql`. Kept for internal
        callers and tests that need direct dispatch.

        Args:
            statement: The SQL statement to execute.

        Returns:
            Envelope with rows on success or a canonical error on failure.
        """
        err = require_nonempty(statement, "statement") or self._read_only_gate(
            statement
        )
        if err is not None:
            return err.to_envelope("run_sql")
        return await self._dispatch(
            "execute_sql", {"sql": statement}, envelope_tool="run_sql"
        )

    async def validate_and_run_sql(self, statement: str) -> Envelope:
        """Validate a SQL statement and execute it if valid (read-only).

        Runs :meth:`validate_sql` first; if validation fails, returns that
        envelope unchanged and skips execution. Under the read-only floor the
        statement must be a single query: a lexical check runs before the
        parse, and the parser's ``SQL_STATEMENT_TYPE`` is checked after it.
        Requires user confirmation.

        Args:
            statement: The SQL statement to validate and execute.

        Returns:
            Envelope with rows on success, the validation error envelope if
            validation fails, or a canonical error on dispatch failure.
        """
        err = require_nonempty(statement, "statement") or self._read_only_gate(
            statement
        )
        if err is not None:
            return err.to_envelope("run_sql")
        validation = await self.validate_sql(statement)
        if not validation.ok:
            return validation
        err = self._read_only_statement_type(validation)
        if err is not None:
            return err.to_envelope("run_sql")
        return await self._dispatch(
            "execute_sql", {"sql": statement}, envelope_tool="run_sql"
        )

    @staticmethod
    def _read_only_gate(statement: str) -> PreflightError | None:
        if not settings.tools.ibmi_read_only:
            return None
        return require_read_only_sql(statement)

    @staticmethod
    def _read_only_statement_type(validation: Envelope) -> PreflightError | None:
        """Reject a parsed statement whose type is not ``QUERY`` (read-only floor).

        ``QSYS2.PARSE_STATEMENT`` tags every referenced object with the
        statement's type; an object-less statement (``VALUES 1``) yields no
        rows and passes, as the lexical gate already vetted it.
        """
        if not settings.tools.ibmi_read_only:
            return None
        data = validation.get("data")
        rows = data.get("referenced_objects") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return None
        types = {
            str(r["SQL_STATEMENT_TYPE"]).upper()
            for r in rows
            if isinstance(r, dict) and r.get("SQL_STATEMENT_TYPE")
        }
        if types - {"QUERY"}:
            return PreflightError(
                code=PREFLIGHT_READ_ONLY_VIOLATION,
                message=(
                    "Read-only mode: the parser classified this statement as "
                    f"{sorted(types - {'QUERY'})}; only queries may run."
                ),
                details={"statement_types": sorted(types)},
            )
        return None

    async def validate_sql(self, statement: str) -> Envelope:
        """Surface the objects a SQL statement references (syntactic parse).

        Backed by the server's ``validate_query``. Two limits the caller must
        know (both server-side): it is NOT a full validity check — a
        syntactically-invalid statement and a valid object-less one (e.g.
        ``VALUES 1``) both return an empty list with ``ok:true`` — and it does
        NOT verify referenced columns/tables exist. Real errors are caught at
        execution time by :meth:`validate_and_run_sql`.

        Args:
            statement: The SQL statement to inspect.

        Returns:
            Envelope with the referenced-object list on success or a canonical
            error on failure.
        """
        err = require_nonempty(statement, "statement")
        if err is not None:
            return err.to_envelope("validate_sql")
        env = await self._dispatch(
            "validate_query", {"sql_statement": statement}, envelope_tool="validate_sql"
        )
        # Reframe the success payload so ok:true is unambiguous — it means
        # "parsed and inspected", NOT "valid".
        if env.ok:
            env["data"] = {
                "referenced_objects": env.data,
                "note": (
                    "Syntactic parse only: lists the objects this statement "
                    "references. An empty list does NOT mean invalid — a valid "
                    "object-less statement (e.g. 'VALUES 1') also yields []. This "
                    "does not verify validity or that objects exist; run_sql / "
                    "validate_and_run_sql is the authoritative gate."
                ),
            }
        return env

    async def run_cl(self, command: str, *, read_only: bool = True) -> Envelope:
        """Execute an IBM i CL command via ``QSYS2.QCMDEXC``.

        Read-only by default — rejects CL verbs outside the inquiry allowlist
        (DSP/RTV/PRT/CHK) at the Python boundary. Requires user confirmation.
        QCMDEXC returns ``1`` on success; raw CL output goes to the joblog.

        Args:
            command: CL command text (e.g. ``"DSPSYSVAL SYSVAL(QMODEL)"``).
            read_only: If True, enforce the inquiry allowlist. Defaults to True.

        Returns:
            Envelope with the command result on success or a canonical error.
        """
        err = require_nonempty(command, "command")
        if err is not None:
            return err.to_envelope("run_cl")
        if _has_control_char(command):
            return PreflightError(
                code=PREFLIGHT_INVALID_INPUT,
                message="CL command must be a single line (no control characters).",
            ).to_envelope("run_cl")
        if read_only:
            verb_err = require_inquiry_verb(command)
            if verb_err is not None:
                return verb_err.to_envelope("run_cl")

        env = await self._dispatch(
            "execute_sql", {"sql": qcmdexc_wrap(command)}, envelope_tool="run_cl"
        )
        if env.ok and _qcmdexc_failed(env.data):
            return _error_envelope(
                "run_cl",
                RUNTIME_CL_COMMAND_FAILED,
                f"CL command failed (QCMDEXC returned -1): {command}. "
                "Check the joblog for the CPF message.",
                source=Source.RUNTIME,
                elapsed_ms=env.elapsed_ms,
            )
        return env

    async def discover_services(self, service_name_filter: str = "") -> Envelope:
        """Enumerate IBM i SQL Services via ``QSYS2.SERVICES_INFO`` (pure read).

        Args:
            service_name_filter: SQL LIKE pattern for ``SERVICE_NAME`` (e.g.
                ``'SYSTEM_%'``). Defaults to ``""`` (no filter).

        Returns:
            Envelope with the list of SQL Services on success or a canonical
            error on failure.
        """
        query = services_info_query(service_name_filter or None)
        return await self._dispatch(
            "execute_sql", {"sql": query}, envelope_tool="discover_services"
        )

    # ------------------------------------------------------------------
    # Schema introspection methods
    # ------------------------------------------------------------------

    async def list_schemas(self, filter_pattern: str = "") -> Envelope:
        """List database schemas (optional SQL LIKE pattern).

        Args:
            filter_pattern: SQL LIKE pattern (OBJECT%) to filter schema names.
                Defaults to ``""`` (no filter).

        Returns:
            Envelope with the list of schemas on success or a canonical error.
        """
        # include_system=True keeps Q*/SYS* schemas visible (the server default
        # hides them).
        params: dict[str, Any] = {"include_system": True}
        if filter_pattern:
            params["filter"] = filter_pattern
        return await self._dispatch("list_schemas", params)

    async def list_tables(self, schema: str) -> Envelope:
        """List tables in a database schema.

        Args:
            schema: The schema name to list tables for.

        Returns:
            Envelope with the list of tables on success or a canonical error.
        """
        err = require_identifier(schema, "schema")
        if err is not None:
            return err.to_envelope("list_tables")
        return await self._dispatch(
            "list_tables_in_schema",
            {"schema_name": schema},
            envelope_tool="list_tables",
        )

    async def list_columns(self, schema: str, table: str) -> Envelope:
        """List columns for a table.

        Args:
            schema: The schema name.
            table: The table name.

        Returns:
            Envelope with the list of columns on success or a canonical error.
        """
        err = require_identifier(schema, "schema") or require_identifier(table, "table")
        if err is not None:
            return err.to_envelope("list_columns")
        return await self._dispatch(
            "get_table_columns",
            {"schema_name": schema, "table_name": table},
            envelope_tool="list_columns",
        )

    async def list_related(
        self, schema: str, table: str, object_type: str = ""
    ) -> Envelope:
        """List objects that depend on a database file (indexes, views, triggers, ...).

        Backed by ``SYSTOOLS.RELATED_OBJECTS``. Useful before changing or
        dropping a table: shows what would be affected.

        Args:
            schema: Library containing the file (e.g. ``QIWS``).
            table: System name of the file (e.g. ``QCUSTCDT``).
            object_type: Optional filter — one of ALIAS, FOREIGN KEY, FUNCTION,
                HISTORY TABLE, INDEX, KEYED LOGICAL FILE, LOGICAL FILE, MASK,
                MATERIALIZED QUERY TABLE, PERMISSION, PROCEDURE, TEXT INDEX,
                TRIGGER, VARIABLE, VIEW, XML SCHEMA. Empty returns every type.

        Returns:
            Envelope with one row per dependent object or a canonical error.
        """
        err = require_identifier(schema, "schema") or require_identifier(table, "table")
        if err is None and object_type:
            err = require_object_type(object_type, RELATED_OBJECT_TYPES, "object_type")
        if err is not None:
            return err.to_envelope("list_related")
        params: dict[str, Any] = {"library_name": schema, "file_name": table}
        if object_type:
            params["object_type_filter"] = object_type.strip().upper()
        return await self._dispatch(
            "get_related_objects", params, envelope_tool="list_related"
        )

    async def describe(self, object_name: str, object_type: str = "TABLE") -> Envelope:
        """Generate DDL for a database object.

        Args:
            object_name: Object name, optionally schema-qualified
                (``SCHEMA.OBJECT``). Unqualified names default to ``QSYS2``.
            object_type: TABLE, VIEW, INDEX, PROCEDURE, ... Defaults to ``"TABLE"``.

        Returns:
            Envelope with the object's DDL on success or a canonical error.
        """
        err = require_identifier(object_name, "object_name") or require_object_type(
            object_type, DESCRIBE_OBJECT_TYPES, "object_type"
        )
        if err is not None:
            return err.to_envelope("describe")
        split = split_object_name(object_name)
        if isinstance(split, PreflightError):
            return split.to_envelope("describe")
        library, name = split
        object_type = object_type.strip().upper()
        params: dict[str, Any] = {"object_name": name, "object_type": object_type}
        if library is not None:
            params["object_library"] = library
        return await self._dispatch(
            "describe_sql_object", params, envelope_tool="describe"
        )

    # ------------------------------------------------------------------
    # YAML tool discovery + execution
    # ------------------------------------------------------------------

    async def run_tool(
        self,
        tool_name: str,
        parameters: dict[str, Any] | str | None = None,
        run_context: Any = None,
    ) -> Envelope:
        """Execute a named YAML-defined tool via the MCP server.

        **You MUST call describe_tool(tool_name) first in the same session.**
        The workflow is: list_tools → describe_tool(name) → run_tool(name, params).
        Per-call scope is resolved from ``run_context.dependencies`` (builder
        agents) with fallback to the construction-time ``toolsets`` scope.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: Key-value pairs for the tool's parameters. Accepts a
                native dict (preferred) or a JSON string (legacy). Defaults to
                ``None`` / no params.

        Returns:
            Envelope with the tool result on success or a canonical error.
        """
        name_err = require_nonempty(tool_name, "tool_name")
        if name_err is not None:
            return name_err.to_envelope("run_tool")

        scope = self._resolve_scope(run_context)
        scope_err = require_toolset_scope(
            tool_name, scope.toolsets, scope.allowed, scope.scoped
        )
        if scope_err is not None:
            return scope_err.to_envelope("run_tool")

        # run_tool has no confirmation gate, so a write-capable tool
        # (readOnlyHint=false, e.g. execute_cl_command) must NOT be dispatchable
        # here — that would bypass the HITL gate run_cl/validate_and_run_sql
        # enforce. Route writes through those instead.
        if read_only_hint(tool_name, scope) is False:
            return PreflightError(
                code=PREFLIGHT_READ_ONLY_VIOLATION,
                message=(
                    f"Tool '{tool_name}' is a write operation (readOnlyHint=false) "
                    f"and cannot be run via run_tool, which has no confirmation gate. "
                    f"To perform the equivalent write with confirmation, reconstruct "
                    f"the operation and run it directly: SQL statements (e.g. "
                    f"REFRESH TABLE, GRTOBJAUT) via validate_and_run_sql, and CL "
                    f"commands via run_cl. Call describe_tool('{tool_name}') first "
                    f"to confirm what it does."
                ),
                details={"tool": tool_name},
            ).to_envelope("run_tool")

        params, param_err = coerce_tool_parameters(parameters)
        if param_err is not None:
            return param_err.to_envelope("run_tool")

        return await self._dispatch(
            tool_name, params or {}, run_context=run_context, envelope_tool="run_tool"
        )

    def describe_tool(self, tool_name: str, run_context: Any = None) -> Envelope:
        """Return the parameter schema for a YAML-defined IBM i tool.

        **You MUST call this before calling run_tool for the same tool name.**
        The workflow is: list_tools → describe_tool(name) → run_tool(name, params).
        Reads the schema locally from ``toolsets.json`` (and the agent's own
        ``ibmi_extra_inventory``) — discovery never needs the MCP server. The
        returned ``data`` is ``{name, description, parameters, toolsets,
        read_only?}``.

        Args:
            tool_name: Name of the YAML tool to describe.

        Returns:
            Envelope with the tool's schema on success or a canonical error.
        """
        start = time.monotonic()
        name_err = require_nonempty(tool_name, "tool_name")
        if name_err is not None:
            return name_err.to_envelope(
                "describe_tool", elapsed_ms=elapsed_ms_since(start)
            )

        scope = self._resolve_scope(run_context)
        scope_err = require_toolset_scope(
            tool_name, scope.toolsets, scope.allowed, scope.scoped
        )
        if scope_err is not None:
            return scope_err.to_envelope(
                "describe_tool", elapsed_ms=elapsed_ms_since(start)
            )

        schema = describe_tool_schema(tool_name, scope)
        if isinstance(schema, PreflightError):
            return schema.to_envelope(
                "describe_tool", elapsed_ms=elapsed_ms_since(start)
            )

        # Side effect: record disclosure so the run_tool pre_hook can verify the
        # schema was seen this session.
        _record_disclosure(run_context, tool_name)
        return _python_success_envelope(
            "describe_tool", data=schema, rows=1, elapsed_ms=elapsed_ms_since(start)
        )

    def list_tools(
        self,
        tool_path: str | None = None,
        toolsets: list[str] | None = None,
        run_context: Any = None,
    ) -> Envelope:
        """List available YAML-defined IBM i tools.

        ``tool_path`` and ``toolsets`` are mutually exclusive. ``tool_path``
        inspects one YAML file; ``toolsets`` enumerates named toolsets. When
        neither is given, the resolved scope decides (see :mod:`.discovery`).

        Args:
            tool_path: Path to a YAML tool file inside the workspace. Defaults
                to ``None``.
            toolsets: One or more toolset names to enumerate. Defaults to
                ``None`` (falls back to resolved scope).

        Returns:
            Envelope with ``data.source`` and ``data.tools`` on success or a
            canonical error on failure.
        """
        start = time.monotonic()
        scope = self._resolve_scope(run_context)
        return list_tools_envelope(tool_path, toolsets, scope, start=start)

    def list_toolsets(self, run_context: Any = None) -> Envelope:
        """List curated toolset names currently in scope, with metadata.

        Resolution mirrors :meth:`list_tools`: ``run_context.dependencies``
        overrides the constructor scope when present.

        Returns:
            Envelope with ``data`` = ``{source: "scope", toolsets: [{name,
            title, description, tool_count}, ...]}``.
        """
        start = time.monotonic()
        scope = self._resolve_scope(run_context)
        return list_toolsets_envelope(scope, start=start)
