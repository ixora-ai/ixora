"""Smoke tests for agents/tools/ibmi (MCP-backed IBMiToolkit).

All tests run without a live MCP server. Discovery/preflight paths are
pure Python; SQL builders are pure functions; the dispatcher is driven
by injecting a fake MCP ``ClientSession`` onto ``toolkit.session`` (the
static-mode session ``get_session_for_run`` returns when no
``header_provider`` is configured). Every assertion reads fields off the
returned :class:`Envelope` directly (it's a ``dict`` subclass); no
``json.loads`` dance is needed.

``asyncio_mode = "auto"`` is set in ``pyproject.toml``, so the async
toolkit methods are exercised by plain ``async def test_*`` functions.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from agents.tools.ibmi import (
    ENVELOPE_PARSE_FAILURE,
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_READ_ONLY_VIOLATION,
    PREFLIGHT_SCHEMA_NOT_DISCLOSED,
    PREFLIGHT_TOOL_NOT_IN_SCOPE,
    RUNTIME_CL_COMMAND_FAILED,
    RUNTIME_MCP_INVALID_PARAMS,
    RUNTIME_MCP_TIMEOUT,
    RUNTIME_MCP_TOOL_ERROR,
    RUNTIME_MCP_TOOL_NOT_FOUND,
    RUNTIME_MCP_UNREACHABLE,
    Envelope,
    IBMiToolkit,
    _escape_sql_literal,
    qcmdexc_wrap,
    services_info_query,
)

# ---------------------------------------------------------------------
# §A  Helpers / fixtures — fake MCP session
# ---------------------------------------------------------------------


class _FakeResult:
    """Duck-type stand-in for an MCP ``CallToolResult``."""

    def __init__(
        self,
        *,
        structured: Any = None,
        content_text: str | None = None,
        is_error: bool = False,
    ) -> None:
        self.structuredContent = structured
        self.isError = is_error
        self.content = [type("B", (), {"text": content_text})()] if content_text else []


class FakeMCPSession:
    """Records ``call_tool`` invocations and replays queued results.

    ``results`` is a list whose entries are either :class:`_FakeResult`
    objects (returned in order) or :class:`BaseException` instances
    (raised in order). When the queue is exhausted, a generic success
    result is returned so a single-step happy path needs no boilerplate.
    """

    def __init__(self, results: list[Any] | None = None) -> None:
        self._results = list(results) if results else []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._sticky_exc: BaseException | None = None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> _FakeResult:
        self.calls.append((name, arguments))
        if self._results:
            r = self._results.pop(0)
            if isinstance(r, BaseException):
                # Sticky: a simulated failure persists so the _dispatch
                # reconnect-retry sees the same error on its second attempt.
                self._sticky_exc = r
                raise r
            return r
        if self._sticky_exc is not None:
            raise self._sticky_exc
        return _FakeResult(structured={"success": True, "data": []})


@pytest.fixture(autouse=True)
def _no_real_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralize the _dispatch reconnect-retry's network call in unit tests.

    ``_dispatch`` re-establishes a stale/missing session via ``connect()``
    before retrying once (needed for the shared, DB-rehydrated instance).
    Patch ``connect`` to a no-op so a simulated session failure retries
    against the same injected ``FakeMCPSession`` instead of dialing the
    real MCP server.
    """

    async def _noop(self: Any, force: bool = False) -> None:
        return None

    monkeypatch.setattr(IBMiToolkit, "connect", _noop)


def _ok(data: Any = None, *, metadata: dict[str, Any] | None = None) -> _FakeResult:
    """A successful structured MCP result with the given ``data`` payload."""
    structured: dict[str, Any] = {"success": True, "data": data}
    if metadata is not None:
        structured["metadata"] = metadata
    return _FakeResult(structured=structured)


def _fail(code: str, message: str) -> _FakeResult:
    """A domain-failure MCP result (``success: false``)."""
    return _FakeResult(
        structured={"success": False, "error": {"code": code, "message": message}}
    )


@pytest.fixture
def toolkit() -> IBMiToolkit:
    """Unscoped toolkit — no toolsets."""
    return IBMiToolkit()


@pytest.fixture
def scoped_toolkit() -> IBMiToolkit:
    """Scoped toolkit — uses the ``performance`` toolset allowlist."""
    return IBMiToolkit(toolsets=["performance"])


# ---------------------------------------------------------------------
# §B  SQL builders (pure functions — no MCP, no toolkit)
# ---------------------------------------------------------------------


def test_escape_sql_literal_doubles_quotes() -> None:
    assert _escape_sql_literal("O'Brien") == "O''Brien"
    assert _escape_sql_literal("no-quote") == "no-quote"
    assert _escape_sql_literal("a'b'c") == "a''b''c"


def test_qcmdexc_wrap_escapes_quotes() -> None:
    wrapped = qcmdexc_wrap("DSPJOB JOB(O'Brien)")

    assert "'DSPJOB JOB(O''Brien)'" in wrapped
    assert wrapped.startswith("SELECT QSYS2.QCMDEXC(")
    assert wrapped.endswith(" FROM SYSIBM.SYSDUMMY1")


def test_services_info_query_with_and_without_filter() -> None:
    unfiltered = services_info_query(None)
    assert "WHERE" not in unfiltered
    assert unfiltered.endswith("ORDER BY SERVICE_SCHEMA_NAME, SERVICE_NAME")

    filtered = services_info_query("SYSTEM_%")
    assert "WHERE SERVICE_NAME LIKE 'SYSTEM_%'" in filtered

    # Apostrophes in filter must be doubled.
    escaped = services_info_query("O'Brien%")
    assert "LIKE 'O''Brien%'" in escaped


# ---------------------------------------------------------------------
# §C  Envelope canonical JSON wire-format
# ---------------------------------------------------------------------


def test_envelope_str_is_canonical_json() -> None:
    env = Envelope({"ok": True, "data": None, "count": 3})
    rendered = str(env)

    # Canonical JSON: lowercase ``true``/``null``, double-quoted keys.
    assert rendered == '{"ok": true, "data": null, "count": 3}'

    # And round-trips through json.loads as expected.
    assert json.loads(rendered) == {"ok": True, "data": None, "count": 3}


def test_envelope_is_a_dict_subclass() -> None:
    env = Envelope({"ok": False, "error": {"code": "X", "message": "y"}})
    assert isinstance(env, dict)
    assert env["ok"] is False
    assert env["error"]["code"] == "X"


# ---------------------------------------------------------------------
# §D  Preflight envelopes — wrapped methods never reach the MCP session
# ---------------------------------------------------------------------


