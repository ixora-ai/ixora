"""Factory for creating Agno Toolkit instances from MCP toolset definitions.

Each toolset in ``tools/toolsets.json`` becomes a :class:`~agno.tools.Toolkit`
with metadata-only :class:`~agno.tools.function.Function` entries.  These
provide tool descriptions and parameter schemas for AgentOS Studio's
``/registry`` endpoint.  Actual tool execution goes through
:class:`~agno.tools.mcp.MCPTools` connections rehydrated by
:class:`~registry.IxoraRegistry`.
"""

from __future__ import annotations

from typing import Any

from agno.tools import Toolkit
from agno.tools.function import Function


def _build_parameters(param_defs: list[dict[str, Any]]) -> dict[str, Any]:
    """Convert YAML parameter definitions to JSON Schema."""
    type_map = {
        "integer": "integer",
        "int": "integer",
        "number": "number",
        "float": "number",
        "boolean": "boolean",
        "bool": "boolean",
        "string": "string",
        "str": "string",
    }
    properties: dict[str, Any] = {}
    required: list[str] = []
    for p in param_defs:
        pname = p.get("name", "")
        if not pname:
            continue
        prop: dict[str, Any] = {
            "type": type_map.get(str(p.get("type", "string")), "string"),
        }
        if "description" in p:
            prop["description"] = p["description"]
        if "default" in p:
            prop["default"] = p["default"]
        else:
            required.append(pname)
        properties[pname] = prop

    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def create_toolset_toolkit(name: str, toolset_data: dict[str, Any]) -> Toolkit:
    """Build a :class:`Toolkit` from a single toolset entry.

    Args:
        name: Toolset key (e.g. ``"performance"``).
        toolset_data: Dict with ``tools`` list, optional ``tool_metadata``,
            and optional ``title``/``description`` fields.
    """
    tool_names: list[str] = toolset_data["tools"]
    tool_metadata: dict[str, dict[str, Any]] = toolset_data.get("tool_metadata", {})
    functions: list[Function] = []
    for tool_name in tool_names:
        meta = tool_metadata.get(tool_name, {})
        description = meta.get("description", f"IBM i MCP tool: {tool_name}")
        params = meta.get("parameters")
        parameters = (
            _build_parameters(params)
            if params
            else {"type": "object", "properties": {}}
        )
        f = Function(
            name=tool_name,
            description=description,
            parameters=parameters,
            entrypoint=None,
        )
        functions.append(f)

    # Build with auto_register=False — these metadata-only Functions have
    # no entrypoint, so the normal registration path would skip them.
    tk = Toolkit(
        name=name,
        instructions=toolset_data.get("description", ""),
        auto_register=False,
    )
    for f in functions:
        tk.functions[f.name] = f
    return tk
