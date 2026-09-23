"""Read the IBM i as one of your own connections: ``POST /connections/{ref}/explore``.

One toolkit operation (schemas, tables, columns, related objects, DDL, a parse,
a statement, SQL services, or a manifest's SQL tool) runs outside any agent run
as a stored connection of the caller's: its user profile, JDBC options
(``access`` at most ``read call``), and library list, on a pool of its own. SQL
the caller supplies passes
:func:`~agents.tools.ibmi.preflight.require_explore_sql`. The read-only rule
guards a building assistant against its own mistakes; it is not a boundary
against the connection's owner.

Checks that need no connection run first, so a request refused on its own
terms reveals nothing. A request that reaches the connection reveals its
password once (vault audit purpose ``explore``). Every request writes one
``ibmi.explore`` log line, never with statement text or parameter values.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel, StringConstraints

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
from app.manifest.schema import ManifestError, ManifestTools
from auth.principals import Principal
from config import settings
from connections.service import ConnectionTarget, get_connections_service

logger = logging.getLogger(__name__)

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)
]
Pattern = Annotated[str, StringConstraints(max_length=128)]
Statement = Annotated[str, StringConstraints(min_length=1, max_length=MAX_SQL_LENGTH)]
Limit = Annotated[int, Field(ge=1)]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SchemasOp(_Op):
    op: Literal["schemas"]
    filter: Pattern = ""


class TablesOp(_Op):
    op: Literal["tables"]
    schema_name: Name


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
    # The manifest's ``tools`` block and its ``tools.ibmi_files`` texts, keyed as
    # the manifest names them: what ``ixora agents apply`` would send.
    tools: ManifestTools
    files: dict[str, str] = {}
    limit: Limit = 100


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
            f"Tool '{op.tool}' changes data (security.readOnly: false) and "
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
            return await toolkit.list_tables(op.schema_name)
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


async def explore(principal: Principal, ref: str, op: ExploreOp) -> Envelope:
    """Run ``op`` as ``principal``'s own connection ``ref``, read-only.

    Refusals about the request or the connection raise (``ApiError``, or the
    connections service's errors, which the route maps); everything decided
    about a statement is an Envelope.
    """
    target: ConnectionTarget | None = None
    env: Envelope | None = None
    failure: str | None = None
    try:
        canonical = ""
        if isinstance(op, DescribeOp):
            env = _unqualified_describe(op)
        elif isinstance(op, ToolOp):
            canonical, spec = await asyncio.to_thread(_tool, op)
            env = _refused_tool(op, spec)
        if env is not None:
            return env

        target = await asyncio.to_thread(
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
        meta = (env.get("meta") or {}) if env is not None else {}
        logger.info(
            "ibmi.explore",
            extra={
                "principal": principal.name,
                "ref": ref,
                "connection_id": str(target.connection_id) if target else None,
                "op": op.op,
                "tool": getattr(op, "tool", None),
                "ok": env is not None and env.ok,
                "outcome": env.error_code if env is not None else failure,
                "rows": meta.get("rows"),
                "elapsed_ms": (env.elapsed_ms or None) if env is not None else None,
            },
        )