async def test_preflight_envelope_shape_cl_read_only_violation(
    toolkit: IBMiToolkit,
) -> None:
    # The MCP session must NOT be touched when preflight fails.
    toolkit.session = FakeMCPSession()

    env = await toolkit.run_cl("DLTLIB LIB(X)")

    assert env["ok"] is False
    assert env["command"] == "run_cl"
    assert env["error"]["code"] == PREFLIGHT_READ_ONLY_VIOLATION
    assert env["ixora"]["source"] == "preflight"
    assert env["error"]["details"]["command"] == "DLTLIB LIB(X)"
    assert toolkit.session.calls == []


async def test_preflight_envelope_run_tool_scope_failure(
    scoped_toolkit: IBMiToolkit,
) -> None:
    scoped_toolkit.session = FakeMCPSession()

    env = await scoped_toolkit.run_tool("not_in_scope")

    assert env["ok"] is False
    assert env["command"] == "run_tool"
    assert env["error"]["code"] == PREFLIGHT_TOOL_NOT_IN_SCOPE
    assert env["error"]["details"]["toolsets"] == ["performance"]
    assert "allowed_tools" in env["error"]["details"]
    assert scoped_toolkit.session.calls == []


# ---------------------------------------------------------------------
# §E  list_tools — discovery source rules (local, no MCP)
# ---------------------------------------------------------------------


def test_list_tools_unrestricted_lists_all(toolkit: IBMiToolkit) -> None:
    # An unrestricted agent (no declared scope) now enumerates every toolset
    # so discovery matches what run_tool will accept (was NO_DISCOVERY_SOURCE).
    env = toolkit.list_tools()

    assert env["ok"] is True
    assert env["data"]["source"] == "scope"
    assert len(env["data"]["tools"]) > 0


def test_list_tools_deny_all_no_discovery(toolkit: IBMiToolkit) -> None:
    # A scoped agent whose deps resolve to empty (builder created with
    # toolsets=[]) denies discovery rather than falling open.
    env = toolkit.list_tools(run_context=_ctx({"ibmi_toolsets": []}))

    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_NO_DISCOVERY_SOURCE
    assert env["ixora"]["source"] == "preflight"


def test_list_tools_ambiguous_sources(toolkit: IBMiToolkit) -> None:
    env = toolkit.list_tools(
        tool_path="tools/performance.yaml", toolsets=["performance"]
    )

    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_AMBIGUOUS_DISCOVERY
    assert env["error"]["details"]["tool_path"] == "tools/performance.yaml"
    assert env["error"]["details"]["toolsets"] == ["performance"]


def test_list_tools_from_scope_unified_shape(scoped_toolkit: IBMiToolkit) -> None:
    # Zero-arg call falls back to instance-level toolsets scope.
    env = scoped_toolkit.list_tools()

    assert env["ok"] is True
    assert env["command"] == "list_tools"
    assert env["data"]["source"] == "scope"
    assert env["data"]["toolsets"] == ["performance"]
    assert isinstance(env["data"]["tools"], list)
    assert len(env["data"]["tools"]) >= 1
    assert env["meta"]["rows"] == len(env["data"]["tools"])
    assert env["ixora"]["source"] == "python"


def test_list_tools_merges_toolsets_and_extras(toolkit: IBMiToolkit) -> None:
    """Mixed scope lists BOTH the curated toolset tools and the agent's own
    YAML tools.

    Regression: a builder-created agent scoped with both ``ibmi_toolsets`` and
    ``ibmi_extra_tools`` used to see only the toolset's tools — ``list_tools``
    returned early on the toolset branch and hid the per-component extras, so
    the agent could never discover (and therefore never run) its custom tools.
    """
    ctx = _ctx(
        {
            "ibmi_toolsets": ["performance"],
            "ibmi_extra_tools": ["my_custom_tool"],
            "ibmi_extra_inventory": [
                {
                    "name": "my_custom_tool",
                    "description": "A custom YAML tool",
                    "parameters": ["limit"],
                }
            ],
        }
    )
    env = toolkit.list_tools(run_context=ctx)

    assert env["ok"] is True
    assert env["data"]["source"] == "scope+extras"
    names = [t["name"] for t in env["data"]["tools"]]
    assert "my_custom_tool" in names  # the custom tool is surfaced...
    assert len(names) > 1  # ...alongside the curated toolset's tools
    assert env["meta"]["rows"] == len(names)


def test_list_tools_explicit_toolset_does_not_merge_extras(
    toolkit: IBMiToolkit,
) -> None:
    """An explicit ``toolsets=`` query stays pure — extras only merge on the
    zero-arg scope fallback."""
    ctx = _ctx(
        {
            "ibmi_toolsets": ["performance"],
            "ibmi_extra_tools": ["my_custom_tool"],
            "ibmi_extra_inventory": [
                {"name": "my_custom_tool", "description": "x", "parameters": []}
            ],
        }
    )
    env = toolkit.list_tools(toolsets=["performance"], run_context=ctx)

    assert env["ok"] is True
    assert env["data"]["source"] == "scope"
    assert "my_custom_tool" not in [t["name"] for t in env["data"]["tools"]]


def test_list_tools_extra_name_collision_keeps_toolset_entry(
    toolkit: IBMiToolkit,
) -> None:
    """When an extra shares a name with a curated toolset tool, the toolset
    entry wins and the tool is not duplicated (dedupe on merge)."""
    ctx = _ctx(
        {
            "ibmi_toolsets": ["performance"],
            "ibmi_extra_tools": ["system_status"],  # collides with a real tool
            "ibmi_extra_inventory": [
                {
                    "name": "system_status",
                    "description": "SHOULD_NOT_WIN",
                    "parameters": [],
                }
            ],
        }
    )
    env = toolkit.list_tools(run_context=ctx)

    assert env["ok"] is True
    assert env["data"]["source"] == "scope+extras"
    names = [t["name"] for t in env["data"]["tools"]]
    assert names.count("system_status") == 1  # not duplicated
    entry = next(t for t in env["data"]["tools"] if t["name"] == "system_status")
    assert entry.get("description") != "SHOULD_NOT_WIN"  # toolset entry wins
    assert env["meta"]["rows"] == len(set(names))  # no row inflation


# ---------------------------------------------------------------------
# §E.1  list_toolsets — toolset-level metadata enumeration (local, no MCP)
# ---------------------------------------------------------------------


def test_list_toolsets_returns_metadata_for_constructor_scope() -> None:
    tk = IBMiToolkit(toolsets=["performance"])

    env = tk.list_toolsets()

    assert env["ok"] is True
    assert env["command"] == "list_toolsets"
    assert env["data"]["source"] == "scope"
    assert env["ixora"]["source"] == "python"
    metadata = env["data"]["toolsets"]
    assert len(metadata) == 1
    entry = metadata[0]
    assert entry["name"] == "performance"
    assert isinstance(entry["title"], str)
    assert isinstance(entry["description"], str)
    assert isinstance(entry["tool_count"], int) and entry["tool_count"] >= 1
    assert env["meta"]["rows"] == 1


