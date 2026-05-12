"""ToolBuilderTools — create / read / update / delete SQL tool YAML files.

Manages the per-id ``tools.yaml`` files under ``~/.ixora/user_tools/<id>/``
that the ``ibmi`` CLI (and the MCP server) discover as YAML-defined tools.
A focused subset of :class:`AgentBuilderTools`: just the four tool-file CRUD
methods, without the agent-registration machinery the parent also carries
(the parent builds *agents*; this builds *tools*).
"""

from __future__ import annotations

import json
from typing import Any

import yaml
from agno.tools import Toolkit

from agents.config import USER_TOOLS_DIR
from agents.tools.builder import AgentBuilderTools, _validate_tools_yaml


class ToolBuilderTools(AgentBuilderTools):
    """Create, read, update, and delete SQL tool YAML files.

    Tool surface:

    - ``get_tool_yaml_schema`` — the live schema reference for authoring a
      tool YAML document (inherited from :class:`AgentBuilderTools`)
    - ``create_tool_yaml`` — write (replace) ``~/.ixora/user_tools/<id>/tools.yaml``
      after validating it (inherited)
    - ``read_tool_yaml`` — return the current document and its tool names
    - ``delete_tool_yaml`` — remove one tool entry, or the whole file

    "Update" is just ``create_tool_yaml`` again with the merged document —
    it replaces the file wholesale, so read first when editing in place.

    The parent's agent-registration tools (``register_agent``, ``update_agent``,
    ``list_available_databases``, ...) are intentionally not registered here:
    the constructor calls :meth:`Toolkit.__init__` directly (rather than
    ``super().__init__``, which hardcodes the larger list) so only the four
    tool-file methods are exposed.
    """

    def __init__(self, **kwargs: Any) -> None:
        Toolkit.__init__(
            self,
            name="tool_builder",
            tools=[
                self.get_tool_yaml_schema,
                self.read_tool_yaml,
                self.create_tool_yaml,
                self.delete_tool_yaml,
            ],
            **kwargs,
        )

    def read_tool_yaml(self, agent_id: str) -> str:
        """Return the current tool definitions stored under an id.

        Reads ``~/.ixora/user_tools/<agent_id>/tools.yaml``. A missing
        file is not an error — it means nothing has been written under
        that id yet. Call this before ``create_tool_yaml`` when editing
        in place: read the current document, merge your change, then
        write the merged document back (``create_tool_yaml`` replaces the
        whole file).

        Args:
            agent_id: The directory name under ``~/.ixora/user_tools/`` —
                the same id passed to ``create_tool_yaml``.

        Returns:
            JSON ``{"ok": true, "path": str, "yaml": str, "tools": [...]}``
            with the raw YAML text and the list of tool names; or
            ``{"ok": true, "tools": [], "path": str}`` when no file
            exists; or ``{"ok": false, "error": str}`` when the file
            contains invalid YAML.
        """
        tool_file = USER_TOOLS_DIR / agent_id / "tools.yaml"
        if not tool_file.is_file():
            return json.dumps({"ok": True, "tools": [], "path": str(tool_file)})
        text = tool_file.read_text()
        try:
            data = yaml.safe_load(text) or {}
        except yaml.YAMLError as exc:
            return json.dumps(
                {"ok": False, "error": f"Invalid YAML at {tool_file}: {exc}"}
            )
        tools_section = data.get("tools") if isinstance(data, dict) else None
        tool_names = list(tools_section) if isinstance(tools_section, dict) else []
        return json.dumps(
            {
                "ok": True,
                "path": str(tool_file),
                "yaml": text,
                "tools": tool_names,
            }
        )

    def delete_tool_yaml(self, agent_id: str, tool_name: str | None = None) -> str:
        """Delete a single tool entry, or the whole tools file.

        With ``tool_name``: remove that ``tools.<name>`` entry, re-validate
        the remaining document against the schema, and rewrite the file
        (deleting it entirely if no tools remain). Without ``tool_name``:
        delete the ``tools.yaml`` file (and its directory if empty).

        Args:
            agent_id: The directory name under ``~/.ixora/user_tools/`` —
                the same id passed to ``create_tool_yaml``.
            tool_name: Name of the single tool to remove. Omit to delete
                the entire file.

        Returns:
            JSON ``{"ok": true, ...}`` describing what was removed, or
            ``{"ok": false, "error": str}`` /
            ``{"ok": false, "errors": [...]}``.
        """
        tool_dir = USER_TOOLS_DIR / agent_id
        tool_file = tool_dir / "tools.yaml"
        if not tool_file.is_file():
            return json.dumps({"ok": False, "error": f"No tools file at {tool_file}"})

        if tool_name is None:
            tool_file.unlink()
            try:
                tool_dir.rmdir()
            except OSError:
                pass  # directory not empty — leave it
            return json.dumps({"ok": True, "deleted": "file", "path": str(tool_file)})

        try:
            data = yaml.safe_load(tool_file.read_text()) or {}
        except yaml.YAMLError as exc:
            return json.dumps(
                {"ok": False, "error": f"Invalid YAML at {tool_file}: {exc}"}
            )
        tools_section = data.get("tools") if isinstance(data, dict) else None
        if not isinstance(tools_section, dict) or tool_name not in tools_section:
            known = sorted(tools_section) if isinstance(tools_section, dict) else []
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Tool '{tool_name}' not found in {tool_file}. "
                        f"Known tools: {known}"
                    ),
                }
            )

        del tools_section[tool_name]
        if not tools_section:
            tool_file.unlink()
            try:
                tool_dir.rmdir()
            except OSError:
                pass
            return json.dumps(
                {
                    "ok": True,
                    "deleted": tool_name,
                    "remaining": [],
                    "note": "file removed (no tools left)",
                }
            )

        errors = _validate_tools_yaml(data)
        if errors:
            return json.dumps({"ok": False, "errors": errors})
        tool_file.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))
        return json.dumps(
            {"ok": True, "deleted": tool_name, "remaining": list(tools_section)}
        )
