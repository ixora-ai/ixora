"""IBMiToolkit — Agno toolkit that runs IBM i tools in-process over Mapepire.

A fixed, small surface of progressive-disclosure methods
(``list_tools`` → ``describe_tool`` → ``run_tool`` / ``run_write_tool``, plus
SQL and introspection helpers). Discovery reads the local ``toolsets.json``
(see :mod:`.discovery`); execution builds the SQL and runs it on a pooled
Mapepire job (:mod:`.backends.mapepire`) as the connection bound to the
calling agent's profile slot.

Every public method takes the framework-injected ``agent`` and ``team``
parameters: the calling agent (or, for a team leader's own tools, the team)
decides the connection a call runs on and — through its own stored
``dependencies``, never the run's — the tool scope and its YAML tools.

The class registers **only its own methods** as agent functions. Every method
returns an :class:`~.envelope.Envelope`. The heavy lifting lives in
collaborators:

- :mod:`.scope` — resolve the per-call tool scope.
- :mod:`.discovery` — answer list/describe from ``toolsets.json``.
- :mod:`.backends.mapepire` — call → SQL, execution, result → Envelope.
- :mod:`.preflight` / :mod:`.sql` — pure validators and SQL builders.

This module is left with the Agno wiring (registration, the describe→run gate),
the dispatch chokepoint, and thin per-tool methods.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from agno.exceptions import AgentRunException
from agno.tools.function import Function
from agno.tools.toolkit import Toolkit
from opentelemetry import trace

from agents.utils.tools import get_toolsets, list_toolsets
from config import settings
from vault import redact

from .backends import IBMiBackend, MapepireBackend
from .backends.mapepire import find_yaml_tool, is_write_tool
from .discovery import (
    describe_tool_schema,
    list_tools_envelope,
    list_toolsets_envelope,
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
    require_toolset_scope,
    split_object_name,
)
from .scope import Scope, resolve_scope
from .sql import qcmdexc_wrap, services_info_query

logger = logging.getLogger(__name__)

_CONFIRMATION_TOOLS = ("validate_and_run_sql", "run_cl", "run_write_tool")
# The YAML-tool runners: each must be preceded by describe_tool for the tool.
_YAML_TOOL_RUNNERS = ("run_tool", "run_write_tool")


def _caller(agent: Any, team: Any) -> Any:
    """The component a call belongs to: the agent, else a team leader's team."""
    return agent if agent is not None else team


def _has_control_char(text: str) -> bool:
    """True if ``text`` carries any control char — C0 (incl. tab/newline), DEL,
    or the C1 range. A CL command is a single line, so any of these can only
    smuggle a second command past the inquiry-verb gate."""
    return any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in text)


def _require_schema_disclosed(fc: Any, run_context: Any) -> None:
    """Pre-hook enforcing the list → describe → run workflow.

    Agno fires this before ``run_tool`` / ``run_write_tool`` executes. It
    inspects the pending call's arguments and the per-session described-tool
    set in ``run_context.session_state``. If the target tool has not been
    described this session, it raises :class:`AgentRunException` — Agno
    converts that to a recoverable tool failure so the model self-corrects by
    calling ``describe_tool`` first.
    """
    runner = getattr(getattr(fc, "function", None), "name", None) or "run_tool"
    arguments = getattr(fc, "arguments", None) or {}
    tool_name = arguments.get("tool_name")
    if not tool_name or not isinstance(tool_name, str):
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: {runner} requires a 'tool_name' "
            f"argument. Call describe_tool(tool_name) first to obtain the "
            f"parameter schema, then call {runner}(tool_name, parameters)."
        )

    if tool_name not in _disclosed_tools(run_context):
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: {runner}('{tool_name}', ...) was "
            f"called before describe_tool('{tool_name}'). Call "
            f"describe_tool('{tool_name}') first to see the parameter schema "
            f"(name, type, default, description), then call {runner} with "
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


