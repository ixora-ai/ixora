"""Local tool discovery — answers list/describe from ``toolsets.json``.

Everything here reads the compiled ``tools/toolsets.json`` (plus a run's own
``ibmi_extra_inventory``) and returns an :class:`Envelope` or a schema dict.
**None of it touches the MCP server** — discovery is the cheap, offline half
of progressive disclosure (``list_tools`` → ``describe_tool`` → ``run_tool``);
only the final ``run_tool`` hop hits the wire.

Each function takes the resolved :class:`~agents.tools.ibmi.scope.Scope` so the
visible surface always matches what ``run_tool`` would accept for that run.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import yaml

from agents.utils.tools import (
    ToolInventoryEntry,
    get_toolset_raw,
    get_toolsets_inventory,
    get_toolsets_metadata,
    list_toolsets,
)

from .envelope import (
    PREFLIGHT_AMBIGUOUS_DISCOVERY,
    PREFLIGHT_FILE_NOT_FOUND,
    PREFLIGHT_INVALID_YAML,
    PREFLIGHT_NO_DISCOVERY_SOURCE,
    PREFLIGHT_UNKNOWN_TOOLSET,
    Envelope,
    PreflightError,
    _python_success_envelope,
    elapsed_ms_since,
)
from .preflight import require_workspace_path
from .scope import Scope


def _iter_tool_metadata(scope: Scope) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(toolset_name, tool_metadata)`` for each toolset in scope's search space."""
    for toolset in scope.search_space(list_toolsets()):
        try:
            raw = get_toolset_raw(toolset)
        except KeyError:
            continue
        tool_metadata = raw.get("tool_metadata", {})
        if isinstance(tool_metadata, dict):
            yield toolset, tool_metadata


def read_only_hint(tool_name: str, scope: Scope) -> bool | None:
    """The target tool's ``readOnlyHint`` from ``toolsets.json``.

    ``None`` when the tool is unknown or carries no hint. ``run_tool`` uses
    this to refuse write-capable tools, which have no confirmation gate on the
    generic run_tool path.
    """
    for _toolset, tool_metadata in _iter_tool_metadata(scope):
        meta = tool_metadata.get(tool_name)
        if isinstance(meta, dict):
            return meta.get("readOnlyHint")
    return None


def describe_tool_schema(
    tool_name: str, scope: Scope
) -> dict[str, Any] | PreflightError:
    """The local schema for ``tool_name`` — ``{name, description, parameters,
    toolsets, read_only?}`` — or a :class:`PreflightError` if not in scope.

    Reads ``toolsets.json`` and the run's ``ibmi_extra_inventory``; never the
    MCP server. The raw SQL ``statement`` is intentionally not surfaced — the
    describe→run gate keys off the tool name, not its SQL.
    """
    meta: dict[str, Any] | None = None
    found_in: list[str] = []
    for toolset, tool_metadata in _iter_tool_metadata(scope):
        candidate = tool_metadata.get(tool_name)
        if isinstance(candidate, dict):
            meta = candidate
            found_in.append(toolset)

    if meta is None:
        for entry in scope.inventory:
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
        )

    schema: dict[str, Any] = {
        "name": tool_name,
        "description": meta.get("description", ""),
        "parameters": meta.get("parameters", []),
        "toolsets": found_in,
    }
    if "readOnlyHint" in meta:
        schema["read_only"] = meta["readOnlyHint"]
    return schema


def list_tools_envelope(
    tool_path: str | None,
    toolsets: list[str] | None,
    scope: Scope,
    *,
    start: float,
) -> Envelope:
    """Build the ``list_tools`` Envelope.

    ``tool_path`` and ``toolsets`` are mutually exclusive explicit sources;
    when neither is given the resolved ``scope`` decides: curated toolsets (+
    the run's own extras), else an extras-only inventory, else — for an
    unrestricted agent — every toolset, else ``PREFLIGHT_NO_DISCOVERY_SOURCE``.
    """
    if tool_path and toolsets:
        return PreflightError(
            code=PREFLIGHT_AMBIGUOUS_DISCOVERY,
            message="Provide tool_path or toolsets, not both.",
            details={"tool_path": tool_path, "toolsets": list(toolsets)},
        ).to_envelope("list_tools", elapsed_ms=elapsed_ms_since(start))

    if tool_path:
        return _list_from_file(tool_path, start=start)
    if toolsets is not None:
        return _list_from_scope(list(toolsets), start=start)

    if scope.toolsets:
        # Mixed scope (curated toolsets + the agent's own YAML tools): list both.
        return _list_from_scope(
            list(scope.toolsets), start=start, extra_inventory=scope.inventory
        )
    if scope.inventory:
        inventory = sorted(
            (dict(entry) for entry in scope.inventory),
            key=lambda t: str(t.get("name", "")),
        )
        return _python_success_envelope(
            "list_tools",
            data={"source": "extras", "tools": inventory},
            rows=len(inventory),
            elapsed_ms=elapsed_ms_since(start),
        )
    if not scope.scoped:
        # Unrestricted agent: enumerate every toolset so discovery matches
        # what run_tool will actually accept.
        return _list_from_scope(list(list_toolsets()), start=start)

    return PreflightError(
        code=PREFLIGHT_NO_DISCOVERY_SOURCE,
        message="list_tools requires tool_path or toolsets (or an instance-level scope).",
    ).to_envelope("list_tools", elapsed_ms=elapsed_ms_since(start))


