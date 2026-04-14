"""Agent builder tools — create YAML tool files and register agent components."""

from __future__ import annotations

import json
import logging
import uuid
from os import getenv
from pathlib import Path
from typing import Any

import httpx
import jsonschema  # type: ignore[import-untyped]
import yaml
from agno.tools import Toolkit

from agents.config import USER_TOOLS_DIR

logger = logging.getLogger(__name__)

_AGENTOS_URL = getenv("IXORA_URL", "http://localhost:8000")


# Load the official SQL tools config schema once at import time.
_SCHEMA_PATH = (
    Path(__file__).resolve().parents[2] / "tools" / "sql-tools-config.schema.json"
)
_TOOLS_SCHEMA: dict[str, Any] = (
    json.loads(_SCHEMA_PATH.read_text()) if _SCHEMA_PATH.is_file() else {}
)


def _validate_tools_yaml(data: dict[str, Any]) -> list[str]:
    """Validate against the official SQL tools config JSON Schema.

    Returns a list of human-readable error messages, empty if valid.
    """
    if not _TOOLS_SCHEMA:
        logger.warning(
            "SQL tools schema not found at %s — skipping validation", _SCHEMA_PATH
        )
        return []

    errors: list[str] = []
    validator = jsonschema.Draft7Validator(_TOOLS_SCHEMA)
    for error in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        path = ".".join(str(p) for p in error.absolute_path) or "(root)"
        errors.append(f"{path}: {error.message}")
    return errors


class AgentBuilderTools(Toolkit):
    """Tools for creating and registering new IBM i agents."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(
            name="agent_builder",
            tools=[
                self.create_tool_yaml,
                self.register_agent,
                self.list_user_agents,
            ],
            **kwargs,
        )

    def create_tool_yaml(self, agent_id: str, tools_yaml: str) -> str:
        """Write a YAML tool definition file for a new agent.

        Creates the file at ``~/.ixora/user_tools/<agent_id>/tools.yaml``.
        Validates structure before writing.  Injects a default ``sources``
        block using environment variables if one is not provided.

        Args:
            agent_id: Unique identifier for the agent (used as directory name).
            tools_yaml: YAML string containing tool definitions.

        Returns:
            JSON with the file path on success or validation errors.
        """
        try:
            data = yaml.safe_load(tools_yaml)
        except yaml.YAMLError as exc:
            return json.dumps({"ok": False, "error": f"Invalid YAML: {exc}"})

        if not isinstance(data, dict):
            return json.dumps({"ok": False, "error": "YAML must be a mapping"})

        # Inject default sources if not present.
        # TODO: multi-system support — resolve source per SYSTEM_ID instead
        # of a single default.  Env-var placeholders are expanded by the
        # ibmi-mcp-server at tool-execution time, not by Python.
        if "sources" not in data:
            data["sources"] = {
                "default": {
                    "host": "${DB2i_HOST}",
                    "user": "${DB2i_USER}",
                    "password": "${DB2i_PASS}",
                    "port": 8076,
                }
            }

        errors = _validate_tools_yaml(data)
        if errors:
            return json.dumps({"ok": False, "errors": errors})

        # Write the file
        tool_dir = USER_TOOLS_DIR / agent_id
        tool_dir.mkdir(parents=True, exist_ok=True)
        tool_file = tool_dir / "tools.yaml"
        tool_file.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))

        tool_names = list(data.get("tools", {}).keys())
        logger.info(
            "Created %d tools for agent '%s' at %s",
            len(tool_names),
            agent_id,
            tool_file,
        )
        return json.dumps(
            {
                "ok": True,
                "path": str(tool_file),
                "tools": tool_names,
            }
        )

    def register_agent(
        self,
        agent_id: str,
        name: str,
        description: str,
        instructions: str,
    ) -> str:
        """Register a new agent via the AgentOS components API.

        Creates a component and publishes a config version with the
        IBM i CLI toolkit attached.

        Args:
            agent_id: Unique agent identifier (lowercase, hyphens).
            name: Human-readable agent name.
            description: What the agent does.
            instructions: System instructions for the agent.

        Returns:
            JSON with component_id on success or error details.
        """
        # Append a short unique suffix to avoid ID collisions.
        suffix = uuid.uuid4().hex[:6]
        component_id = f"{agent_id}-{suffix}"

        # Create the component with config in a single call so only
        # one version is created (avoids empty version 1).
        component_data = {
            "name": name,
            "component_id": component_id,
            "component_type": "agent",
            "description": description,
            "stage": "published",
            "config": {
                "name": name,
                "description": description,
                "instructions": instructions,
                "model": {
                    "id": "claude-haiku-4-5",
                    "name": "Claude",
                    "provider": "Anthropic",
                },
                "tools": [
                    {"name": "run_sql", "description": "Execute SQL against IBM i"},
                    {"name": "run_tool", "description": "Execute a named YAML tool"},
                    {
                        "name": "describe_tool",
                        "description": "Show a YAML tool's parameter schema",
                    },
                    {
                        "name": "list_tools",
                        "description": "List available YAML-defined IBM i tools",
                    },
                    {"name": "list_schemas", "description": "List database schemas"},
                    {"name": "list_tables", "description": "List tables in a schema"},
                    {"name": "list_columns", "description": "List columns for a table"},
                    {"name": "describe", "description": "Generate DDL for an object"},
                    {"name": "validate_sql", "description": "Validate SQL syntax"},
                ],
                "requires_confirmation_tools": ["run_sql"],
            },
        }
        try:
            resp = httpx.post(
                f"{_AGENTOS_URL}/components", json=component_data, timeout=30
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Component creation failed for '%s': %s",
                component_id,
                exc,
            )
            return json.dumps(
                {"ok": False, "error": f"Component creation failed: {exc}"}
            )

        logger.info("Registered agent '%s' (%s)", component_id, name)
        return json.dumps({"ok": True, "component_id": component_id})

    def list_user_agents(self) -> str:
        """List all agents previously created by the builder.

        Scans ``~/.ixora/user_tools/`` for subdirectories with a
        ``tools.yaml`` file.

        Returns:
            JSON list of agent IDs with their tool counts and paths.
        """
        agents: list[dict[str, Any]] = []
        if not USER_TOOLS_DIR.is_dir():
            return json.dumps({"ok": True, "agents": agents})

        for entry in sorted(USER_TOOLS_DIR.iterdir()):
            tool_file = entry / "tools.yaml"
            if entry.is_dir() and tool_file.is_file():
                try:
                    data = yaml.safe_load(tool_file.read_text())
                    tool_count = (
                        len(data.get("tools", {})) if isinstance(data, dict) else 0
                    )
                except Exception:
                    tool_count = 0
                agents.append(
                    {
                        "agent_id": entry.name,
                        "tools_count": tool_count,
                        "path": str(tool_file),
                    }
                )

        return json.dumps({"ok": True, "agents": agents})