def test_list_toolsets_returns_metadata_for_every_known_toolset() -> None:
    """Passing the full list_toolsets() result yields one entry per toolset."""
    from agents.utils.tools import list_toolsets as all_names

    names = all_names()
    tk = IBMiToolkit(toolsets=names)

    env = tk.list_toolsets()
    assert env["ok"] is True
    returned = [entry["name"] for entry in env["data"]["toolsets"]]
    assert returned == list(names)


def test_list_toolsets_not_registered_when_no_toolsets() -> None:
    tk = IBMiToolkit()  # yaml tools enabled, but no toolsets

    assert "list_toolsets" not in tk.functions


def test_list_toolsets_not_registered_when_yaml_tools_disabled() -> None:
    tk = IBMiToolkit(toolsets=["performance"], enable_yaml_tools=False)

    assert "list_toolsets" not in tk.functions


def test_list_toolsets_registered_when_both_conditions_hold() -> None:
    tk = IBMiToolkit(toolsets=["performance"])

    assert "list_toolsets" in tk.functions


def test_list_toolsets_honors_run_context_dependencies() -> None:
    tk = IBMiToolkit(toolsets=["performance"])
    ctx = _ctx({"ibmi_toolsets": ["daily_health"]})

    env = tk.list_toolsets(run_context=ctx)

    assert env["ok"] is True
    names = [entry["name"] for entry in env["data"]["toolsets"]]
    assert names == ["daily_health"]


def test_list_toolsets_constructor_rejects_unknown_toolset() -> None:
    with pytest.raises(ValueError, match="Unknown toolset"):
        IBMiToolkit(toolsets=["does_not_exist"])


# ---------------------------------------------------------------------
# §F  Dispatch — MCP call mapping + envelope synthesis
# ---------------------------------------------------------------------


async def test_dispatch_mcp_success(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession(
        [_ok([{"COL": 1}], metadata={"rowCount": 1, "hasMore": False})]
    )

    env = await toolkit.run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")

    # The recorded server call is ``execute_sql {"sql": ...}``.
    assert toolkit.session.calls == [
        ("execute_sql", {"sql": "SELECT 1 FROM SYSIBM.SYSDUMMY1"})
    ]
    # Success envelope, server-sourced.
    assert env["ok"] is True
    assert env["data"] == [{"COL": 1}]
    assert env["meta"]["rows"] == 1
    # Ixora metadata identifies which Python method dispatched.
    assert env["ixora"]["tool"] == "run_sql"
    assert env["ixora"]["source"] == "mcp"
    assert "elapsed_ms" in env["ixora"]


async def test_dispatch_mcp_domain_failure(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_fail("SQL_ERROR", "SQL0204 not found")])

    env = await toolkit.run_sql("SELECT * FROM DOES_NOT_EXIST")

    assert env["ok"] is False
    assert env["error"]["code"] == "SQL_ERROR"
    assert env["error"]["message"] == "SQL0204 not found"
    # Source is "mcp" because the server replied with a structured failure.
    assert env["ixora"]["source"] == "mcp"
    assert env["ixora"]["tool"] == "run_sql"