def _register_sensitive(
    spec: dict[str, Any], params: dict[str, Any], run_context: Any
) -> None:
    """Mask the values of the tool's ``sensitive: true`` parameters in the logs,
    and in this run's stored rows and its trace's spans (:mod:`vault.redact`):
    the run is its user (:func:`db.redacted.run_user`) and ``run_id``. With no
    run or user, the logs only. A value counts against the person acting
    (:func:`runtime.resolve.acting_principal`: the request's, else who
    submitted the queued run; a service account's owner), else the run's
    user; a queued run whose submitter is no longer active counts against
    :data:`vault.redact.INACTIVE_OWNER`."""
    from db.redacted import run_user
    from runtime.resolve import SubmitterInactive, acting_principal

    values = [
        str(params[param["name"]])
        for param in spec.get("parameters") or []
        if param.get("sensitive") and params.get(param.get("name")) is not None
    ]
    if not values:
        return
    span = trace.get_current_span().get_span_context()
    user = run_user(getattr(run_context, "user_id", None))
    owner: str | None
    try:
        person = acting_principal()
    except SubmitterInactive:
        owner = redact.INACTIVE_OWNER
    else:
        owner = user if person is None else person.name
    for value in values:
        redact.register_sensitive(
            value,
            principal=user,
            run_id=getattr(run_context, "run_id", None),
            trace_id=format(span.trace_id, "032x") if span.is_valid else None,
            owner=owner,
        )


def _require_runner(label: str, tool_name: str, writes: bool) -> PreflightError | None:
    """``run_tool`` runs read-only tools; writes go through the confirmation-gated
    ``run_write_tool``, which in turn refuses read-only tools."""
    if label == "run_tool" and writes:
        return PreflightError(
            code=PREFLIGHT_READ_ONLY_VIOLATION,
            message=(
                f"Tool '{tool_name}' changes data (security.readOnly: false), so "
                f"run_tool refuses it. Call run_write_tool('{tool_name}', "
                f"parameters) instead: it asks the user to confirm the call."
            ),
            details={"tool": tool_name},
        )
    if label == "run_write_tool" and not writes:
        return PreflightError(
            code=PREFLIGHT_INVALID_INPUT,
            message=(
                f"Tool '{tool_name}' is read-only. Call run_tool('{tool_name}', "
                f"parameters) instead."
            ),
            details={"tool": tool_name},
        )
    return None


