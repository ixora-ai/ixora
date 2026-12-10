"""Read a database as one of your own connections: ``POST /connections/{ref}/explore``.

A Toolbox connection is explored by :mod:`connections.explore_toolbox`; the
rest of this page is about an IBM i connection.

One toolkit operation (schemas, tables, columns, related objects, DDL, a parse,
a statement, SQL services, or a manifest's SQL tool) runs outside any agent run
as a stored connection of the caller's: its user profile, JDBC options
(``access`` at most ``read call``), and library list, on a pool of its own. SQL
the caller supplies passes
:func:`~agents.tools.ibmi.preflight.require_explore_sql`. The read-only rule
guards a building assistant against its own mistakes; it is not a boundary
against the connection's owner.

A person has at most :data:`EXPLORE_REQUESTS_PER_PERSON` requests open at once,
each until its response has been read (:class:`ExploreResponseHold`). Checks
that need no connection run first, so a request refused on its own terms
reveals nothing. A request that reaches the connection reveals its
password once (vault audit purpose ``explore``). Every request writes one
``ibmi.explore`` log line, never with statement text or parameter values.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Annotated, Any, Literal, TypeVar
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agents.tools.ibmi import IBMiToolkit
from agents.tools.ibmi.backends.mapepire import ExploreBackend, is_write_tool
from agents.tools.ibmi.envelope import (
    PREFLIGHT_INVALID_INPUT,
    PREFLIGHT_READ_ONLY_VIOLATION,
    Envelope,
    PreflightError,
)
from agents.tools.ibmi.preflight import MAX_SQL_LENGTH, split_object_name
from agents.tools.ibmi_studio_shared import _canonicalize_tools_dict
from app.errors import ApiError
from app.manifest.bundle import resolve_tools
from app.manifest.schema import (
    MAX_BUNDLE_FILES,
    ManifestError,
    ManifestTools,
    within_json_bytes,
    within_limits,
)
from auth.principals import Principal
from config import settings
from connections.service import Connection, ConnectionTarget, get_connections_service

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# Explore requests one person (a principal id, which their service accounts
# share) may have open at once. A response can be about 32 MiB, and uvicorn has
# no write timeout, so a response nobody reads would stay in the server until
# its client hangs up: a request keeps its place until then. 4 lets a building
# assistant explore two connections side by side, two jobs each (EXPLORE_POOL).
EXPLORE_REQUESTS_PER_PERSON = 4
_open: Counter[UUID] = Counter()  # open requests, by principal id; event loop only
# The threads explore's blocking steps run on: its own, so slow explore calls
# never take asyncio's default executor, which agents' Toolbox calls use for
# their lease and call steps. A request past them waits for one.
EXPLORE_THREADS = 8
_threads = ThreadPoolExecutor(EXPLORE_THREADS, thread_name_prefix="explore")
# Where ExploreResponseHold collects the places to give back (scope["state"]).
_RELEASES = "ixora_explore_releases"

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
Pattern = Annotated[str, StringConstraints(max_length=128)]
Statement = Annotated[str, StringConstraints(min_length=1, max_length=MAX_SQL_LENGTH)]
Limit = Annotated[int, Field(ge=1)]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _within_limits(cls, data: Any) -> Any:
        return within_limits(cls, data)


class SchemasOp(_Op):
    op: Literal["schemas"]
    filter: Pattern = ""


class TablesOp(_Op):
    op: Literal["tables"]
    # Required on an ibmi connection; SQLite has no schema.
    schema_name: Name | None = None


class ColumnsOp(_Op):
    op: Literal["columns"]
    schema_name: Name
    table_name: Name


class RelatedOp(_Op):
    op: Literal["related"]
    schema_name: Name
    table_name: Name
    object_type: str = ""


class DescribeOp(_Op):
    op: Literal["describe"]
    object_name: Name
    object_type: str = "TABLE"


class ValidateOp(_Op):
    op: Literal["validate"]
    statement: Statement


class SqlOp(_Op):
    op: Literal["sql"]
    statement: Statement
    limit: Limit = 100


class ServicesOp(_Op):
    op: Literal["services"]
    filter: Pattern = ""


class ToolOp(_Op):
    op: Literal["tool"]
    tool: Name
    parameters: dict[str, Any] = {}
    # An IBM i tool: the manifest's ``tools`` block and its ``tools.ibmi_files``
    # texts, keyed as the manifest names them: what ``ixora agents apply``
    # would send.
    tools: ManifestTools | None = None
    files: dict[str, str] = Field(default={}, max_length=MAX_BUNDLE_FILES)
    # A Toolbox tool (ixora/v3): its document as the manifest writes it, and
    # the type of the source it names.
    definition: dict[str, Any] | None = None
    source_type: Name | None = None
    limit: Limit = 100

    @field_validator("parameters", "definition", mode="before")
    @classmethod
    def _small_parameters(cls, value: Any, info: ValidationInfo) -> Any:
        return within_json_bytes(value, str(info.field_name))

    @model_validator(mode="after")
    def _one_kind(self) -> ToolOp:
        if (self.tools is None) == (self.definition is None):
            raise ValueError("send either tools (an IBM i tool) or definition")
        if (self.definition is None) != (self.source_type is None):
            raise ValueError("definition and source_type go together")
        return self


ExploreOp = (
    SchemasOp
    | TablesOp
    | ColumnsOp
    | RelatedOp
    | DescribeOp
    | ValidateOp
    | SqlOp
    | ServicesOp
    | ToolOp
)


class ExploreRequest(RootModel[Annotated[ExploreOp, Field(discriminator="op")]]):
    """One exploration operation."""


def _tool(op: ToolOp) -> tuple[str, dict[str, Any]]:
    """``(canonical YAML of the one tool, its spec)``, resolved as apply resolves
    the manifest's tools; refused with apply's words."""
    assert op.tools is not None
    try:
        tools = resolve_tools(op.tools, op.files)
    except ManifestError as exc:
        raise ApiError(400, "manifest_invalid", exc.detail) from exc
    spec = tools.get(op.tool)
    if spec is None:
        defined = f": {', '.join(tools)}" if tools else " no tools"
        raise ApiError(
            422,
            "unknown_tool",
            f"Tool '{op.tool}' is not in this manifest; it defines{defined}",
        )
    if not spec.get("statement"):
        raise ApiError(400, "manifest_invalid", f"tools: {op.tool!r} has no statement.")
    canonical, errors = _canonicalize_tools_dict({"tools": {op.tool: spec}})
    if canonical is None:
        raise ApiError(400, "manifest_invalid", "; ".join(errors))
    return canonical, spec


def _refused_tool(op: ToolOp, spec: dict[str, Any]) -> Envelope | None:
    """What exploration refuses in a tool it has resolved: disabled or a write."""
    if spec.get("enabled") is False:
        return PreflightError(
            PREFLIGHT_INVALID_INPUT,
            f"Tool '{op.tool}' is disabled (enabled: false); the agent cannot call it.",
        ).to_envelope("run_tool")
    if is_write_tool(spec):
        return PreflightError(
            PREFLIGHT_READ_ONLY_VIOLATION,
            f"Tool '{op.tool}' changes data (confirm: true) and "
            "exploration is read-only. Its test is the verify run without "
            "--bypass-confirmations: the agent's run_write_tool pauses there for "
            "your approval.",
            {"tool": op.tool},
        ).to_envelope("run_tool")
    return None


def _unqualified_describe(op: DescribeOp) -> Envelope | None:
    split = split_object_name(op.object_name)
    if isinstance(split, PreflightError):
        return split.to_envelope("describe")
    if split[0] is None:
        return PreflightError(
            PREFLIGHT_INVALID_INPUT,
            "describe needs SCHEMA.OBJECT: an unqualified name is read from QSYS2, "
            "not from the connection's library list.",
        ).to_envelope("describe")
    return None


async def _run(toolkit: IBMiToolkit, op: ExploreOp, canonical: str) -> Envelope:
    match op:
        case SchemasOp():
            return await toolkit.list_schemas(op.filter)
        case TablesOp():
            return await toolkit.list_tables(op.schema_name or "")
        case ColumnsOp():
            return await toolkit.list_columns(op.schema_name, op.table_name)
        case RelatedOp():
            return await toolkit.list_related(
                op.schema_name, op.table_name, op.object_type
            )
        case DescribeOp():
            return await toolkit.describe(op.object_name, op.object_type)
        case ValidateOp():
            return await toolkit.validate_sql(op.statement)
        case SqlOp():
            return await toolkit.run_sql(op.statement)
        case ServicesOp():
            return await toolkit.discover_services(op.filter)
        case ToolOp():
            # The supplied, enabled spec is the agent's own tool: find_yaml_tool
            # finds it before any repo tool of the same name.
            agent = SimpleNamespace(dependencies={"ibmi_tools": canonical})
            return await toolkit.run_tool(op.tool, op.parameters, agent=agent)


async def _in_thread(func: Callable[..., _T], *args: Any) -> _T:
    """``func(*args)`` on an explore thread, in this context (as
    ``asyncio.to_thread`` runs it on the default executor)."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _threads, functools.partial(context.run, func, *args)
    )