def test_tool_timeout_seconds_sourced_from_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``MCP_TOOL_TIMEOUT_SECONDS`` flows into the toolkit's ``timeout_seconds``.

    Covers the raw ``IBMiToolkit()`` (agent-builder) construction path, which
    previously fell back to MCPTools' 10s base default. ``timeout_seconds`` is
    the single knob behind both the ``_invoke`` ``asyncio.wait_for`` wall and the
    agno ``ClientSession`` read timeout, so this one assertion proves the
    configured value reaches both. ``_scrub_test_env`` restores env afterwards.
    """
    import config

    monkeypatch.setenv("MCP_TOOL_TIMEOUT_SECONDS", "75")
    config.reload()

    assert IBMiToolkit().timeout_seconds == 75


async def test_dispatch_mcp_timeout_synthesis(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([TimeoutError("call timed out")])

    env = await toolkit.run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")

    assert env["ok"] is False
    assert env["command"] == "run_sql"
    assert env["error"]["code"] == RUNTIME_MCP_TIMEOUT
    assert env["ixora"]["source"] == "runtime"


async def test_dispatch_mcp_unreachable_synthesis(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([ConnectionError("connection refused")])

    env = await toolkit.run_sql("SELECT 1")

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_UNREACHABLE
    assert env["ixora"]["source"] == "runtime"


async def test_dispatch_mcp_tool_not_found_synthesis(toolkit: IBMiToolkit) -> None:
    # -32602 whose message indicates an unregistered tool -> TOOL_NOT_FOUND.
    toolkit.session = FakeMCPSession(
        [RuntimeError("MCP error -32602: Tool 'foo' not found")]
    )

    env = await toolkit.run_sql("SELECT 1")

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_TOOL_NOT_FOUND
    assert env["ixora"]["source"] == "runtime"


async def test_dispatch_mcp_invalid_params_synthesis(toolkit: IBMiToolkit) -> None:
    # -32602 whose message is an ordinary bad-argument error (no "not found")
    # maps to RUNTIME_MCP_INVALID_PARAMS, not the misleading TOOL_NOT_FOUND.
    toolkit.session = FakeMCPSession(
        [RuntimeError("MCP error -32602: Invalid arguments for tool describe: too_big")]
    )

    env = await toolkit.run_sql("SELECT 1")

    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_INVALID_PARAMS
    assert env["ixora"]["source"] == "runtime"


async def test_dispatch_envelope_parse_failure(toolkit: IBMiToolkit) -> None:
    # No structuredContent, and the text content block isn't valid JSON.
    toolkit.session = FakeMCPSession([_FakeResult(content_text="not json at all")])

    env = await toolkit.run_sql("SELECT 1")

    assert env["ok"] is False
    assert env["error"]["code"] == ENVELOPE_PARSE_FAILURE
    assert env["ixora"]["source"] == "runtime"


async def test_dispatch_describe_full_body_preserved(toolkit: IBMiToolkit) -> None:
    # describe_sql_object returns NO `data` array — a `sql` DDL string plus the
    # echoed object_name/library/type. The whole body (minus success) must reach
    # the LLM, not just the bare sql. Regression: the model `body` accessor.
    toolkit.session = FakeMCPSession(
        [
            _FakeResult(
                structured={
                    "success": True,
                    "sql": "CREATE VIEW QSYS2.ACTIVE_JOB_INFO ...",
                    "object_name": "ACTIVE_JOB_INFO",
                    "object_library": "QSYS2",
                    "object_type": "VIEW",
                    "executionTime": 4.0,
                }
            )
        ]
    )

    env = await toolkit.describe("QSYS2.ACTIVE_JOB_INFO", "VIEW")

    assert env["ok"] is True
    assert env["data"] == {
        "sql": "CREATE VIEW QSYS2.ACTIVE_JOB_INFO ...",
        "object_name": "ACTIVE_JOB_INFO",
        "object_library": "QSYS2",
        "object_type": "VIEW",
        "executionTime": 4.0,
    }
    assert env["ixora"]["source"] == "mcp"


async def test_dispatch_iserror_top_level_code_preserved(
    toolkit: IBMiToolkit,
) -> None:
    # isError body with {code, message} at the TOP level (no `error` key) — the
    # factory-fallback shape. The code must NOT be lost. Regression.
    toolkit.session = FakeMCPSession(
        [
            _FakeResult(
                structured={"code": "-32010", "message": "internal boom"},
                is_error=True,
            )
        ]
    )

    env = await toolkit.run_sql("SELECT 1")

    assert env["ok"] is False
    assert env["error"]["code"] == "-32010"
    assert env["error"]["message"] == "internal boom"
    assert env["ixora"]["source"] == "mcp"


# ---------------------------------------------------------------------
# §G  Per-method MCP tool mapping (server tool name + params)
# ---------------------------------------------------------------------


async def test_list_schemas_maps_to_list_schemas(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([])])

    env = await toolkit.list_schemas("Q%")

    assert toolkit.session.calls == [
        ("list_schemas", {"include_system": True, "filter": "Q%"})
    ]
    assert env["ok"] is True
    assert env["ixora"]["source"] == "mcp"


async def test_list_schemas_omits_filter_when_empty(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([])])

    await toolkit.list_schemas()

    assert toolkit.session.calls == [("list_schemas", {"include_system": True})]


async def test_list_tables_maps_to_list_tables_in_schema(
    toolkit: IBMiToolkit,
) -> None:
    toolkit.session = FakeMCPSession([_ok([])])

    env = await toolkit.list_tables("MYLIB")

    assert toolkit.session.calls == [
        ("list_tables_in_schema", {"schema_name": "MYLIB"})
    ]
    assert env["ixora"]["tool"] == "list_tables"


async def test_list_columns_maps_to_get_table_columns(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([])])

    env = await toolkit.list_columns("MYLIB", "MYTBL")

    assert toolkit.session.calls == [
        ("get_table_columns", {"schema_name": "MYLIB", "table_name": "MYTBL"})
    ]
    assert env["ixora"]["tool"] == "list_columns"


async def test_list_related_maps_to_get_related_objects(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([]), _ok([])])

    await toolkit.list_related("MYLIB", "MYTBL")
    env = await toolkit.list_related("MYLIB", "MYTBL", "index")

    assert toolkit.session.calls == [
        ("get_related_objects", {"library_name": "MYLIB", "file_name": "MYTBL"}),
        (
            "get_related_objects",
            {
                "library_name": "MYLIB",
                "file_name": "MYTBL",
                "object_type_filter": "INDEX",
            },
        ),
    ]
    assert env["ixora"]["tool"] == "list_related"


async def test_describe_maps_to_describe_sql_object_unqualified(
    toolkit: IBMiToolkit,
) -> None:
    toolkit.session = FakeMCPSession([_ok({})])

    await toolkit.describe("ACTIVE_JOB_INFO", "TABLE")

    assert toolkit.session.calls == [
        (
            "describe_sql_object",
            {"object_name": "ACTIVE_JOB_INFO", "object_type": "TABLE"},
        )
    ]


async def test_describe_splits_schema_qualified_name(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok({})])

    await toolkit.describe("QSYS2.ACTIVE_JOB_INFO", "VIEW")

    assert toolkit.session.calls == [
        (
            "describe_sql_object",
            {
                "object_name": "ACTIVE_JOB_INFO",
                "object_type": "VIEW",
                "object_library": "QSYS2",
            },
        )
    ]


async def test_validate_sql_maps_to_validate_query(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok({"valid": True})])

    env = await toolkit.validate_sql("SELECT 1")

    assert toolkit.session.calls == [("validate_query", {"sql_statement": "SELECT 1"})]
    assert env["ixora"]["tool"] == "validate_sql"


async def test_run_cl_wraps_command_in_qcmdexc(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([{"QCMDEXC_OK": 1}])])

    env = await toolkit.run_cl("DSPSYSVAL SYSVAL(QMODEL)")

    assert len(toolkit.session.calls) == 1
    name, params = toolkit.session.calls[0]
    assert name == "execute_sql"
    assert params["sql"] == qcmdexc_wrap("DSPSYSVAL SYSVAL(QMODEL)")
    assert env["ixora"]["tool"] == "run_cl"


async def test_discover_services_runs_services_info_query(
    toolkit: IBMiToolkit,
) -> None:
    toolkit.session = FakeMCPSession([_ok([])])

    env = await toolkit.discover_services("SYSTEM_%")

    assert len(toolkit.session.calls) == 1
    name, params = toolkit.session.calls[0]
    assert name == "execute_sql"
    assert params["sql"] == services_info_query("SYSTEM_%")
    assert env["ixora"]["tool"] == "discover_services"


async def test_run_tool_dispatches_named_tool(toolkit: IBMiToolkit) -> None:
    """run_tool (unscoped → unrestricted) dispatches the named server tool."""
    toolkit.session = FakeMCPSession([_ok([])])

    env = await toolkit.run_tool("system_status", {"limit": 10})

    assert toolkit.session.calls == [("system_status", {"limit": 10})]
    assert env["ok"] is True
    assert env["ixora"]["tool"] == "run_tool"


async def test_run_tool_accepts_json_string_parameters(toolkit: IBMiToolkit) -> None:
    """Legacy JSON-string parameters are parsed into a dict before dispatch."""
    toolkit.session = FakeMCPSession([_ok([])])

    await toolkit.run_tool("system_status", '{"limit": 5}')

    assert toolkit.session.calls == [("system_status", {"limit": 5})]


# ---------------------------------------------------------------------
# §H  describe_tool — local schema disclosure primitive (no MCP)
# ---------------------------------------------------------------------


def test_describe_tool_error_code_is_importable() -> None:
    """The preflight code is exported from the package surface."""
    assert PREFLIGHT_SCHEMA_NOT_DISCLOSED == "PREFLIGHT_SCHEMA_NOT_DISCLOSED"


def test_describe_tool_returns_local_schema(scoped_toolkit: IBMiToolkit) -> None:
    """describe_tool reads ``toolsets.json`` locally — no MCP call needed."""
    # Guard: the session must never be touched (would raise — it's unset).
    env = scoped_toolkit.describe_tool("system_status")

    assert env["ok"] is True
    assert env["command"] == "describe_tool"
    data = env["data"]
    assert data["name"] == "system_status"
    assert "description" in data
    assert isinstance(data["parameters"], list)
    assert data["toolsets"] == ["performance"]
    # The raw SQL ``statement`` is no longer surfaced.
    assert "sql" not in data
    # Local, Python-sourced envelope.
    assert env["ixora"]["tool"] == "describe_tool"
    assert env["ixora"]["source"] == "python"


def test_describe_tool_scope_failure_envelope(
    scoped_toolkit: IBMiToolkit,
) -> None:
    """Scoped toolkit rejects out-of-scope describe via preflight."""
    env = scoped_toolkit.describe_tool("not_in_scope")

    assert env["ok"] is False
    assert env["command"] == "describe_tool"
    assert env["error"]["code"] == PREFLIGHT_TOOL_NOT_IN_SCOPE
    assert env["ixora"]["source"] == "preflight"
    assert env["error"]["details"]["toolsets"] == ["performance"]


def test_describe_tool_records_session_state(
    scoped_toolkit: IBMiToolkit,
) -> None:
    """Successful describe mutates run_context.session_state in place."""
    from types import SimpleNamespace

    ctx = SimpleNamespace(session_state={}, dependencies=None)
    env = scoped_toolkit.describe_tool("system_status", run_context=ctx)

    assert env["ok"] is True
    assert "ibmi_described" in ctx.session_state
    described = ctx.session_state["ibmi_described"]
    # List — not set — because session_state is JSON-serialized to the DB.
    assert isinstance(described, list)
    assert "system_status" in described


# ---------------------------------------------------------------------
# §I  run_tool pre-hook gate (PREFLIGHT_SCHEMA_NOT_DISCLOSED)
# ---------------------------------------------------------------------


def test_pre_hook_blocks_undisclosed_run_tool() -> None:
    """The hook raises AgentRunException when the tool was not described."""
    from types import SimpleNamespace

    from agno.exceptions import AgentRunException

    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    fc = SimpleNamespace(arguments={"tool_name": "active_job_info"})
    ctx = SimpleNamespace(session_state={})

    with pytest.raises(AgentRunException) as exc_info:
        _require_schema_disclosed(fc, ctx)

    assert PREFLIGHT_SCHEMA_NOT_DISCLOSED in str(exc_info.value)


def test_pre_hook_allows_disclosed_run_tool() -> None:
    """The hook returns silently when the tool name is already disclosed."""
    from types import SimpleNamespace

    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    fc = SimpleNamespace(arguments={"tool_name": "active_job_info"})
    ctx = SimpleNamespace(session_state={"ibmi_described": {"active_job_info"}})

    # No exception raised — successful pass-through is the contract.
    _require_schema_disclosed(fc, ctx)


def test_pre_hook_blocks_when_session_state_missing() -> None:
    """Missing/None session_state is treated as not-yet-described."""
    from types import SimpleNamespace

    from agno.exceptions import AgentRunException

    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    fc = SimpleNamespace(arguments={"tool_name": "active_job_info"})

    # run_context is None
    with pytest.raises(AgentRunException) as exc_info_a:
        _require_schema_disclosed(fc, None)
    assert PREFLIGHT_SCHEMA_NOT_DISCLOSED in str(exc_info_a.value)

    # session_state is None
    ctx_none_state = SimpleNamespace(session_state=None)
    with pytest.raises(AgentRunException) as exc_info_b:
        _require_schema_disclosed(fc, ctx_none_state)
    assert PREFLIGHT_SCHEMA_NOT_DISCLOSED in str(exc_info_b.value)


def test_pre_hook_blocks_when_tool_name_missing() -> None:
    """Defensive: malformed FunctionCall (no tool_name) is rejected."""
    from types import SimpleNamespace

    from agno.exceptions import AgentRunException

    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    fc = SimpleNamespace(arguments={})
    ctx = SimpleNamespace(session_state={"ibmi_described": {"active_job_info"}})

    with pytest.raises(AgentRunException) as exc_info:
        _require_schema_disclosed(fc, ctx)

    assert PREFLIGHT_SCHEMA_NOT_DISCLOSED in str(exc_info.value)


def test_run_tool_function_carries_pre_hook(toolkit: IBMiToolkit) -> None:
    """IBMiToolkit.__init__ wires the hook onto run_tool's Function."""
    from agents.tools.ibmi.toolkit import _require_schema_disclosed

    assert toolkit.functions["run_tool"].pre_hook is _require_schema_disclosed