class IBMiToolkit(Toolkit):
    """IBM i toolkit — a fixed progressive-disclosure surface over Mapepire.

    Registers **only its own methods** as agent functions; execution runs
    in-process through :class:`~agents.tools.ibmi.backends.MapepireBackend`
    on the connection bound to the calling agent's profile slot. Every method
    returns an :class:`~.envelope.Envelope` whose ``__str__`` emits canonical
    JSON at the Agno wire boundary; Python callers access fields directly.
    There is no connection to open: pools are created lazily on the first
    call and owned by the process (see :mod:`mapepire`).
    """

    def __init__(
        self,
        *,
        tools_dir: str | None = None,
        toolsets: list[str] | None = None,
        enable_yaml_tools: bool = True,
        name: str = "ibmi",
        request_timeout: float | None = None,
        backend: IBMiBackend | None = None,
        cl_read_only: bool = True,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        # ``run_cl``'s inquiry-verb gate. Set when the agent is built, never by
        # the model: an argument it could pass would lift the gate on any call.
        self.cl_read_only = cl_read_only
        self._enable_yaml_tools = enable_yaml_tools
        # Construction-time scope is the static-agent path — an agent passes a
        # curated ``toolsets`` list and shares one instance. Per-call dynamic
        # scope (stored agents) comes from the calling agent's own
        # dependencies and overrides these defaults (see :func:`resolve_scope`).
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        self.allowed_tools: frozenset[str] = self._resolve_static_allowed()
        # Accepted for source compatibility with older call sites; the toolkit
        # owns its own method surface and HITL set, so these are inert.
        for inert in (
            "include_tools",
            "requires_confirmation_tools",
            "timeout_seconds",
        ):
            kwargs.pop(inert, None)
        # ``Toolkit.__init__`` freezes ``id`` from the name it is built with, so
        # every instance shares the ``ibmi`` identity agno binds stored tools
        # to (the registry's shared instance and the static agents' own).
        super().__init__(name=name, **kwargs)

        timeout = (
            float(request_timeout)
            if request_timeout is not None
            else float(settings.tools.ibmi_tool_timeout_seconds)
        )
        self._backend: IBMiBackend = backend or MapepireBackend(request_timeout=timeout)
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
    # Registration — only our own methods, never a server's tools
    # ------------------------------------------------------------------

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
            method_map["run_write_tool"] = self.run_write_tool
            method_map["list_tools"] = self.list_tools
            # Registered with or without construction-time toolsets: every
            # instance named ``ibmi`` then carries the same function set, so
            # agno's registry dedupes the declared toolkit against the code
            # agents' and Platform Builder resolves ``ibmi`` to one entry.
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

        # Hard gate: each YAML-tool runner must be preceded by describe_tool in
        # the same session. Raising AgentRunException from the pre_hook produces
        # a recoverable failure the LLM corrects by calling describe_tool first.
        for runner in _YAML_TOOL_RUNNERS:
            if runner in self.functions:
                self.functions[runner].pre_hook = _require_schema_disclosed

    # ------------------------------------------------------------------
    # Per-call scope
    # ------------------------------------------------------------------

    def _resolve_scope(self, caller: Any) -> Scope:
        """Resolve the per-call :class:`Scope` (the caller's own deps override
        the __init__ scope)."""
        return resolve_scope(caller, self.toolsets, self.allowed_tools)

    # ------------------------------------------------------------------
    # Backend dispatch
    # ------------------------------------------------------------------

    async def _dispatch(
        self,
        tool_name: str,
        params: dict[str, Any],
        *,
        caller: Any,
        run_context: Any = None,
        envelope_tool: str | None = None,
    ) -> Envelope:
        """Dispatch one tool call through the active backend and log the outcome.

        ``tool_name`` is the server tool to invoke (or the YAML tool name for
        the YAML-tool runners); ``caller`` is the calling agent or team, whose
        bound connection runs the call; ``envelope_tool`` is the toolkit method
        label recorded in ``ixora.tool`` (e.g. ``run_cl`` dispatches
        ``execute_sql``). The backend owns the transport and returns a
        fully-formed Envelope for both success and failure; this method only
        labels, logs, and returns it.
        """
        label = envelope_tool or tool_name
        envelope = await self._backend.dispatch(
            tool_name, params, label=label, run_context=run_context, agent=caller
        )
        if envelope.ok:
            level = "info"
        elif (envelope.error_code or "").startswith("RUNTIME_"):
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
                "ibmi_elapsed_ms": round(elapsed_ms, 2),
                "ibmi_error_code": error_code,
            },
        )

    # ------------------------------------------------------------------
    # SQL + CL methods
    # ------------------------------------------------------------------

    async def run_sql(
        self,
        statement: str,
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
        """Execute a SQL statement against the IBM i system (read-only).

        NOT registered with the toolkit — see ``_register_own_methods``. The
        LLM-facing SQL entry is :meth:`validate_and_run_sql`. Kept for internal
        callers and tests that need direct dispatch.

        Args:
            statement: The SQL statement to execute.

        Returns:
            Envelope with rows on success or a canonical error on failure.
        """
        err = require_nonempty(statement, "statement")
        if err is not None:
            return err.to_envelope("run_sql")
        return await self._dispatch(
            "execute_sql",
            {"sql": statement},
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="run_sql",
        )

    async def validate_and_run_sql(
        self,
        statement: str,
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
        """Execute a read-only SQL statement (requires user confirmation).

        The name is historical: there is no separate parse round trip any
        more. The read-only floor is the connection's JDBC ``access`` plus a
        lexical gate, so a data change is refused either here or by the
        driver; a syntax error surfaces from execution exactly as the parser
        would have reported it. Call :meth:`validate_sql` explicitly when the
        referenced-object list is wanted.

        Args:
            statement: The SQL statement to execute.

        Returns:
            Envelope with rows on success or a canonical error on failure.
        """
        return await self.run_sql(
            statement, agent=agent, team=team, run_context=run_context
        )

    async def validate_sql(
        self,
        statement: str,
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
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
            "validate_query",
            {"sql_statement": statement},
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="validate_sql",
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

    async def run_cl(
        self,
        command: str,
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
        """Execute an IBM i CL command via ``QSYS2.QCMDEXC``.

        Unless this agent is built to change the system, only inquiry verbs
        (DSP/RTV/PRT/CHK) run; any other command is refused. Requires user
        confirmation. QCMDEXC returns ``1`` on success; raw CL output goes to
        the joblog.

        Args:
            command: CL command text (e.g. ``"DSPSYSVAL SYSVAL(QMODEL)"``).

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
        if self.cl_read_only:
            verb_err = require_inquiry_verb(command)
            if verb_err is not None:
                return verb_err.to_envelope("run_cl")

        env = await self._dispatch(
            "execute_sql",
            {"sql": qcmdexc_wrap(command)},
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="run_cl",
        )
        if env.ok and _qcmdexc_failed(env.data):
            failed = _error_envelope(
                "run_cl",
                RUNTIME_CL_COMMAND_FAILED,
                "CL command failed (QCMDEXC returned -1). Check the joblog for "
                "the CPF message.",
                source=Source.RUNTIME,
                elapsed_ms=env.elapsed_ms,
            )
            failed["meta"] = env["meta"]
            return failed
        return env

    async def discover_services(
        self,
        service_name_filter: str = "",
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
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
            "execute_sql",
            {"sql": query},
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="discover_services",
        )

    # ------------------------------------------------------------------
    # Schema introspection methods
    # ------------------------------------------------------------------

    async def list_schemas(
        self,
        filter_pattern: str = "",
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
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
        return await self._dispatch(
            "list_schemas", params, caller=_caller(agent, team), run_context=run_context
        )

    async def list_tables(
        self, schema: str, agent: Any = None, team: Any = None, run_context: Any = None
    ) -> Envelope:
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
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="list_tables",
        )

    async def list_columns(
        self,
        schema: str,
        table: str,
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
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
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="list_columns",
        )

    async def list_related(
        self,
        schema: str,
        table: str,
        object_type: str = "",
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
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
            "get_related_objects",
            params,
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="list_related",
        )

    async def describe(
        self,
        object_name: str,
        object_type: str = "TABLE",
        agent: Any = None,
        team: Any = None,
        run_context: Any = None,
    ) -> Envelope:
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
            "describe_sql_object",
            params,
            caller=_caller(agent, team),
            run_context=run_context,
            envelope_tool="describe",
        )

    # ------------------------------------------------------------------
    # YAML tool discovery + execution
    # ------------------------------------------------------------------

    async def run_tool(
        self,
        tool_name: str,
        parameters: dict[str, Any] | str | None = None,
        run_context: Any = None,
        agent: Any = None,
        team: Any = None,
    ) -> Envelope:
        """Execute a named read-only YAML-defined tool in-process over Mapepire.

        **You MUST call describe_tool(tool_name) first in the same session.**
        The workflow is: list_tools → describe_tool(name) → run_tool(name, params).
        A tool that changes data runs through run_write_tool instead.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: Key-value pairs for the tool's parameters. Accepts a
                native dict (preferred) or a JSON string (legacy). Defaults to
                ``None`` / no params.

        Returns:
            Envelope with the tool result on success or a canonical error.
        """
        return await self._run_yaml_tool(
            "run_tool", tool_name, parameters, run_context, _caller(agent, team)
        )

    async def run_write_tool(
        self,
        tool_name: str,
        parameters: dict[str, Any] | str | None = None,
        run_context: Any = None,
        agent: Any = None,
        team: Any = None,
    ) -> Envelope:
        """Execute a named YAML-defined tool that changes data (requires user confirmation).

        **You MUST call describe_tool(tool_name) first in the same session.**
        Only for tools declared as writes (run_tool refuses them and names this
        method); the user approves each call before it runs.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: Key-value pairs for the tool's parameters. Accepts a
                native dict (preferred) or a JSON string (legacy). Defaults to
                ``None`` / no params.

        Returns:
            Envelope with the tool result on success or a canonical error.
        """
        return await self._run_yaml_tool(
            "run_write_tool", tool_name, parameters, run_context, _caller(agent, team)
        )

    async def _run_yaml_tool(
        self,
        label: str,
        tool_name: str,
        parameters: dict[str, Any] | str | None,
        run_context: Any,
        caller: Any,
    ) -> Envelope:
        """Shared prologue of the two runners: scope, read/write routing, params."""
        name_err = require_nonempty(tool_name, "tool_name")
        if name_err is not None:
            return name_err.to_envelope(label)

        scope = self._resolve_scope(caller)
        scope_err = require_toolset_scope(
            tool_name, scope.toolsets, scope.allowed, scope.scoped
        )
        if scope_err is not None:
            return scope_err.to_envelope(label)

        # A tool the backend cannot find surfaces there as RUNTIME_TOOL_NOT_FOUND.
        spec = find_yaml_tool(tool_name, caller)
        if spec is not None:
            route_err = _require_runner(label, tool_name, is_write_tool(spec))
            if route_err is not None:
                return route_err.to_envelope(label)

        params, param_err = coerce_tool_parameters(parameters)
        if param_err is not None:
            return param_err.to_envelope(label)
        if spec is not None and params:
            _register_sensitive(spec, params, run_context)

        return await self._dispatch(
            tool_name,
            params or {},
            caller=caller,
            run_context=run_context,
            envelope_tool=label,
        )

    def describe_tool(
        self,
        tool_name: str,
        run_context: Any = None,
        agent: Any = None,
        team: Any = None,
    ) -> Envelope:
        """Return the parameter schema for a YAML-defined IBM i tool.

        **You MUST call this before calling run_tool or run_write_tool for the
        same tool name.** The workflow is: list_tools → describe_tool(name) →
        run_tool(name, params). Reads the schema locally from ``toolsets.json``
        (and the agent's own ``ibmi_extra_inventory``) — discovery never touches
        the IBM i. The returned ``data`` is ``{name, description, parameters,
        toolsets, read_only?}``.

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

        scope = self._resolve_scope(_caller(agent, team))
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

        # Side effect: record disclosure so the runners' pre_hook can verify the
        # schema was seen this session.
        _record_disclosure(run_context, tool_name)
        return _python_success_envelope(
            "describe_tool", data=schema, rows=1, elapsed_ms=elapsed_ms_since(start)
        )

    def list_tools(
        self,
        tool_path: str | None = None,
        toolsets: list[str] | None = None,
        agent: Any = None,
        team: Any = None,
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
        scope = self._resolve_scope(_caller(agent, team))
        return list_tools_envelope(tool_path, toolsets, scope, start=start)

    def list_toolsets(self, agent: Any = None, team: Any = None) -> Envelope:
        """List curated toolset names currently in scope, with metadata.

        Resolution mirrors :meth:`list_tools`: the calling agent's own
        dependencies override the constructor scope when present.

        Returns:
            Envelope with ``data`` = ``{source: "scope", toolsets: [{name,
            title, description, tool_count}, ...]}``.
        """
        start = time.monotonic()
        scope = self._resolve_scope(_caller(agent, team))
        return list_toolsets_envelope(scope, start=start)
