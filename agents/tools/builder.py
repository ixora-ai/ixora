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


_YAML_TOOL_EXAMPLE = """
tools:
  my_tool:
    source: default
    description: "Clear description for AI agent consumption"
    statement: |
      SELECT col
      FROM SAMPLE.TABLE
      WHERE field = :name_param
      FETCH FIRST :limit ROWS ONLY
    parameters:
      - name: name_param
        type: string
        required: true
        description: "What this parameter filters"
      - name: limit
        type: integer
        default: 50
        min: 1
        max: 500
        description: "Maximum rows to return"
    security:
      readOnly: true
"""

_COMMON_YAML_MISTAKES: list[str] = [
    (
        "parameters is a LIST of objects, not a mapping. Each entry "
        "must have at least 'name' and 'type'."
    ),
    (
        "Use 'min'/'max' for numeric bounds — NOT 'minimum'/'maximum'. "
        "This schema uses the short form (unlike standard JSON Schema)."
    ),
    (
        "Use 'minLength'/'maxLength' for string/array bounds (those "
        "keep the camelCase long form — schema is inconsistent)."
    ),
    (
        "Parameter 'type' values are lowercase and limited to: "
        "string, boolean, integer, float, array. 'number' is NOT valid "
        "— use 'float' or 'integer'."
    ),
    (
        "Array-typed parameters require an 'itemType' field to declare "
        "the element type (e.g. itemType: string)."
    ),
    (
        "Default values must match the declared type — e.g. an integer "
        "default is a number literal, not a quoted string."
    ),
    (
        "Every tool needs a 'source' key — usually 'default' when using "
        "the injected sources block that create_tool_yaml adds."
    ),
    (
        "SQL placeholders in 'statement' use the :param_name syntax "
        "and must match parameter names declared in 'parameters'."
    ),
]


def _render_schema_props(
    props: dict[str, Any],
    required_list: list[str],
    *,
    skip_deprecated: bool,
) -> dict[str, str]:
    """Flatten a JSON-Schema ``properties`` block into a readable map.

    Each entry is ``key → "type (required?) — description"`` so the
    LLM can see the valid keys, their types, whether they're
    required, and what they do — without having to parse raw JSON
    Schema.
    """
    rendered: dict[str, str] = {}
    for key, meta in props.items():
        if not isinstance(meta, dict):
            continue
        description = str(meta.get("description", "")).strip()
        if skip_deprecated and "@deprecated" in description:
            continue

        enum_vals = meta.get("enum")
        if isinstance(enum_vals, list) and enum_vals:
            type_desc = "enum: " + " | ".join(str(v) for v in enum_vals)
        else:
            raw_type = meta.get("type")
            if isinstance(raw_type, list):
                type_desc = " | ".join(str(t) for t in raw_type)
            elif isinstance(raw_type, str):
                type_desc = raw_type
            else:
                type_desc = "any"

        required_flag = " (required)" if key in required_list else ""
        suffix = f" — {description}" if description else ""
        rendered[key] = f"{type_desc}{required_flag}{suffix}"
    return rendered