def test_describe_tool_function_has_no_pre_hook(toolkit: IBMiToolkit) -> None:
    """describe_tool is the disclosure primitive — never gated by the hook."""
    assert toolkit.functions["describe_tool"].pre_hook is None


# ---------------------------------------------------------------------
# §J  Per-call scope resolution via run_context.dependencies
# ---------------------------------------------------------------------


def _ctx(dependencies: dict[str, Any] | None = None) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(dependencies=dependencies, session_state={})


def test_resolve_scope_falls_back_to_instance(toolkit: IBMiToolkit) -> None:
    """Unscoped instance + run_context without ibmi deps = unrestricted."""
    toolsets, allowed, inventory, scoped = toolkit._resolve_scope(_ctx())

    assert toolsets == ()
    assert allowed == frozenset()
    assert inventory == ()
    assert scoped is False  # no declared scope -> unrestricted


def test_resolve_scope_static_agent_toolsets(scoped_toolkit: IBMiToolkit) -> None:
    """Scoped instance + None context = instance-level scope."""
    toolsets, allowed, inventory, scoped = scoped_toolkit._resolve_scope(None)

    assert toolsets == ("performance",)
    assert len(allowed) >= 1
    assert inventory == ()
    assert scoped is True  # curated static toolsets -> scoped


def test_resolve_scope_dependencies_override_instance(
    scoped_toolkit: IBMiToolkit,
) -> None:
    """run_context.dependencies wins over instance defaults."""
    ctx = _ctx(
        {
            "ibmi_toolsets": ["daily_health"],
            "ibmi_extra_tools": ["my_custom"],
            "ibmi_extra_inventory": [
                {"name": "my_custom", "description": "custom", "parameters": []}
            ],
        }
    )
    toolsets, allowed, inventory, scoped = scoped_toolkit._resolve_scope(ctx)

    assert toolsets == ("daily_health",)
    assert "my_custom" in allowed
    assert inventory == (
        {"name": "my_custom", "description": "custom", "parameters": []},
    )
    assert scoped is True  # builder dependencies present -> scoped


def test_resolve_scope_extras_only(toolkit: IBMiToolkit) -> None:
    """Dependencies with only extras yield an extras-only scope."""
    ctx = _ctx({"ibmi_extra_tools": ["foo", "bar"]})
    toolsets, allowed, inventory, scoped = toolkit._resolve_scope(ctx)

    assert toolsets == ()
    assert allowed == frozenset({"foo", "bar"})
    assert inventory == ()
    assert scoped is True  # builder dependencies present -> scoped (deny-all if empty)


def test_resolve_scope_inventory_extends_extras(toolkit: IBMiToolkit) -> None:
    """Inventory entries implicitly extend the flat ``extra_tools`` list."""
    ctx = _ctx(
        {
            "ibmi_extra_inventory": [
                {"name": "foo", "description": "x", "parameters": []},
                {"name": "bar", "description": "y", "parameters": ["p1"]},
            ],
        }
    )
    _toolsets, allowed, inventory, _scoped = toolkit._resolve_scope(ctx)

    assert allowed == frozenset({"foo", "bar"})
    assert len(inventory) == 2