def list_toolsets_envelope(scope: Scope, *, start: float) -> Envelope:
    """Build the ``list_toolsets`` Envelope — curated toolset names + metadata."""
    toolsets = scope.toolsets
    if not toolsets and not scope.scoped:
        # Unrestricted agent: surface every available toolset.
        toolsets = tuple(list_toolsets())
    if not toolsets:
        return PreflightError(
            code=PREFLIGHT_NO_DISCOVERY_SOURCE,
            message="No toolsets in scope.",
        ).to_envelope("list_toolsets", elapsed_ms=elapsed_ms_since(start))

    try:
        metadata = get_toolsets_metadata(*toolsets)
    except KeyError as exc:
        return _unknown_toolset(exc, toolsets, "list_toolsets", start)

    return _python_success_envelope(
        "list_toolsets",
        data={"source": "scope", "toolsets": metadata},
        rows=len(metadata),
        elapsed_ms=elapsed_ms_since(start),
    )


# --- private builders ----------------------------------------------------


def _list_from_file(tool_path: str, *, start: float) -> Envelope:
    """Inspect a single YAML tool file inside the workspace."""
    target = Path(tool_path).resolve()

    def _fail(err: PreflightError) -> Envelope:
        return err.to_envelope("list_tools", elapsed_ms=elapsed_ms_since(start))

    path_err = require_workspace_path(target, Path.cwd().resolve())
    if path_err is not None:
        return _fail(path_err)
    if not target.is_file():
        return _fail(
            PreflightError(
                code=PREFLIGHT_FILE_NOT_FOUND, message=f"File not found: {tool_path}"
            )
        )

    try:
        with target.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except yaml.YAMLError as exc:
        return _fail(
            PreflightError(
                code=PREFLIGHT_INVALID_YAML,
                message=f"Invalid YAML: {exc}",
                details={"file": str(target)},
            )
        )

    tools_section = data.get("tools") or {}
    if not isinstance(tools_section, dict):
        return _fail(
            PreflightError(
                code=PREFLIGHT_INVALID_YAML,
                message="tools section must be a mapping",
                details={"file": str(target)},
            )
        )

    inventory = [
        {
            "name": str(body.get("name", name)),
            "description": body.get("description", ""),
            "parameters": _param_names(body.get("parameters")),
        }
        for name, body in tools_section.items()
        if isinstance(body, dict)
    ]
    return _python_success_envelope(
        "list_tools",
        data={"source": "file", "file": str(target), "tools": inventory},
        rows=len(inventory),
        elapsed_ms=elapsed_ms_since(start),
    )


def _list_from_scope(
    toolsets: list[str],
    *,
    start: float,
    extra_inventory: tuple[dict[str, Any], ...] = (),
) -> Envelope:
    """Enumerate tools from named toolsets, merging in any per-run extras.

    Toolset tools win on a name clash, so an agent scoped with both curated
    toolsets and its own YAML tools sees all of them.
    """
    try:
        inventory = get_toolsets_inventory(*toolsets)
    except KeyError as exc:
        return _unknown_toolset(exc, toolsets, "list_tools", start)

    if extra_inventory:
        seen = {entry.get("name") for entry in inventory}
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
        elapsed_ms=elapsed_ms_since(start),
    )


def _param_names(params_obj: Any) -> list[str]:
    """Parameter names from a YAML tool body — dict keys or a bare list."""
    if isinstance(params_obj, dict):
        return list(params_obj.keys())
    if isinstance(params_obj, list):
        return [str(p) for p in params_obj]
    return []


def _unknown_toolset(
    exc: KeyError, requested: tuple[str, ...] | list[str], command: str, start: float
) -> Envelope:
    """The shared ``PREFLIGHT_UNKNOWN_TOOLSET`` envelope for a bad toolset name."""
    bad = exc.args[0] if exc.args else "?"
    return PreflightError(
        code=PREFLIGHT_UNKNOWN_TOOLSET,
        message=f"Unknown toolset: {bad!r}",
        details={"requested": list(requested), "available": sorted(list_toolsets())},
    ).to_envelope(command, elapsed_ms=elapsed_ms_since(start))