def _read_agent_yaml_scope(
    agent_id: str,
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """Read an agent's YAML tool file and derive scope extras.

    Returns ``(extra_tools, extra_inventory, error_json)``. The first
    two are the builder's per-agent tool-name allowlist and rich
    per-tool metadata (description + parameter names) consumed by
    IBMiCLITools.list_tools's extras fallback. The third is a JSON
    error string suitable for returning from the caller's tool — or
    ``None`` on success.

    A missing YAML file is not an error: it means the agent is
    toolset-only (no custom SQL tools), and the caller should proceed
    with empty extras.
    """
    tool_file = USER_TOOLS_DIR / agent_id / "tools.yaml"
    if not tool_file.is_file():
        return [], [], None
    try:
        data = yaml.safe_load(tool_file.read_text()) or {}
    except yaml.YAMLError as exc:
        return (
            [],
            [],
            json.dumps({"ok": False, "error": f"Invalid YAML at {tool_file}: {exc}"}),
        )
    tools_section = data.get("tools") or {}
    extra_tools: list[str] = []
    extra_inventory: list[dict[str, Any]] = []
    if not isinstance(tools_section, dict):
        return extra_tools, extra_inventory, None
    for tname, body in tools_section.items():
        if not isinstance(body, dict):
            continue
        tool_name = str(body.get("name", tname))
        extra_tools.append(tool_name)
        params_obj = body.get("parameters") or []
        if isinstance(params_obj, list):
            param_names = [
                str(p.get("name", "") if isinstance(p, dict) else p)
                for p in params_obj
            ]
        elif isinstance(params_obj, dict):
            param_names = list(params_obj.keys())
        else:
            param_names = []
        extra_inventory.append(
            {
                "name": tool_name,
                "description": str(body.get("description", "")),
                "parameters": param_names,
            }
        )
    return extra_tools, extra_inventory, None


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
                self.get_tool_yaml_schema,
                self.create_tool_yaml,
                self.register_agent,
                self.update_agent_scope,
                self.list_user_agents,
                self.list_available_toolsets,
                self.list_available_databases,
            ],
            **kwargs,
        )

    def get_tool_yaml_schema(self) -> str:
        """Return a readable reference for authoring SQL tool YAML.

        Call this BEFORE generating YAML with ``create_tool_yaml`` so
        you write against the real, live schema
        (``tools/sql-tools-config.schema.json``) instead of guessing.
        The reference is derived on every call — if the schema ever
        adds a new parameter key or tool-level field, it shows up
        here automatically, no drift.

        Returns:
            JSON with four sections:

            - ``tool_fields``: per-tool keys under ``tools.<name>``
              (source, description, statement, parameters, security,
              ...) with type and required/optional flag.
            - ``parameter_fields``: valid keys on each entry under
              ``parameters:`` — e.g. ``name``, ``type``, ``min``,
              ``max``, ``enum``, ``pattern``.
            - ``security_fields``: valid keys under ``security:``.
            - ``example``: a concrete, validated YAML block to
              pattern-match against.
            - ``common_mistakes``: curated gotchas (e.g. ``min`` vs
              ``minimum``) that schema validation catches after the
              fact.
        """
        if not _TOOLS_SCHEMA:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"SQL tools schema not found at {_SCHEMA_PATH}"
                    ),
                }
            )

        try:
            root = _TOOLS_SCHEMA["definitions"][
                "IBM i MCP Server SQL Tools Configuration"
            ]
            tools_schema = root["properties"]["tools"]["additionalProperties"]
            tool_props = tools_schema["properties"]
            tool_required = tools_schema.get("required", [])

            param_item = tool_props["parameters"]["items"]
            param_props = param_item["properties"]
            param_required = param_item.get("required", [])

            security_props = tool_props["security"]["properties"]
        except (KeyError, TypeError) as exc:
            return json.dumps(
                {
                    "ok": False,
                    "error": f"Schema structure unexpected: {exc}",
                }
            )

        return json.dumps(
            {
                "ok": True,
                "tool_fields": _render_schema_props(
                    tool_props, tool_required, skip_deprecated=True
                ),
                "parameter_fields": _render_schema_props(
                    param_props, param_required, skip_deprecated=True
                ),
                "security_fields": _render_schema_props(
                    security_props, [], skip_deprecated=True
                ),
                "example": _YAML_TOOL_EXAMPLE.strip(),
                "common_mistakes": _COMMON_YAML_MISTAKES,
            },
            indent=2,
        )

    def list_available_databases(self) -> str:
        """List databases registered in Ixora's Agno Registry.

        Returns the canonical id + type of each database the
        registry exposes. The builder must pass one of these ids as
        ``db_id`` to ``register_agent`` so paused runs (confirmation
        flows) and session state persist correctly — without a db
        reference on the agent config, the ``/continue`` endpoint
        cannot look up paused runs on resume.

        Returns:
            JSON ``{"ok": true, "databases": [{"id": str,
            "type": str}, ...]}``.
        """
        from registry.databases import create_db_entries

        entries: list[dict[str, Any]] = []
        for db in create_db_entries():
            entries.append(
                {
                    "id": getattr(db, "id", None),
                    "type": type(db).__name__,
                }
            )
        return json.dumps({"ok": True, "databases": entries})

    def list_available_toolsets(self) -> str:
        """List curated IBM i toolsets available to register with a new agent.

        Returns the canonical toolset names (defined in
        ``tools/toolsets.json``) that ``register_agent`` accepts in its
        ``toolsets=[...]`` argument, along with how many tools each
        toolset contains. Call this in the builder flow before
        ``register_agent`` so the user can pick which curated toolsets
        the new agent is allowed to invoke.

        Returns:
            JSON ``{"ok": true, "toolsets": [{"name": str,
            "tool_count": int}, ...]}``.
        """
        from agents.utils.tools import get_toolsets, list_toolsets

        available = sorted(list_toolsets())
        entries: list[dict[str, Any]] = []
        for name in available:
            try:
                tool_names = sorted(get_toolsets(name))
            except KeyError:
                tool_names = []
            entries.append(
                {
                    "name": name,
                    "tool_count": len(tool_names),
                    "tools": tool_names,
                }
            )
        return json.dumps({"ok": True, "toolsets": entries})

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
        toolsets: list[str],
        db_id: str,
    ) -> str:
        """Register a new agent via the AgentOS components API.

        Creates a component and publishes a config version with the
        IBM i CLI toolkit attached. ``toolsets`` is the curated set
        of named toolsets the new agent is allowed to invoke via
        ``run_tool``/``describe_tool``. ``db_id`` is the id of the
        Ixora-registry database the agent should persist session
        state to (call ``list_available_databases`` to pick one) —
        required so paused runs survive the confirmation
        round-trip.

        Args:
            agent_id: Unique agent identifier (lowercase, hyphens).
            name: Human-readable agent name.
            description: What the agent does.
            instructions: System instructions for the agent.
            toolsets: Named toolsets the agent may use via
                ``run_tool`` — validated against
                :func:`agents.utils.tools.list_toolsets`.
            db_id: Ixora-registry database id. Call
                ``list_available_databases`` first to enumerate
                valid values.

        Returns:
            JSON with component_id on success or error details.
        """
        # Validate requested toolsets against the canonical registry.
        from agents.utils.tools import list_toolsets

        available = list_toolsets()
        unknown = [ts for ts in toolsets if ts not in available]
        if unknown:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Unknown toolsets: {unknown}. "
                        f"Available: {sorted(available)}"
                    ),
                }
            )

        # Validate db_id against the live registry entries — no
        # hard-coded strings, no drift from registry/databases.py.
        from registry.databases import create_db_entries

        available_db_ids = [
            getattr(db, "id", None) for db in create_db_entries()
        ]
        if db_id not in available_db_ids:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Unknown db_id: {db_id!r}. "
                        f"Available: {available_db_ids}. "
                        f"Call list_available_databases to enumerate."
                    ),
                }
            )

        # Extract the custom YAML tool names + metadata the builder
        # just authored. These extend the per-component allowlist
        # beyond the curated toolsets. Missing file is fine — means
        # the agent is toolset-only.
        extra_tools, extra_inventory, yaml_err = _read_agent_yaml_scope(agent_id)
        if yaml_err is not None:
            return yaml_err

        # Per-component scope. Lives in ``config.dependencies`` — Agno
        # deep-copies this fresh into ``run_context.dependencies`` on
        # every run (see resolve_run_options), so LLM mutations can't
        # leak across runs. IBMiCLITools._resolve_scope reads these
        # keys at call time.
        dependencies = {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": extra_tools,
            "ibmi_extra_inventory": extra_inventory,
        }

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
                # Wire the agent to the Ixora-registry database so
                # paused runs (human-in-the-loop confirmation flows)
                # persist session state and the /continue route can
                # find the run by ID on resume.
                "db": {"id": db_id},
                "dependencies": dependencies,
                # Tool dicts are plain {name, description}. Confirmation
                # flags (run_sql, run_cl) and the list→describe→run
                # pre_hook on run_tool are wired on the live Function
                # objects held by the shared ``IBMiCLITools()`` singleton
                # at Toolkit construction time. ``IxoraRegistry.rehydrate_function``
                # returns those live Functions verbatim for any tool
                # name present in ``_function_lookup``, so the flags
                # survive the DB round-trip without needing a config-
                # level mirror.
                "tools": [
                    {"name": "run_sql", "description": "Execute SQL against IBM i"},
                    {
                        "name": "run_cl",
                        "description": "Execute an IBM i CL command via QCMDEXC",
                    },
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

    def update_agent_scope(
        self,
        component_id: str,
        agent_id: str,
        toolsets: list[str],
    ) -> str:
        """Publish a new config version with an updated tool scope.

        Fetches the agent's current config, replaces
        ``config.dependencies`` with a refreshed scope (curated
        toolsets + re-read YAML extras), and POSTs a new config
        version via ``/components/{id}/configs`` with
        ``stage="published"``. Agno automatically promotes the new
        version to current on write, so the next run of the agent
        picks up the scope without any API restart.

        The tool dicts and instructions are left unchanged — this
        tool is surgical: scope only. To rewrite an agent's tools,
        first call ``create_tool_yaml`` to overwrite
        ``~/.ixora/user_tools/<agent_id>/tools.yaml``, then call
        this method with the new toolset selection.

        Args:
            component_id: Existing component identifier (e.g.
                ``joblog-analyst-94e415``). Find via
                ``list_user_agents``.
            agent_id: The agent's YAML directory name under
                ``~/.ixora/user_tools/`` — used to re-read custom
                tool metadata. Usually the unsuffixed prefix of
                ``component_id``.
            toolsets: Curated toolsets the updated agent is allowed
                to invoke — validated against
                :func:`agents.utils.tools.list_toolsets`.

        Returns:
            JSON with the new ``version`` on success or an error
            envelope.
        """
        from agents.utils.tools import list_toolsets

        available = list_toolsets()
        unknown = [ts for ts in toolsets if ts not in available]
        if unknown:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Unknown toolsets: {unknown}. "
                        f"Available: {sorted(available)}"
                    ),
                }
            )

        extra_tools, extra_inventory, yaml_err = _read_agent_yaml_scope(agent_id)
        if yaml_err is not None:
            return yaml_err

        # Fetch current config so we can preserve everything except
        # the ``dependencies`` field — instructions, model,
        # tool-list, etc. all stay intact.
        try:
            resp = httpx.get(
                f"{_AGENTOS_URL}/components/{component_id}/configs/current",
                timeout=30,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Failed to fetch current config for '%s': %s",
                component_id,
                exc,
            )
            return json.dumps(
                {"ok": False, "error": f"Fetch failed: {exc}"}
            )

        try:
            current_config_row = resp.json()
            current_config = current_config_row.get("config") or {}
        except Exception as exc:
            return json.dumps(
                {"ok": False, "error": f"Config parse failed: {exc}"}
            )

        new_config = dict(current_config)
        new_config["dependencies"] = {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": extra_tools,
            "ibmi_extra_inventory": extra_inventory,
        }

        try:
            post_resp = httpx.post(
                f"{_AGENTOS_URL}/components/{component_id}/configs",
                json={
                    "config": new_config,
                    "stage": "published",
                    "notes": (
                        "scope update via builder — "
                        f"toolsets={list(toolsets)}, "
                        f"extras={len(extra_tools)}"
                    ),
                },
                timeout=30,
            )
            post_resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Config version creation failed for '%s': %s",
                component_id,
                exc,
            )
            return json.dumps(
                {"ok": False, "error": f"New version POST failed: {exc}"}
            )

        new_version = post_resp.json().get("version")
        logger.info(
            "Updated scope for '%s' → v%s",
            component_id,
            new_version,
        )
        return json.dumps(
            {
                "ok": True,
                "component_id": component_id,
                "version": new_version,
            }
        )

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
