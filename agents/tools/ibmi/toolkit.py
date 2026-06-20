"""IBMiToolkit — Agno toolkit that runs IBM i tools through the MCP server.

A fixed, small surface of progressive-disclosure methods
(``list_tools`` → ``describe_tool`` → ``run_tool``, plus SQL and
introspection helpers). Discovery (``list_tools``/``describe_tool``/
``list_toolsets``) reads the local ``toolsets.json`` + user YAML;
execution dispatches to ``ibmi-mcp-server`` via ``tools/call``.

The class subclasses :class:`~agno.tools.mcp.MCPTools` so Agno drives
its connection lifecycle, but it registers **only its own methods** as
agent functions — never the server's tools. All methods return an
:class:`Envelope` — a ``dict[str, Any]`` subclass whose ``__str__``
emits canonical JSON at the Agno wire boundary.

SECURITY: SQL literals are escaped in :mod:`.sql`; ``list_tools``
refuses paths outside the workspace.
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, cast

import yaml
from agno.exceptions import AgentRunException
from agno.tools.function import Function
from agno.tools.mcp import MCPTools

from agents.utils.tools import (
    ToolInventoryEntry,
    get_toolset_raw,
    get_toolsets,
    get_toolsets_inventory,
    get_toolsets_metadata,
    list_toolsets,
)
from auth.context import MCP_AUTH_MODE
from config import settings

from .dispatch import _TOOL_NOT_FOUND_HINTS, _parse_mcp_result
from .envelope import (
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_SCHEMA_NOT_DISCLOSED,
    PREFLIGHT_UNKNOWN_TOOLSET,
    RUNTIME_CL_COMMAND_FAILED,
    RUNTIME_MCP_INVALID_PARAMS,
    RUNTIME_MCP_TIMEOUT,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    RUNTIME_MCP_UNREACHABLE,
    Envelope,
    PreflightError,
    _error_envelope,
    _python_success_envelope,
)
from .preflight import (
    parse_tool_parameters,
    require_identifier,
    require_inquiry_verb,
    require_nonempty,
    require_toolset_scope,
    require_workspace_path,
)
from .sql import (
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

    # ``ibmi_described`` is persisted to the DB via JSON, so it must
    # be a list — sets are not JSON-serializable. Accept set/frozenset
    # too for the direct-Python test path where nothing round-trips.
    if not isinstance(described, (list, set, frozenset)) or tool_name not in described:
        raise AgentRunException(
            f"{PREFLIGHT_SCHEMA_NOT_DISCLOSED}: run_tool('{tool_name}', ...) "
            f"was called before describe_tool('{tool_name}'). "
            f"Call describe_tool('{tool_name}') first to see the "
            f"parameter schema (name, type, default, description), "
            f"then call run_tool with informed arguments."
        )


class IBMiToolkit(MCPTools):
    """IBM i toolkit — a fixed progressive-disclosure surface over MCP.

    Subclasses :class:`~agno.tools.mcp.MCPTools` so Agno drives the
    connection lifecycle, but registers **only its own methods** as
    agent functions (never the server's tools). All methods return an
    :class:`Envelope` — a ``dict[str, Any]`` subclass whose ``__str__``
    emits canonical JSON at the Agno wire boundary. Python callers
    access fields directly.
    """

    def __init__(
        self,
        *,
        tools_dir: str | None = None,
        system: str | None = None,
        toolsets: list[str] | None = None,
        enable_yaml_tools: bool = True,
        url: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.tools_dir = tools_dir
        self._enable_yaml_tools = enable_yaml_tools
        # ``system`` is retained for logging/identity only. The MCP server
        # binds its IBM i pool at the connection level (one pool per
        # deployment), so per-call ``--system`` selection — which the
        # ``ibmi`` binary supported — has no MCP equivalent (documented
        # v1 regression). Static mode targets the single configured pool;
        # ibmi mode targets the request's selected connection.
        self.system = system or settings.system.ibmi_system or None
        # Construction-time scope is the **static-agent** path —
        # an agent passes a curated ``toolsets`` list at __init__ and
        # shares a single instance. Per-call dynamic scope
        # (builder-registered agents) comes from
        # ``run_context.dependencies`` via :meth:`_resolve_scope` and
        # overrides these instance defaults when present.
        self.toolsets: tuple[str, ...] = tuple(toolsets) if toolsets else ()
        allowed: set[str] = set()
        if self.toolsets:
            try:
                allowed.update(get_toolsets(*self.toolsets))
            except KeyError as exc:
                bad = exc.args[0] if exc.args else "?"
                raise ValueError(
                    f"Unknown toolset: {bad!r}. Available: {sorted(list_toolsets())}"
                ) from exc
        self.allowed_tools: frozenset[str] = frozenset(allowed)
        # The confirmation set lives on the toolkit's own methods. Raw
        # mutating server tools (e.g. ``execute_sql``) are never agent-
        # visible — the model only ever calls these methods — so HITL is
        # enforced at exactly the entrypoint it invokes.
        self._confirmation_tools = ("validate_and_run_sql", "run_cl")

        # Per-request IBM i auth (ibmi mode) rides on a header_provider
        # that reads the request's bearer token from a contextvar; static
        # mode uses one shared anonymous session. Either way the methods
        # call ``get_session_for_run`` so the correct session is used.
        mcp_kwargs: dict[str, Any] = dict(kwargs)
        if MCP_AUTH_MODE == "ibmi" and "header_provider" not in mcp_kwargs:
            from auth.mcp_tokens import mcp_header_provider

            mcp_kwargs["header_provider"] = mcp_header_provider
            mcp_kwargs.setdefault("refresh_connection", True)

        super().__init__(
            url=url or settings.mcp.url,
            transport="streamable-http",
            include_tools=None,  # never auto-register the server's tools
            **mcp_kwargs,
        )
        # MCPTools forces name="MCPTools"; the registered toolkit name must
        # stay "ibmi" (asserted across the suite, used in log lines).
        self.name = "ibmi"

        # Register our own methods immediately so the surface is available
        # for introspection without a live connection. ``build_tools``
        # re-runs this when Agno connects — but never lists server tools.
        self._register_own_methods()

    # ------------------------------------------------------------------
    # Registration — only our own methods, never the server's tools
    # ------------------------------------------------------------------

    async def build_tools(self) -> None:  # type: ignore[override]
        """Agno calls this on connect — register OUR methods, not the server's."""
        self._register_own_methods()

    def _register_own_methods(self) -> None:
        """Populate ``self.functions`` with the fixed toolkit surface.

        ``run_sql`` is intentionally omitted — the LLM-facing SQL entry is
        ``validate_and_run_sql`` (validates first, confirmation-gated).
        Exposing both would let the model bypass validation + confirmation
        by picking the simpler entrypoint. Schemas are derived from each
        method's signature/docstring via ``Function.process_entrypoint``
        exactly as a plain Toolkit would, so the agent-visible surface is
        identical regardless of backend (sync vs async makes no difference
        to the advertised schema).
        """
        method_map: dict[str, Any] = {
            "run_cl": self.run_cl,
            "list_schemas": self.list_schemas,
            "list_tables": self.list_tables,
            "list_columns": self.list_columns,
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
        for name, fn in method_map.items():
            f = Function(
                name=name,
                entrypoint=fn,
                requires_confirmation=name in self._confirmation_tools,
            )
            # process_entrypoint derives the JSON schema from the signature
            # but unbinds the method; re-attach the bound method so
            # ``entrypoint.__self__`` is this toolkit (the registry's
            # rehydrate path binds DB agents to the shared instance this way).
            f.process_entrypoint()
            f.entrypoint = fn
            self.functions[name] = f

        # Hard gate: run_tool must be preceded by describe_tool in the same
        # session. Agno fires pre_hook before the entrypoint; raising
        # AgentRunException from the hook produces a recoverable failure the
        # LLM can correct by calling describe_tool first.
        run_tool_fn = self.functions.get("run_tool")
        if run_tool_fn is not None:
            run_tool_fn.pre_hook = _require_schema_disclosed

    # ------------------------------------------------------------------
    # Internal: per-call scope resolution
    # ------------------------------------------------------------------

    def _resolve_scope(
        self,
        run_context: Any,
    ) -> tuple[tuple[str, ...], frozenset[str], tuple[dict[str, Any], ...], bool]:
        """Resolve per-call (toolsets, allowed_tools, extra_inventory, scoped).

        Precedence:

        1. **Builder-registered agents**: ``run_context.dependencies``
           carries ``ibmi_toolsets`` / ``ibmi_extra_tools`` /
           ``ibmi_extra_inventory`` keys — Agno copies these fresh
           from the agent's stored ``dependencies`` dict on every
           run, so LLM mutations can't leak across runs.
        2. **Static agents** (no ``run_context`` or no ibmi deps):
           fall back to ``self.toolsets`` / ``self.allowed_tools``
           from __init__.

        Returns a 3-tuple:

        - ``toolsets``: the tuple of curated toolset names in scope
        - ``allowed_tools``: the flat set of tool names the scope
          gate accepts (curated toolset contents + flat extras)
        - ``extra_inventory``: full per-tool metadata for extras
          (name, description, parameters) — used by ``list_tools``
          for the extras fallback
        - ``scoped``: True when the agent declared an explicit scope
          (curated static toolsets, or builder dependencies present).
          When True an empty ``allowed`` means deny-all (fail closed);
          when False the agent is unrestricted (search/allow every tool).
        """
        deps: dict[str, Any] = {}
        if run_context is not None:
            candidate = getattr(run_context, "dependencies", None)
            if isinstance(candidate, dict):
                deps = candidate

        has_ibmi_dep = any(
            key in deps
            for key in ("ibmi_toolsets", "ibmi_extra_tools", "ibmi_extra_inventory")
        )
        if not has_ibmi_dep:
            # Static agent: scoped iff it declared curated toolsets at
            # __init__. ``ixora_tools()`` (no toolsets) is unrestricted.
            return self.toolsets, self.allowed_tools, (), bool(self.toolsets)

        raw_toolsets = deps.get("ibmi_toolsets") or []
        raw_extras = deps.get("ibmi_extra_tools") or []
        raw_inventory = deps.get("ibmi_extra_inventory") or []

        toolsets: tuple[str, ...] = tuple(
            str(t) for t in raw_toolsets if isinstance(t, str)
        )
        inventory_entries: list[dict[str, Any]] = [
            dict(e) for e in raw_inventory if isinstance(e, dict)
        ]
        extras: list[str] = [str(n) for n in raw_extras if isinstance(n, str)]
        # Inventory entries implicitly extend the flat extras list so
        # the scope gate and the inventory stay in sync.
        for entry in inventory_entries:
            name = entry.get("name")
            if isinstance(name, str) and name not in extras:
                extras.append(name)

        allowed: set[str] = set(extras)
        if toolsets:
            try:
                allowed.update(get_toolsets(*toolsets))
            except KeyError:
                # Malformed scope — let require_toolset_scope surface
                # it as PREFLIGHT_TOOL_NOT_IN_SCOPE at gate time.
                pass
        # Builder dependencies are present: the agent IS scoped. An empty
        # resolved scope therefore denies all (deny-all), never falls open.
        return toolsets, frozenset(allowed), tuple(inventory_entries), True

    def _tool_read_only_hint(
        self, tool_name: str, toolsets: tuple[str, ...], scoped: bool
    ) -> bool | None:
        """Return the target tool's ``readOnlyHint`` from ``toolsets.json``.

        ``None`` when the tool is unknown or carries no hint. Used by
        :meth:`run_tool` to refuse write-capable tools (which have no
        confirmation gate on the generic run_tool path).
        """
        search = toolsets if (toolsets or scoped) else tuple(list_toolsets())
        for ts in search:
            try:
                raw = get_toolset_raw(ts)
            except KeyError:
                continue
            tool_meta = raw.get("tool_metadata", {})
            if isinstance(tool_meta, dict) and tool_name in tool_meta:
                meta = tool_meta[tool_name]
                if isinstance(meta, dict):
                    return meta.get("readOnlyHint")
        return None

    # ------------------------------------------------------------------
    # Internal: MCP dispatch
    # ------------------------------------------------------------------

    async def _invoke(
        self, tool_name: str, params: dict[str, Any], run_context: Any
    ) -> Any:
        """Call one server tool, (re)connecting in this task if needed.

        A single shared instance backs every DB-rehydrated agent (see
        ``registry.create_registry``); because that instance is not in the
        agent's ``tools`` list, Agno never ``connect()``s it, and a session
        opened in one request's task is invalid in the next. So if the call
        fails because the session is missing or stale, re-establish it in
        **this** task (the correct anyio scope) and retry once.
        """
        timeout = getattr(self, "timeout_seconds", None) or 30
        try:
            session = await self.get_session_for_run(run_context=run_context)
            return await asyncio.wait_for(session.call_tool(tool_name, params), timeout)
        except TimeoutError:
            # ``asyncio.wait_for`` (asyncio.TimeoutError is TimeoutError in
            # 3.11+) cancels only the call_tool future, leaving the session's
            # stream intact, and gives _dispatch a clean RUNTIME_MCP_TIMEOUT —
            # instead of the transport's read-timeout escaping as a raw
            # asyncio.CancelledError that bypasses both except clauses.
            raise
        except Exception:
            await self.connect(force=True)
            session = await self.get_session_for_run(run_context=run_context)
            return await asyncio.wait_for(session.call_tool(tool_name, params), timeout)

    async def _dispatch(
        self,
        tool_name: str,
        params: dict[str, Any],
        *,
        run_context: Any = None,
        envelope_tool: str | None = None,
    ) -> Envelope:
        """Call one MCP tool and normalize the response into an Envelope.

        ``tool_name`` is the server tool to invoke; ``envelope_tool`` is
        the toolkit method label recorded in ``ixora.tool`` (e.g. the
        ``run_cl`` method dispatches the ``execute_sql`` server tool).
        ``get_session_for_run`` returns the shared session in static mode
        or the request's per-run session in ibmi mode.
        """
        label = envelope_tool or tool_name
        start = time.monotonic()
        try:
            result = await self._invoke(tool_name, params, run_context)
        except TimeoutError:
            elapsed_ms = (time.monotonic() - start) * 1000
            self._log(
                label, tool_name, len(params), elapsed_ms, RUNTIME_MCP_TIMEOUT, "error"
            )
            return _error_envelope(
                label,
                RUNTIME_MCP_TIMEOUT,
                f"MCP call to '{tool_name}' timed out",
                source="runtime",
                elapsed_ms=elapsed_ms,
            )
        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000
            # -32602 ("invalid params") is overloaded: tool-not-registered OR a
            # bad argument to a registered tool. Disambiguate by the message so
            # the LLM isn't told to check registration when the arg was wrong.
            err_code = getattr(getattr(exc, "error", None), "code", None)
            text = str(exc)
            lower = text.lower()
            if err_code == -32602 or "-32602" in text:
                if any(hint in lower for hint in _TOOL_NOT_FOUND_HINTS):
                    code, msg = (
                        RUNTIME_MCP_TOOL_NOT_FOUND,
                        f"Tool '{tool_name}' is not registered on this MCP server",
                    )
                else:
                    code, msg = (
                        RUNTIME_MCP_INVALID_PARAMS,
                        f"Invalid arguments for tool '{tool_name}': {exc}",
                    )
            else:
                code, msg = (
                    RUNTIME_MCP_UNREACHABLE,
                    f"MCP call to '{tool_name}' failed: {exc}",
                )
            self._log(label, tool_name, len(params), elapsed_ms, code, "error")
            return _error_envelope(
                label, code, msg, source="runtime", elapsed_ms=elapsed_ms
            )

        elapsed_ms = (time.monotonic() - start) * 1000
        envelope, parse_err = _parse_mcp_result(result, label, elapsed_ms)
        ok = bool(envelope.get("ok", False))
        err_obj = envelope.get("error")
        error_code: str | None = parse_err
        if error_code is None and isinstance(err_obj, dict):
            code_val = err_obj.get("code")
            error_code = str(code_val) if code_val is not None else None
        self._log(
            label,
            tool_name,
            len(params),
            elapsed_ms,
            error_code,
            "info" if ok else "warning",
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
        extra = {
            "ibmi_tool": tool_label,
            "ibmi_mcp_tool": mcp_tool,
            "ibmi_param_count": param_count,
            "ibmi_system": self.system,
            "ibmi_elapsed_ms": round(elapsed_ms, 2),
            "ibmi_error_code": error_code,
        }
        getattr(logger, level)("ibmi.invoke", extra=extra)

    # ------------------------------------------------------------------
    # §G  Tool wrappers
    # ------------------------------------------------------------------

    async def run_sql(self, statement: str) -> Envelope:
        """Execute a SQL statement against the IBM i system (read-only).

        NOT registered with the toolkit — see ``_register_own_methods``.
        The LLM-facing surface is :meth:`validate_and_run_sql`, which
        runs ``validate_sql`` first and is gated by confirmation.
        Kept for internal callers and tests that need direct dispatch.

        Args:
            statement: The SQL statement to execute.

        Returns:
            Envelope with rows on success or a canonical error on
            failure.
        """
        err = require_nonempty(statement, "statement")
        if err is not None:
            return err.to_envelope("run_sql")
        return await self._dispatch(
            "execute_sql", {"sql": statement}, envelope_tool="run_sql"
        )

    async def validate_and_run_sql(self, statement: str) -> Envelope:
        """Validate a SQL statement and execute it if valid (read-only).

        Runs :meth:`validate_sql` first. If validation fails, returns
        the validation envelope unchanged and skips execution. If it
        succeeds, dispatches the statement via ``execute_sql``. Requires
        user confirmation. Two MCP calls on the happy path; one on the
        failure path.

        Args:
            statement: The SQL statement to validate and execute.

        Returns:
            Envelope with rows on success, the validation error envelope
            if validation fails, or a canonical error on dispatch failure.
        """
        validation_env = await self.validate_sql(statement)
        if not validation_env.get("ok", False):
            return validation_env

        return await self._dispatch(
            "execute_sql", {"sql": statement}, envelope_tool="run_sql"
        )

    async def run_tool(
        self,
        tool_name: str,
        parameters: dict[str, Any] | str | None = None,
        run_context: Any = None,
    ) -> Envelope:
        """Execute a named YAML-defined tool via the MCP server.

        **You MUST call describe_tool(tool_name) first in the same session.**
        Calling run_tool before describe_tool for a given tool_name raises
        PREFLIGHT_SCHEMA_NOT_DISCLOSED. The workflow is:
        list_tools → describe_tool(name) → run_tool(name, parameters).

        Per-call scope is resolved from ``run_context.dependencies``
        (for builder-registered agents) with fallback to the
        construction-time ``toolsets`` scope (for static agents). A tool
        that is in scope per ``toolsets.json`` but not registered on this
        MCP server fails with ``RUNTIME_MCP_TOOL_NOT_FOUND``.

        Args:
            tool_name: Name of the YAML tool to run.
            parameters: Key-value pairs for the tool's parameters.
                Accepts either a native dict (preferred — e.g.
                ``{"limit": 10, "schema": "QSYS2"}``) or a JSON
                string (legacy). Defaults to ``None`` / no params.

        Returns:
            Envelope with the tool execution result on success or a
            canonical error on failure.
        """
        name_err = require_nonempty(tool_name, "tool_name")
        if name_err is not None:
            return name_err.to_envelope("run_tool")
        toolsets, allowed, _inv, scoped = self._resolve_scope(run_context)
        scope_err = require_toolset_scope(tool_name, toolsets, allowed, scoped)
        if scope_err is not None:
            return scope_err.to_envelope("run_tool")

        # run_tool is a read-only path: it has no confirmation gate, so a
        # write-capable tool (readOnlyHint=false, e.g. execute_cl_command) must
        # NOT be dispatchable here — that would bypass the HITL gate that run_cl
        # and validate_and_run_sql enforce. Route writes through those instead.
        if self._tool_read_only_hint(tool_name, toolsets, scoped) is False:
            return PreflightError(
                code=PREFLIGHT_READ_ONLY_VIOLATION,
                message=(
                    f"Tool '{tool_name}' is a write operation (readOnlyHint=false) "
                    f"and cannot be run via run_tool, which has no confirmation gate. "
                    f"Use run_cl for CL commands or validate_and_run_sql for SQL so "
                    f"the runtime can require confirmation."
                ),
                details={"tool": tool_name},
            ).to_envelope("run_tool")

        if parameters is None or parameters == "":
            params: dict[str, Any] = {}
        elif isinstance(parameters, dict):
            params = parameters
        elif not isinstance(parameters, str):
            # Reject any other type uniformly (a JSON number/array/bool would
            # otherwise crash json.loads with a TypeError, and falsy values
            # like 0/[]/False would be silently coerced to {}).
            return PreflightError(
                code=PREFLIGHT_INVALID_INPUT,
                message=(
                    "parameters must be a JSON object (dict) or a JSON-object "
                    f"string; got {type(parameters).__name__}."
                ),
            ).to_envelope("run_tool")
        else:
            # Legacy JSON-string input: delegate to the existing parser.
            parsed, parse_err = parse_tool_parameters(parameters)
            if parse_err is not None:
                return parse_err.to_envelope("run_tool")
            params = parsed or {}

        return await self._dispatch(
            tool_name, params, run_context=run_context, envelope_tool="run_tool"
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

        Reads the tool's schema locally from ``toolsets.json`` (and the
        agent's own ``ibmi_extra_inventory``) — discovery never needs the
        MCP server. The returned ``data`` is
        ``{name, description, parameters, toolsets, read_only}`` where
        ``parameters`` is a list of ``{name, type, default, description}``
        objects describing each argument run_tool expects. (The raw SQL
        ``statement`` of a tool is no longer surfaced — the describe→run
        gate keys off the tool name, not its SQL.)

        Args:
            tool_name: Name of the YAML tool to describe.

        Returns:
            Envelope with the tool's schema on success or a canonical
            error on failure.
        """
        start = time.monotonic()
        name_err = require_nonempty(tool_name, "tool_name")
        if name_err is not None:
            return name_err.to_envelope(
                "describe_tool", elapsed_ms=(time.monotonic() - start) * 1000
            )
        toolsets, allowed, extra_inventory, scoped = self._resolve_scope(run_context)
        scope_err = require_toolset_scope(tool_name, toolsets, allowed, scoped)
        if scope_err is not None:
            return scope_err.to_envelope(
                "describe_tool", elapsed_ms=(time.monotonic() - start) * 1000
            )

        meta: dict[str, Any] | None = None
        found_in: list[str] = []
        # An unrestricted agent (no declared scope) can run any tool, so it
        # must be able to describe any tool too: search every toolset rather
        # than the empty scope tuple. A scoped agent searches only its own.
        search_toolsets = toolsets if (toolsets or scoped) else tuple(list_toolsets())
        for ts in search_toolsets:
            try:
                raw = get_toolset_raw(ts)
            except KeyError:
                continue
            tool_meta = raw.get("tool_metadata", {})
            if isinstance(tool_meta, dict) and tool_name in tool_meta:
                meta = tool_meta[tool_name]
                found_in.append(ts)
        if meta is None:
            for entry in extra_inventory:
                if entry.get("name") == tool_name:
                    meta = {
                        "description": entry.get("description", ""),
                        "parameters": entry.get("parameters", []),
                    }
                    break
        if meta is None:
            return PreflightError(
                code=PREFLIGHT_FILE_NOT_FOUND,
                message=(
                    f"No schema found for tool {tool_name!r} in scope. "
                    f"Call list_tools() to see available tools."
                ),
            ).to_envelope("describe_tool", elapsed_ms=(time.monotonic() - start) * 1000)

        data: dict[str, Any] = {
            "name": tool_name,
            "description": meta.get("description", ""),
            "parameters": meta.get("parameters", []),
            "toolsets": found_in,
        }
        if "readOnlyHint" in meta:
            data["read_only"] = meta["readOnlyHint"]

        # Side effect: record successful disclosure so the run_tool
        # pre_hook gate can verify the schema was seen this session.
        # ``ibmi_described`` is a list (not a set) because session_state
        # is JSON-serialized to the DB on pause/resume, and sets aren't
        # JSON. Guarded so a missing/None run_context or session_state
        # is a safe no-op (direct Python tests construct without one).
        if run_context is not None:
            session_state = getattr(run_context, "session_state", None)
            if isinstance(session_state, dict):
                described = session_state.get("ibmi_described")
                if not isinstance(described, list):
                    described = []
                if tool_name not in described:
                    described.append(tool_name)
                session_state["ibmi_described"] = described

        return _python_success_envelope(
            "describe_tool",
            data=data,
            rows=1,
            elapsed_ms=(time.monotonic() - start) * 1000,
        )

    async def list_schemas(self, filter_pattern: str = "") -> Envelope:
        """List database schemas (optional SQL LIKE pattern).

        Args:
            filter_pattern: SQL LIKE pattern (OBJECT%) to filter schema names.
                Defaults to ``""`` (no filter).

        Returns:
            Envelope with the list of schemas on success or a canonical
            error on failure.
        """
        # include_system=True keeps Q*/SYS* schemas visible (the server
        # default hides them; the prior `ibmi schemas` surface showed them).
        params: dict[str, Any] = {"include_system": True}
        if filter_pattern:
            params["filter"] = filter_pattern
        return await self._dispatch("list_schemas", params)

    async def list_tables(self, schema: str) -> Envelope:
        """List tables in a database schema.

        Args:
            schema: The schema name to list tables for.

        Returns:
            Envelope with the list of tables on success or a canonical
            error on failure.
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
            Envelope with the list of columns on success or a canonical
            error on failure.
        """
        err = require_identifier(schema, "schema") or require_identifier(table, "table")
        if err is not None:
            return err.to_envelope("list_columns")
        return await self._dispatch(
            "get_table_columns",
            {"schema_name": schema, "table_name": table},
            envelope_tool="list_columns",
        )

    async def describe(
        self,
        object_name: str,
        object_type: str = "TABLE",
    ) -> Envelope:
        """Generate DDL for a database object.

        Args:
            object_name: Object name, optionally schema-qualified
                (``SCHEMA.OBJECT``). Unqualified names default to the
                ``QSYS2`` library on the server.
            object_type: TABLE, VIEW, INDEX, PROCEDURE, ...
                Defaults to ``"TABLE"``.

        Returns:
            Envelope with the object's DDL on success or a canonical
            error on failure.
        """
        err = require_identifier(object_name, "object_name")
        if err is not None:
            return err.to_envelope("describe")
        params: dict[str, Any] = {
            "object_name": object_name,
            "object_type": object_type,
        }
        if "." in object_name:
            if object_name.count(".") > 1:
                return PreflightError(
                    code=PREFLIGHT_INVALID_INPUT,
                    message="object_name must be SCHEMA.OBJECT (at most one '.').",
                ).to_envelope("describe")
            library, _, name = object_name.partition(".")
            if not library.strip() or not name.strip():
                return PreflightError(
                    code=PREFLIGHT_INVALID_INPUT,
                    message="object_name halves (SCHEMA.OBJECT) must be non-empty.",
                ).to_envelope("describe")
            params["object_name"] = name
            params["object_library"] = library
        return await self._dispatch(
            "describe_sql_object", params, envelope_tool="describe"
        )

    async def validate_sql(self, statement: str) -> Envelope:
        """Surface the objects a SQL statement references (syntactic parse).

        Backed by the server's ``validate_query``, which parses the statement
        and returns the tables/columns it references. Two limits the caller
        must know (both server-side, not closable here):

        - It is NOT a full validity check: a syntactically-invalid statement
          and a valid statement that references no objects (e.g. ``VALUES 1``)
          BOTH return an empty object list with ``ok:true`` — indistinguishable,
          so an empty result does not imply "invalid".
        - It does NOT verify that referenced columns/tables exist.

        Real syntax/existence errors are caught at execution time by
        :meth:`run_sql` / :meth:`validate_and_run_sql` (the server's SQL engine
        and write-detection), which is the authoritative gate.

        Args:
            statement: The SQL statement to inspect.

        Returns:
            Envelope with the referenced-object list on success or a
            canonical error on failure.
        """
        err = require_nonempty(statement, "statement")
        if err is not None:
            return err.to_envelope("validate_sql")
        env = await self._dispatch(
            "validate_query",
            {"sql_statement": statement},
            envelope_tool="validate_sql",
        )
        # Reframe the success payload so ok:true is unambiguous — it means
        # "parsed and inspected", NOT "valid". validate_query cannot tell an
        # invalid statement from a valid object-less one (both return []).
        if env.get("ok"):
            env["data"] = {
                "referenced_objects": env.get("data"),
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

        Read-only by default — rejects CL verbs outside the inquiry
        allowlist (DSP/RTV/PRT/CHK) at the Python boundary. Requires
        user confirmation. The wrapped ``SELECT QSYS2.QCMDEXC(...)`` runs
        through the server's ``execute_sql`` and passes both of its
        read-only layers (it parses as a QUERY). QCMDEXC returns ``1`` on
        success; raw CL output goes to the joblog — a QCMDEXC limitation,
        acceptable for R&D.

        Args:
            command: CL command text (e.g. ``"DSPSYSVAL SYSVAL(QMODEL)"``).
            read_only: If True, enforce the inquiry allowlist. Defaults
                to ``True``.

        Returns:
            Envelope with the command execution result on success or a
            canonical error on failure.
        """
        err = require_nonempty(command, "command")
        if err is not None:
            return err.to_envelope("run_cl")
        # A CL command is a single line — reject embedded control characters
        # (they can only smuggle a second command past the inquiry-verb gate).
        if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in command):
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
        # QCMDEXC returns 1 on success, -1 on failure. The wrapping SELECT
        # succeeds either way, so a -1 must NOT be reported as success — map it
        # to a failure envelope (raw CPF detail goes to the joblog).
        if env.get("ok"):
            data = env.get("data")
            row = data[0] if isinstance(data, list) and data else None
            if isinstance(row, dict) and -1 in row.values():
                elapsed = (env.get("ixora") or {}).get("elapsed_ms", 0.0)
                return _error_envelope(
                    "run_cl",
                    RUNTIME_CL_COMMAND_FAILED,
                    f"CL command failed (QCMDEXC returned -1): {command}. "
                    "Check the joblog for the CPF message.",
                    source="runtime",
                    elapsed_ms=elapsed,
                )
        return env

    async def discover_services(self, service_name_filter: str = "") -> Envelope:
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
        return await self._dispatch(
            "execute_sql", {"sql": query}, envelope_tool="discover_services"
        )

    def list_tools(
        self,
        tool_path: str | None = None,
        toolsets: list[str] | None = None,
        run_context: Any = None,
    ) -> Envelope:
        """List available YAML-defined IBM i tools.

        Sources (``tool_path`` and ``toolsets`` are mutually exclusive):

        - ``tool_path``: inspect a specific YAML file. Returns full
          inventory with names, descriptions, and parameter schemas.
        - ``toolsets``: enumerate tools in one or more named toolsets.

        When neither is given, the fallback resolves scope via
        :meth:`_resolve_scope`:

        - Curated toolsets (from ``run_context.dependencies`` or
          instance ``self.toolsets``) → enumerate each toolset's
          canonical tool list
        - Extras inventory (from
          ``run_context.dependencies['ibmi_extra_inventory']``) →
          flat list with description + parameter names
        - Empty → ``PREFLIGHT_NO_DISCOVERY_SOURCE``

        Args:
            tool_path: Path to a YAML tool file inside the workspace.
                Defaults to ``None``.
            toolsets: One or more toolset names to enumerate. Defaults
                to ``None`` (falls back to resolved scope).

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

        if tool_path:
            return self._list_tools_from_file(tool_path, start=start)

        if toolsets is not None:
            return self._list_tools_from_scope(list(toolsets), start=start)

        resolved_toolsets, _allowed, extra_inventory, scoped = self._resolve_scope(
            run_context
        )

        if resolved_toolsets:
            # Mixed scope (curated toolsets + the agent's own YAML tools): list
            # BOTH. Passing extra_inventory merges the per-component extras in
            # so they aren't hidden behind the toolset branch.
            return self._list_tools_from_scope(
                list(resolved_toolsets), start=start, extra_inventory=extra_inventory
            )

        if extra_inventory:
            inventory = sorted(
                (dict(entry) for entry in extra_inventory),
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

        if not scoped:
            # Unrestricted agent (no declared scope): enumerate every available
            # toolset so discovery matches what run_tool will actually accept.
            return self._list_tools_from_scope(list(list_toolsets()), start=start)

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
        extra_inventory: tuple[dict[str, Any], ...] = (),
    ) -> Envelope:
        """Enumerate tools from one or more named toolsets.

        When ``extra_inventory`` is supplied (the per-component custom YAML
        tools from :meth:`_resolve_scope`), its entries are merged in — by name,
        toolset tools winning on a clash — so an agent scoped with *both*
        curated toolsets and its own tools sees all of them.
        """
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

        if extra_inventory:
            seen = {t.get("name") for t in inventory}
            for entry in extra_inventory:
                name = entry.get("name")
                if isinstance(name, str) and name not in seen:
                    inventory.append(cast(ToolInventoryEntry, dict(entry)))
                    seen.add(name)

        inventory.sort(key=lambda t: t["name"])

        return _python_success_envelope(
            "list_tools",
            data={
                "source": "scope+extras" if extra_inventory else "scope",
                "toolsets": list(toolsets),
                "tools": inventory,
            },
            rows=len(inventory),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )

    def list_toolsets(self, run_context: Any = None) -> Envelope:
        """List curated toolset names currently in scope, with metadata.

        Resolution mirrors :meth:`list_tools`:

        - If ``run_context.dependencies`` carries ``ibmi_toolsets``,
          that overrides the constructor scope (builder-registered
          agents).
        - Otherwise the constructor scope (``self.toolsets``) is used.

        Returns:
            Envelope with ``data`` = ``{source: "scope", toolsets:
            [{name, title, description, tool_count}, ...]}``.
        """
        start = time.monotonic()
        resolved_toolsets, _allowed, _extra, scoped = self._resolve_scope(run_context)
        if not resolved_toolsets and not scoped:
            # Unrestricted agent: surface every available toolset.
            resolved_toolsets = tuple(list_toolsets())
        if not resolved_toolsets:
            return PreflightError(
                code=PREFLIGHT_NO_DISCOVERY_SOURCE,
                message="No toolsets in scope.",
            ).to_envelope(
                "list_toolsets",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        try:
            metadata = get_toolsets_metadata(*resolved_toolsets)
        except KeyError as exc:
            bad = exc.args[0] if exc.args else "?"
            return PreflightError(
                code=PREFLIGHT_UNKNOWN_TOOLSET,
                message=f"Unknown toolset: {bad!r}",
                details={
                    "requested": list(resolved_toolsets),
                    "available": sorted(list_toolsets()),
                },
            ).to_envelope(
                "list_toolsets",
                elapsed_ms=(time.monotonic() - start) * 1000,
            )

        return _python_success_envelope(
            "list_toolsets",
            data={"source": "scope", "toolsets": metadata},
            rows=len(metadata),
            elapsed_ms=(time.monotonic() - start) * 1000,
        )