def _hold(principal: Principal) -> Callable[[], None]:
    """Take one of ``principal``'s places, or refuse (429); returns its release."""
    if _open[principal.id] >= EXPLORE_REQUESTS_PER_PERSON:
        raise ApiError(
            429,
            "rate_limited",
            f"You have {EXPLORE_REQUESTS_PER_PERSON} explore requests open, the "
            "most at once. Try again when one of them has been answered",
        )
    _open[principal.id] += 1
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            _open[principal.id] -= 1
            if not _open[principal.id]:
                del _open[principal.id]

    return release


def give_back_after_response(
    state: dict[str, Any] | None, release: Callable[[], None]
) -> None:
    """Run ``release`` once the request's response has been read, when
    :class:`ExploreResponseHold` serves it (``state`` is its scope state);
    otherwise now."""
    releases = (state or {}).get(_RELEASES)
    if releases is None:
        release()
    else:
        releases.append(release)


class ExploreResponseHold:
    """ASGI middleware outside agno's (``app/main.py``): an explore request, or
    a manifest diff, apply or bind that ran its checks
    (:func:`runtime.authority.take_check_place`), gives its place back once its
    response has been read, or its client has hung up.

    uvicorn waits for the client to read before it sends a message, not after.
    So a response sent whole would leave at once; sent apart, its empty last
    message waits until the client has read the body. Every HTTP request gets
    the list, whatever its path (inner middleware rewrites paths); only one
    that took a place has its last message sent apart.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        releases: list[Callable[[], None]] = []
        scope.setdefault("state", {})[_RELEASES] = releases

        async def send_last_apart(message: Message) -> None:
            if (
                releases
                and message["type"] == "http.response.body"
                and message.get("body")
                and not message.get("more_body")
            ):
                await send({**message, "more_body": True})
                message = {"type": "http.response.body", "body": b""}
            await send(message)

        try:
            await self.app(scope, receive, send_last_apart)
        finally:
            for release in releases:
                release()


async def explore(
    principal: Principal,
    ref: str,
    op: ExploreOp,
    state: dict[str, Any] | None = None,
) -> Envelope:
    """Run ``op`` as ``principal``'s own connection ``ref``, read-only.

    Refusals about the request or the connection raise (``ApiError``, or the
    connections service's errors, which the route maps); everything decided
    about a statement is an Envelope. ``state`` is the request's scope state:
    when :class:`ExploreResponseHold` serves it, the request keeps its place
    until the response has been read; otherwise until this returns.
    """
    target: ConnectionTarget | None = None
    connection: Connection | None = None
    env: Envelope | None = None
    failure: str | None = None
    release: Callable[[], None] | None = None
    try:
        release = _hold(principal)
        canonical = ""
        if isinstance(op, DescribeOp):
            env = _unqualified_describe(op)
        elif isinstance(op, ToolOp) and op.tools is not None:
            canonical, spec = await _in_thread(_tool, op)
            env = _refused_tool(op, spec)
        if env is not None:
            return env

        connection = await _in_thread(
            get_connections_service().explore_connection, principal, ref
        )
        if connection.type != "ibmi":
            from connections import explore_toolbox

            env = await _in_thread(explore_toolbox.run, principal, connection, op)
            return env
        if isinstance(op, TablesOp) and op.schema_name is None:
            env = PreflightError(
                PREFLIGHT_INVALID_INPUT, "tables needs a schema on an ibmi connection"
            ).to_envelope("list_tables")
            return env
        if isinstance(op, ToolOp) and op.tools is None:
            raise ApiError(
                400,
                "source_type_mismatch",
                f"Tool '{op.tool}' runs on a {op.source_type} source; "
                f"connection {connection.name} is ibmi",
            )

        target = await _in_thread(
            get_connections_service().explore_target, principal, ref
        )
        backend = ExploreBackend(
            target,
            request_timeout=float(settings.tools.ibmi_tool_timeout_seconds),
            max_rows=min(op.limit, int(settings.tools.ibmi_max_rows))
            if isinstance(op, SqlOp | ToolOp)
            else None,
        )
        env = backend.stamp(await _run(IBMiToolkit(backend=backend), op, canonical))
        return env
    except Exception as exc:
        failure = getattr(exc, "error_id", None) or type(exc).__name__
        raise
    finally:
        if release is not None:
            releases = (state or {}).get(_RELEASES)
            if releases is None:
                release()
            else:
                releases.append(release)
        meta = (env.get("meta") or {}) if env is not None else {}
        logger.info(
            "ibmi.explore",
            extra={
                "principal": principal.name,
                "ref": ref,
                "connection_id": (
                    str(target.connection_id)
                    if target
                    else str(connection.id)
                    if connection is not None
                    else None
                ),
                "op": op.op,
                "tool": getattr(op, "tool", None),
                "ok": env is not None and env.ok,
                "outcome": env.error_code if env is not None else failure,
                "rows": meta.get("rows"),
                "elapsed_ms": (env.elapsed_ms or None) if env is not None else None,
            },
        )