def test_require_toolset_scope_gate_with_only_extras() -> None:
    """Broadened gate: a non-empty ``allowed`` alone enforces scope."""
    from agents.tools.ibmi.preflight import require_toolset_scope

    err = require_toolset_scope("bar", (), frozenset({"foo"}))

    assert err is not None
    assert err.code == PREFLIGHT_TOOL_NOT_IN_SCOPE


def test_require_toolset_scope_gate_unrestricted_default() -> None:
    """No toolsets AND no allowlist => unrestricted legacy behavior."""
    from agents.tools.ibmi.preflight import require_toolset_scope

    assert require_toolset_scope("anything", (), frozenset()) is None


async def test_run_tool_rejects_out_of_scope_via_dependencies(
    toolkit: IBMiToolkit,
) -> None:
    """run_tool reads scope from ``run_context.dependencies``."""
    toolkit.session = FakeMCPSession()

    ctx = _ctx({"ibmi_extra_tools": ["only_me"]})
    env = await toolkit.run_tool("not_me", run_context=ctx)

    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_TOOL_NOT_IN_SCOPE
    assert toolkit.session.calls == []


def test_list_tools_extras_fallback_from_dependencies(
    toolkit: IBMiToolkit,
) -> None:
    """list_tools zero-arg enumerates extras from run_context.dependencies."""
    ctx = _ctx(
        {
            "ibmi_extra_inventory": [
                {"name": "alpha", "description": "a", "parameters": []},
                {"name": "beta", "description": "b", "parameters": ["p"]},
            ],
        }
    )
    env = toolkit.list_tools(run_context=ctx)

    assert env["ok"] is True
    assert env["data"]["source"] == "extras"
    names = [t["name"] for t in env["data"]["tools"]]
    assert names == ["alpha", "beta"]
    assert env["data"]["tools"][0]["description"] == "a"


def test_list_tools_scope_via_dependencies_toolsets(
    toolkit: IBMiToolkit,
) -> None:
    """list_tools zero-arg uses dependencies.ibmi_toolsets as the scope."""
    ctx = _ctx({"ibmi_toolsets": ["performance"]})
    env = toolkit.list_tools(run_context=ctx)

    assert env["ok"] is True
    assert env["data"]["source"] == "scope"
    assert env["data"]["toolsets"] == ["performance"]


# ---------------------------------------------------------------------
# §K  validate_and_run_sql — validate-then-execute composition
# ---------------------------------------------------------------------


async def test_validate_and_run_sql_happy_path_runs_both_steps(
    toolkit: IBMiToolkit,
) -> None:
    """Validation OK → execute runs; two MCP calls in order."""
    toolkit.session = FakeMCPSession(
        [_ok({"valid": True}), _ok([{"COL": 1}], metadata={"rowCount": 1})]
    )

    env = await toolkit.validate_and_run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")

    # Step 1: validate_query; step 2: execute_sql — both carry the statement.
    assert toolkit.session.calls == [
        ("validate_query", {"sql_statement": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}),
        ("execute_sql", {"sql": "SELECT 1 FROM SYSIBM.SYSDUMMY1"}),
    ]
    # Returned envelope is the EXECUTE result, tagged run_sql (the dispatch
    # label), not validate_and_run_sql.
    assert env["ok"] is True
    assert env["data"] == [{"COL": 1}]
    assert env["ixora"]["tool"] == "run_sql"


async def test_validate_and_run_sql_validation_failure_skips_execute(
    toolkit: IBMiToolkit,
) -> None:
    """Validation NOT OK → execute is skipped; envelope returned verbatim."""
    toolkit.session = FakeMCPSession(
        [_fail("SQL_PARSE_ERROR", "syntax error near WHRE")]
    )

    # Passes the lexical read-only gate (first token SELECT); the server
    # rejects the typo further in.
    env = await toolkit.validate_and_run_sql("SELECT 1 WHRE 1=1")

    # Exactly ONE MCP call — execute path was short-circuited.
    assert len(toolkit.session.calls) == 1
    assert toolkit.session.calls[0][0] == "validate_query"

    # Validation envelope is returned UNCHANGED so the LLM sees which step
    # failed.
    assert env["ok"] is False
    assert env["error"]["code"] == "SQL_PARSE_ERROR"
    assert env["ixora"]["tool"] == "validate_sql"


async def test_validate_and_run_sql_runtime_error_in_validate_skips_execute(
    toolkit: IBMiToolkit,
) -> None:
    """A validate-step timeout short-circuits the execute."""
    toolkit.session = FakeMCPSession([TimeoutError("call timed out")])

    env = await toolkit.validate_and_run_sql("SELECT 1")

    # Only validate was attempted; its synthesized timeout envelope's
    # ``ok: False`` triggers early-return before any execute dispatch.
    assert len(toolkit.session.calls) == 1
    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_TIMEOUT
    # Tagged validate_sql — execute never ran.
    assert env["ixora"]["tool"] == "validate_sql"


async def test_validate_and_run_sql_treats_missing_ok_field_as_failure(
    toolkit: IBMiToolkit,
) -> None:
    """Defensive: a validate envelope without ``ok`` must NOT execute.

    ``_parse_mcp_result`` always supplies ``ok``, so synthesize the
    malformed case directly by monkeypatching ``validate_sql`` to return an
    envelope missing the key. This locks in the fail-closed
    ``validation_env.get("ok", False)`` default.
    """

    async def _weird(_stmt: str) -> Envelope:
        return Envelope({"command": "validate_sql", "data": {}})

    toolkit.session = FakeMCPSession()
    toolkit.validate_sql = _weird  # type: ignore[method-assign]

    env = await toolkit.validate_and_run_sql("SELECT 1")

    # Execute was NOT called.
    assert toolkit.session.calls == []
    # The malformed envelope is returned to the caller unchanged.
    assert env.get("ok") in (False, None)


async def test_validate_and_run_sql_parse_failure_in_validate_skips_execute(
    toolkit: IBMiToolkit,
) -> None:
    """If the server emits garbage during validate, execute must NOT run."""
    toolkit.session = FakeMCPSession([_FakeResult(content_text="not json")])

    env = await toolkit.validate_and_run_sql("SELECT 1")

    assert len(toolkit.session.calls) == 1
    assert env["ok"] is False
    assert env["error"]["code"] == ENVELOPE_PARSE_FAILURE


async def test_validate_and_run_sql_execute_failure_propagates(
    toolkit: IBMiToolkit,
) -> None:
    """Validate OK, execute fails → execute envelope is returned as-is."""
    toolkit.session = FakeMCPSession(
        [_ok({"valid": True}), _fail("SQL_RUNTIME", "table locked")]
    )

    env = await toolkit.validate_and_run_sql("SELECT * FROM LOCKED_TBL")

    assert len(toolkit.session.calls) == 2
    assert env["ok"] is False
    assert env["error"]["code"] == "SQL_RUNTIME"
    # Execute step's tag — confirms the second dispatch ran.
    assert env["ixora"]["tool"] == "run_sql"


async def test_validate_and_run_sql_preserves_statement_with_quotes(
    toolkit: IBMiToolkit,
) -> None:
    """Statement is forwarded verbatim to BOTH steps — no escaping here."""
    statement = "SELECT * FROM T WHERE NAME = 'O''Brien'"
    toolkit.session = FakeMCPSession([_ok({"valid": True}), _ok([])])

    await toolkit.validate_and_run_sql(statement)

    assert toolkit.session.calls == [
        ("validate_query", {"sql_statement": statement}),
        ("execute_sql", {"sql": statement}),
    ]


# ---------------------------------------------------------------------
# §L  Toolkit registration: run_sql unregistered, surface contract
# ---------------------------------------------------------------------


def test_run_sql_is_not_registered_as_agent_tool(toolkit: IBMiToolkit) -> None:
    """run_sql exists on the class but is NOT in the LLM-facing function set."""
    # Method is still callable in Python (internal/test surface).
    assert callable(toolkit.run_sql)
    # But the Agno Function registry does not expose it.
    assert "run_sql" not in toolkit.functions


def test_validate_and_run_sql_is_registered_with_confirmation(
    toolkit: IBMiToolkit,
) -> None:
    """validate_and_run_sql is the LLM-facing SQL entrypoint and gated."""
    fn = toolkit.functions.get("validate_and_run_sql")
    assert fn is not None
    assert getattr(fn, "requires_confirmation", False) is True


def test_run_cl_remains_confirmation_gated(toolkit: IBMiToolkit) -> None:
    """Regression guard: refactor preserved run_cl in the confirmation list."""
    fn = toolkit.functions.get("run_cl")
    assert fn is not None
    assert getattr(fn, "requires_confirmation", False) is True


def test_registered_surface_is_exactly_the_eleven_methods(
    toolkit: IBMiToolkit,
) -> None:
    """Characterization: a default IBMiToolkit registers exactly these names.

    Locks the agent-visible surface (run_sql is intentionally absent;
    list_toolsets only registers when toolsets are scoped).
    """
    expected = {
        "run_cl",
        "list_schemas",
        "list_tables",
        "list_columns",
        "list_related",
        "describe",
        "validate_sql",
        "discover_services",
        "validate_and_run_sql",
        "describe_tool",
        "run_tool",
        "list_tools",
    }
    assert set(toolkit.functions) == expected

    # Confirmation + pre-hook contract.
    assert toolkit.functions["run_cl"].requires_confirmation is True
    assert toolkit.functions["validate_and_run_sql"].requires_confirmation is True
    assert toolkit.functions["run_tool"].pre_hook is not None

    # Parameter schemas reflect each method's signature.
    run_cl_props = toolkit.functions["run_cl"].parameters["properties"]
    assert "command" in run_cl_props
    assert "read_only" in run_cl_props

    list_columns_props = toolkit.functions["list_columns"].parameters["properties"]
    assert "schema" in list_columns_props
    assert "table" in list_columns_props


def test_scoped_surface_adds_list_toolsets(scoped_toolkit: IBMiToolkit) -> None:
    """A scoped toolkit registers list_toolsets — thirteen names total."""
    assert "list_toolsets" in scoped_toolkit.functions
    assert len(scoped_toolkit.functions) == 13


# ---------------------------------------------------------------------
# §M  enable_yaml_tools flag — opt-out of describe_tool/run_tool/list_tools
# ---------------------------------------------------------------------


def test_enable_yaml_tools_default_exposes_yaml_surface() -> None:
    """Default kwargs keep the YAML-tool surface exposed."""
    tk = IBMiToolkit()

    for name in ("describe_tool", "run_tool", "list_tools"):
        assert name in tk.functions, f"{name} should be registered by default"


def test_enable_yaml_tools_false_hides_yaml_surface() -> None:
    """enable_yaml_tools=False removes the discovery/dispatch trio."""
    tk = IBMiToolkit(enable_yaml_tools=False)

    for name in ("describe_tool", "run_tool", "list_tools"):
        assert name not in tk.functions, (
            f"{name} should be hidden when enable_yaml_tools=False"
        )

    # Core SQL/CL surface is unaffected.
    assert "validate_and_run_sql" in tk.functions
    assert "run_cl" in tk.functions


def test_enable_yaml_tools_false_skips_pre_hook_wiring_safely() -> None:
    """When run_tool isn't registered, the pre_hook wiring is a no-op.

    Regression: the constructor guards ``self.functions.get('run_tool')``
    against None; this asserts the guard holds (no AttributeError on init).
    """
    # The constructor itself must not raise.
    tk = IBMiToolkit(enable_yaml_tools=False)

    # And no orphaned hook attribute is left dangling.
    assert tk.functions.get("run_tool") is None


# ---------------------------------------------------------------------
# §H  Round-2 robustness fixes (regression tests)
# ---------------------------------------------------------------------


async def test_run_sql_rejects_empty_statement(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession()
    env = await toolkit.run_sql("   ")
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT
    assert env["ixora"]["source"] == "preflight"


async def test_run_tool_rejects_nondict_truthy_params(toolkit: IBMiToolkit) -> None:
    # A JSON number/array/bool must yield a canonical envelope, never a raw
    # TypeError from json.loads.
    toolkit.session = FakeMCPSession()
    for bad in (1.5, 12345, True, [1, 2, 3]):
        env = await toolkit.run_tool("active_job_info", bad)  # type: ignore[arg-type]
        assert env["ok"] is False, bad
        assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


async def test_run_tool_rejects_nondict_falsy_params(toolkit: IBMiToolkit) -> None:
    # Falsy non-strings (0, [], False) must NOT be silently coerced to {}.
    toolkit.session = FakeMCPSession()
    for bad in (0, [], False):
        env = await toolkit.run_tool("active_job_info", bad)  # type: ignore[arg-type]
        assert env["ok"] is False, bad
        assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


async def test_list_tables_rejects_whitespace(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession()
    env = await toolkit.list_tables("   ")
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


async def test_describe_rejects_bad_partition(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession()
    for bad in (".FOO", "FOO.", "A.B.C"):
        env = await toolkit.describe(bad)
        assert env["ok"] is False, bad
        assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


async def test_run_cl_reports_qcmdexc_failure(toolkit: IBMiToolkit) -> None:
    # QCMDEXC returns -1 on failure; the wrapping SELECT succeeds, so the
    # toolkit must surface a failure rather than report ok:true.
    toolkit.session = FakeMCPSession([_ok([{"QCMDEXC_OK": -1}])])
    env = await toolkit.run_cl("DSPLIB LIB(NOPE)")
    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_CL_COMMAND_FAILED
    assert env["ixora"]["source"] == "runtime"


async def test_run_cl_success_still_ok(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([{"QCMDEXC_OK": 1}])])
    env = await toolkit.run_cl("DSPLIB LIB(QGPL)")
    assert env["ok"] is True


async def test_scope_fails_closed_for_empty_builder_deps(
    toolkit: IBMiToolkit,
) -> None:
    # A builder agent created with toolsets=[] resolves to an empty scope but
    # MUST deny-all — never fall open to unrestricted MCP access.
    toolkit.session = FakeMCPSession()
    env = await toolkit.run_tool(
        "active_job_info", {}, run_context=_ctx({"ibmi_toolsets": []})
    )
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_TOOL_NOT_IN_SCOPE


def test_describe_tool_unrestricted_searches_all_toolsets(
    toolkit: IBMiToolkit,
) -> None:
    # An unrestricted agent can describe any real tool — previously it always
    # returned PREFLIGHT_FILE_NOT_FOUND because it searched an empty scope.
    env = toolkit.describe_tool("active_job_info")
    assert env["ok"] is True
    assert env["data"]["name"] == "active_job_info"


async def test_dispatch_recovers_jsonrpc_code_from_iserror_text(
    toolkit: IBMiToolkit,
) -> None:
    # isError with structuredContent=None: the -32602 lives only in the text
    # body. The parser must recover it, never leak ENVELOPE_MISSING_OK.
    toolkit.session = FakeMCPSession(
        [_FakeResult(content_text="MCP error -32602: Tool not found", is_error=True)]
    )
    env = await toolkit.run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_TOOL_NOT_FOUND


async def test_dispatch_iserror_without_code_uses_tool_error(
    toolkit: IBMiToolkit,
) -> None:
    # isError text with no recoverable code maps to RUNTIME_MCP_TOOL_ERROR,
    # not the internal ENVELOPE_MISSING_OK sentinel.
    toolkit.session = FakeMCPSession(
        [_FakeResult(content_text="some opaque server failure", is_error=True)]
    )
    env = await toolkit.run_sql("SELECT 1 FROM SYSIBM.SYSDUMMY1")
    assert env["ok"] is False
    assert env["error"]["code"] == RUNTIME_MCP_TOOL_ERROR


# ---------------------------------------------------------------------
# §I  Round-3 fixes (regression tests)
# ---------------------------------------------------------------------


async def test_run_sql_allows_multiline_and_tabs(toolkit: IBMiToolkit) -> None:
    # Newlines/tabs are valid whitespace INSIDE a SQL statement — the round-2
    # control-char guard wrongly rejected formatted SQL; require_nonempty must
    # now let it through to the server.
    toolkit.session = FakeMCPSession([_ok([{"C": 1}])])
    env = await toolkit.run_sql("SELECT 1 AS C\n\tFROM SYSIBM.SYSDUMMY1")
    assert env["ok"] is True
    assert toolkit.session.calls  # it actually dispatched


async def test_list_tables_rejects_control_char_identifier(
    toolkit: IBMiToolkit,
) -> None:
    # Identifiers are single tokens: control chars (incl DEL 0x7F, C1 range,
    # and embedded newline) are rejected even though statements allow them.
    toolkit.session = FakeMCPSession()
    for bad in ("QSYS2\x7f", "QSYS2\x85", "QSYS2\nDROP"):
        env = await toolkit.list_tables(bad)
        assert env["ok"] is False, bad
        assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT
    assert toolkit.session.calls == []  # never dispatched


async def test_run_tool_rejects_unhashable_tool_name(toolkit: IBMiToolkit) -> None:
    # An unhashable tool_name (list/dict) must yield a canonical envelope, not
    # an uncaught TypeError from `tool_name in allowed`.
    toolkit.session = FakeMCPSession()
    for bad in (["a", "b"], {"x": 1}):
        env = await toolkit.run_tool(bad)  # type: ignore[arg-type]
        assert env["ok"] is False
        assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


async def test_describe_tool_rejects_unhashable_tool_name(
    toolkit: IBMiToolkit,
) -> None:
    env = toolkit.describe_tool(["a", "b"])  # type: ignore[arg-type]
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT


# ---------------------------------------------------------------------
# §J  Round-4 fixes (regression tests)
# ---------------------------------------------------------------------


async def test_run_tool_rejects_write_capable_tool() -> None:
    # run_tool has no confirmation gate, so a write tool (readOnlyHint=false,
    # e.g. execute_cl_command) must be refused — routed to the gated run_cl.
    tk = IBMiToolkit(toolsets=["system_actions"])
    tk.session = FakeMCPSession()
    env = await tk.run_tool("execute_cl_command", {"cl_command": "DSPLIBL"})
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_READ_ONLY_VIOLATION
    assert tk.session.calls == []  # never dispatched


async def test_run_cl_rejects_embedded_control_chars(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession()
    env = await toolkit.run_cl("DSPLIB LIB(X)\nCRTLIB LIB(Y)")
    assert env["ok"] is False
    assert env["error"]["code"] == PREFLIGHT_INVALID_INPUT
    assert toolkit.session.calls == []


async def test_meta_rows_falls_back_to_data_length(toolkit: IBMiToolkit) -> None:
    # execute_sql metadata has no rowCount; meta.rows must reflect rows returned.
    toolkit.session = FakeMCPSession([_ok([{"X": 1}, {"X": 2}, {"X": 3}])])
    env = await toolkit.run_sql("SELECT X FROM T")
    assert env["ok"] is True
    assert env["meta"]["rows"] == 3


async def test_validate_sql_reframes_success_payload(toolkit: IBMiToolkit) -> None:
    toolkit.session = FakeMCPSession([_ok([{"NAME": "QCUSTCDT"}])])
    env = await toolkit.validate_sql("SELECT 1 FROM QIWS.QCUSTCDT")
    assert env["ok"] is True
    assert isinstance(env["data"], dict)
    assert env["data"]["referenced_objects"] == [{"NAME": "QCUSTCDT"}]
    assert "note" in env["data"]


async def test_dispatch_parses_string_error_shape(toolkit: IBMiToolkit) -> None:
    # Alternate server shape: error is a STRING with the code in errorCode.
    # Must surface the real code + message, never ENVELOPE_MISSING_OK.
    toolkit.session = FakeMCPSession(
        [
            _FakeResult(
                structured={
                    "success": False,
                    "error": "SQL0204: object not found in QIWS",
                    "errorCode": "-32010",
                }
            )
        ]
    )
    env = await toolkit.run_sql("SELECT 1 FROM NOPE")
    assert env["ok"] is False
    assert env["error"]["code"] == "-32010"
    assert "SQL0204" in env["error"]["message"]
