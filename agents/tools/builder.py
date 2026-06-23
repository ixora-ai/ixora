"""Agent builder tools — create YAML tool files and register agent components."""

from __future__ import annotations

import inspect
import json
import logging
import uuid
from pathlib import Path
from typing import Any

import httpx
import jsonschema  # type: ignore[import-untyped]
import yaml
from agno.tools import Toolkit

from agents.config import DEFAULT_MODEL_ID, USER_TOOLS_DIR
from config import settings

logger = logging.getLogger(__name__)

_AGENTOS_URL = settings.auth.ixora_url

# Keys in `config` that register_agent / update_agent own outright — they wire
# the IBM i CLI toolkit, the per-component tool scope, and the registry db, and
# IxoraRegistry.rehydrate_function depends on them being byte-for-byte. Never let
# config_overrides clobber these.
_PROTECTED_CONFIG_KEYS: tuple[str, ...] = ("tools", "dependencies", "db")

# The IBM i CLI toolkit every builder-created (database) agent gets. Plain
# {name, description} dicts: confirmation flags (validate_and_run_sql, run_cl)
# and the list→describe→run pre_hook on run_tool live on the shared IBMiToolkit()
# singleton's Function objects, and IxoraRegistry.rehydrate_function returns those
# live Functions verbatim for any name present here, so the behavior survives the
# DB round-trip without a config-level mirror. ORDER AND CONTENTS ARE PART OF THE
# REHYDRATION CONTRACT.
_IBMI_CLI_TOOLS: list[dict[str, str]] = [
    {
        "name": "validate_and_run_sql",
        "description": "Validate then execute SQL against IBM i",
    },
    {"name": "run_cl", "description": "Execute an IBM i CL command via QCMDEXC"},
    {"name": "run_tool", "description": "Execute a named YAML tool"},
    {"name": "describe_tool", "description": "Show a YAML tool's parameter schema"},
    {"name": "list_tools", "description": "List available YAML-defined IBM i tools"},
    {"name": "list_schemas", "description": "List database schemas"},
    {"name": "list_tables", "description": "List tables in a schema"},
    {"name": "list_columns", "description": "List columns for a table"},
    {"name": "describe", "description": "Generate DDL for an object"},
    {"name": "validate_sql", "description": "Validate SQL syntax"},
]

# Known-good model ids the builder offers in addition to the registry-registered
# defaults. Any other "provider:model-id" string is also accepted — it's validated
# via the Agno model factory when register_agent / update_agent runs.
_CURATED_MODELS: tuple[str, ...] = (
    "anthropic:claude-sonnet-4-6",
    "anthropic:claude-haiku-4-5",
    "anthropic:claude-opus-4-1",
    "openai:gpt-4o",
    "openai:gpt-4o-mini",
)

# Allowlist of safe, declarative Agent(**kwargs) the builder may surface via
# config_overrides (filtered against the live Agent signature so the names stay
# current). Excludes anything wired by the registry (model, db, tools, ...) or
# anything that needs a callable/object (memory_manager, pre_hooks, ...).
_SAFE_EXTRA_AGENT_KWARGS: tuple[str, ...] = (
    "cache_session",
    "enable_user_memories",
    "add_memories_to_context",
    "enable_session_summaries",
    "add_session_summary_to_context",
    "compress_tool_results",
    "read_chat_history",
    "read_tool_call_history",
    "add_datetime_to_context",
    "add_location_to_context",
    "add_name_to_context",
    "markdown",
    "tool_call_limit",
    "reasoning",
    "retries",
    "exponential_backoff",
)

# Agent config sections, mirroring the Agno Studio "Create Agent" form. Surfaced
# by get_agent_config_schema so the LLM authors against a stable reference rather
# than guessing field names.
_AGENT_CONFIG_SECTIONS: dict[str, dict[str, str]] = {
    "1_basics": {
        "agent_id": (
            "string (required) — lowercase-hyphen id; also the YAML directory "
            "name under user_tools/"
        ),
        "name": "string (required) — display name",
        "model_id": (
            "string (required) — 'provider:model-id', e.g. "
            "'anthropic:claude-sonnet-4-6'. Call list_available_models."
        ),
        "instructions": "string (optional) — system prompt for the new agent",
        "toolsets": (
            "list[string] (optional) — curated IBM i toolsets the agent may "
            "invoke; call list_available_toolsets"
        ),
        "db_id": (
            "string (required) — registry database id; call list_available_databases"
        ),
    },
    "2_context_management": {
        "num_history_runs": (
            "integer (optional) — how many prior runs to include in context"
        ),
        "add_history_to_context": (
            "boolean (optional) — include prior-run history in context at all"
        ),
    },
    "3_session_state": {
        "session_state": (
            "object (optional) — initial session-state dict (a JSON object)"
        ),
        "add_session_state_to_context": "boolean (optional)",
        "enable_agentic_state": (
            "boolean (optional) — let the agent mutate its own session state"
        ),
    },
    "4_agent_memory": {
        "enable_agentic_memory": (
            "boolean (optional) — agent decides when to write user memories. "
            "MUTUALLY EXCLUSIVE with update_memory_on_run."
        ),
        "update_memory_on_run": (
            "boolean (optional) — update user memories after every run. "
            "MUTUALLY EXCLUSIVE with enable_agentic_memory."
        ),
    },
    "5_advanced": {
        "component_id": (
            "string (optional) — explicit component id; default is "
            "agent_id + a 6-char uuid suffix"
        ),
        "metadata": "object (optional) — arbitrary metadata dict",
        "config_overrides": (
            "object (optional) — any other Agent constructor kwarg "
            "(see extra_agent_kwargs_sample). 'tools', 'dependencies', and 'db' "
            "are managed by the builder and ignored if passed here."
        ),
    },
}

_AGENT_CONFIG_COMMON_MISTAKES: list[str] = [
    (
        "enable_agentic_memory and update_memory_on_run are mutually exclusive "
        "— set at most one."
    ),
    (
        "session_state / metadata / config_overrides must be JSON objects "
        "(dicts) — not strings or arrays."
    ),
    (
        "model_id must be 'provider:model-id' (e.g. anthropic:claude-sonnet-4-6) "
        "— a bare 'claude-sonnet-4-6' will not resolve."
    ),
    (
        "Don't put 'tools', 'dependencies', or 'db' in config_overrides — they're "
        "managed by register_agent to preserve the IBM i CLI toolkit wiring."
    ),
    (
        "stage='draft' agents are saved but NOT served by AgentOS — the user "
        "won't see them in the agent picker until you re-publish."
    ),
]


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
    IBMiToolkit.list_tools's extras fallback. The third is a JSON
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
                str(p.get("name", "") if isinstance(p, dict) else p) for p in params_obj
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


def _resolve_model_dict(model_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """Validate a ``provider:model-id`` string and serialize it for the config.

    Resolves the string via Agno's model factory (instantiation is lazy — no API
    key required) and returns the ``{"id", "name", "provider"}`` dict that
    ``Agent.from_dict`` expects (it does ``get_model(f"{provider}:{id}")`` on
    rehydration). Returns ``(None, error_message)`` if the string doesn't
    resolve.
    """
    try:
        from agno.models.utils import get_model

        model = get_model(model=model_id)
        if model is None:
            return None, f"Model {model_id!r} could not be resolved (unknown id)."
        data = model.to_dict()
        return {k: data[k] for k in ("id", "name", "provider") if k in data}, None
    except Exception as exc:  # noqa: BLE001 — surface any factory failure to the LLM
        # Fall back to a best-effort split so a typo'd model name still produces
        # a usable config shape; the error is returned so the caller short-circuits.
        provider, _, ident = model_id.partition(":")
        logger.warning("Model %r failed to resolve: %s", model_id, exc)
        if provider and ident:
            return None, f"Model {model_id!r} could not be resolved: {exc}"
        return None, (
            f"Model {model_id!r} is not a valid 'provider:model-id' string: {exc}"
        )


def _coerce_json_object(
    value: Any, field: str
) -> tuple[dict[str, Any] | None, str | None]:
    """Accept a dict, or a JSON string that parses to a dict; reject anything else.

    The LLM frequently passes JSON-as-a-string for object-typed args, so we parse
    those rather than rejecting them. Returns ``(dict, None)`` on success (an
    empty dict for ``None``), or ``({}-placeholder ignored}, error_message)`` —
    i.e. ``(None, error_message)`` — on failure.
    """
    if value is None:
        return {}, None
    if isinstance(value, dict):
        return value, None
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            return None, f"{field} is not valid JSON: {exc}"
        if isinstance(parsed, dict):
            return parsed, None
        return None, f"{field} must be a JSON object, got {type(parsed).__name__}."
    return None, f"{field} must be a JSON object, got {type(value).__name__}."


def _build_agent_config(
    *,
    name: str,
    description: str,
    instructions: str,
    model_dict: dict[str, Any],
    db_id: str,
    dependencies: dict[str, Any],
    num_history_runs: int | None,
    add_history_to_context: bool | None,
    session_state: dict[str, Any] | None,
    add_session_state_to_context: bool | None,
    enable_agentic_state: bool | None,
    enable_agentic_memory: bool | None,
    update_memory_on_run: bool | None,
    metadata: dict[str, Any] | None,
    config_overrides: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """Assemble the ``/components`` ``config`` dict for a new agent.

    Starts from the base config (name/description/instructions/model/db/
    dependencies + the fixed ``_IBMI_CLI_TOOLS`` list), layers in each optional
    Studio-form knob only when it was provided, then merges ``config_overrides``
    last — after stripping ``_PROTECTED_CONFIG_KEYS`` so an override can't break
    the IBM i CLI wiring. Returns ``(config, stripped_keys)``.
    """
    config: dict[str, Any] = {
        "name": name,
        "description": description,
        "instructions": instructions,
        "model": model_dict,
        # Wire the agent to the Ixora-registry database so paused runs
        # (human-in-the-loop confirmation flows) persist session state and the
        # /continue route can find the run by ID on resume.
        "db": {"id": db_id},
        "dependencies": dependencies,
        # See _IBMI_CLI_TOOLS — plain {name, description} dicts; live Functions
        # (with confirmation flags / pre_hook) are restored by the registry.
        "tools": [dict(t) for t in _IBMI_CLI_TOOLS],
    }

    optional = {
        "num_history_runs": num_history_runs,
        "add_history_to_context": add_history_to_context,
        "session_state": session_state or None,
        "add_session_state_to_context": add_session_state_to_context,
        "enable_agentic_state": enable_agentic_state,
        "enable_agentic_memory": enable_agentic_memory,
        "update_memory_on_run": update_memory_on_run,
        "metadata": metadata or None,
    }
    for key, val in optional.items():
        if val is not None:
            config[key] = val

    stripped: list[str] = []
    if config_overrides:
        for key in _PROTECTED_CONFIG_KEYS:
            if key in config_overrides:
                stripped.append(key)
        config.update(
            {
                k: v
                for k, v in config_overrides.items()
                if k not in _PROTECTED_CONFIG_KEYS
            }
        )
    return config, stripped


class AgentBuilderTools(Toolkit):
    """Tools for creating and registering new IBM i agents."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(
            name="agent_builder",
            tools=[
                self.get_tool_yaml_schema,
                self.get_agent_config_schema,
                self.create_tool_yaml,
                self.register_agent,
                self.update_agent,
                self.update_agent_scope,
                self.list_user_agents,
                self.list_available_toolsets,
                self.list_available_databases,
                self.list_available_models,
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
                    "error": (f"SQL tools schema not found at {_SCHEMA_PATH}"),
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
        model_id: str = DEFAULT_MODEL_ID,
        num_history_runs: int | None = None,
        add_history_to_context: bool | None = None,
        session_state: dict[str, Any] | None = None,
        add_session_state_to_context: bool | None = None,
        enable_agentic_state: bool | None = None,
        enable_agentic_memory: bool | None = None,
        update_memory_on_run: bool | None = None,
        component_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        config_overrides: dict[str, Any] | None = None,
        stage: str = "published",
    ) -> str:
        """Register a new agent via the AgentOS components API.

        Creates a component and publishes (or drafts) a config version with the
        IBM i CLI toolkit attached, mirroring the Agno Studio "Create Agent"
        form. Call ``get_agent_config_schema`` first for the field reference.

        Args:
            agent_id: Unique agent identifier (lowercase, hyphens). Also the
                YAML directory name under ``~/.ixora/user_tools/``.
            name: Human-readable agent name.
            description: What the agent does.
            instructions: System instructions for the new agent.
            toolsets: Curated toolsets the agent may invoke via ``run_tool`` —
                validated against :func:`agents.utils.tools.list_toolsets`.
            db_id: Ixora-registry database id (call
                ``list_available_databases``) — required so paused runs survive
                the confirmation round-trip.
            model_id: ``provider:model-id`` string (call
                ``list_available_models``). Defaults to the project default.
            num_history_runs: §Context Management — prior runs to include in
                context.
            add_history_to_context: §Context Management — include prior-run
                history at all.
            session_state: §Session State — initial session-state dict.
            add_session_state_to_context: §Session State.
            enable_agentic_state: §Session State — let the agent mutate its own
                session state.
            enable_agentic_memory: §Agent Memory — agent decides when to write
                user memories. Mutually exclusive with ``update_memory_on_run``.
            update_memory_on_run: §Agent Memory — update user memories after
                every run. Mutually exclusive with ``enable_agentic_memory``.
            component_id: §Advanced — explicit component id; defaults to
                ``agent_id`` plus a 6-char uuid suffix.
            metadata: §Advanced — arbitrary metadata dict.
            config_overrides: §Advanced — any other Agent constructor kwarg
                (see ``get_agent_config_schema``'s ``extra_agent_kwargs_sample``).
                ``tools``/``dependencies``/``db`` are managed here and ignored
                if passed.
            stage: ``"published"`` (served immediately) or ``"draft"`` (saved,
                not served until re-published).

        Returns:
            JSON with ``component_id``/``stage``/``config_keys`` on success or
            error details.
        """
        # --- Validate the model id up front so we never POST a bad config. ---
        model_dict, model_err = _resolve_model_dict(model_id)
        if model_dict is None:
            return json.dumps(
                {"ok": False, "error": model_err or f"Bad model_id {model_id!r}."}
            )

        # --- Validate stage. ---
        if stage not in ("published", "draft"):
            return json.dumps(
                {
                    "ok": False,
                    "error": f"stage must be 'published' or 'draft', got {stage!r}.",
                }
            )

        # --- Memory toggles are mutually exclusive. ---
        if enable_agentic_memory and update_memory_on_run:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "enable_agentic_memory and update_memory_on_run are "
                        "mutually exclusive — pick one."
                    ),
                }
            )

        # --- Coerce/validate the JSON-object args (LLMs often pass strings). ---
        session_state, err = _coerce_json_object(session_state, "session_state")
        if err is not None:
            return json.dumps({"ok": False, "error": err})
        metadata, err = _coerce_json_object(metadata, "metadata")
        if err is not None:
            return json.dumps({"ok": False, "error": err})
        config_overrides, err = _coerce_json_object(
            config_overrides, "config_overrides"
        )
        if err is not None:
            return json.dumps({"ok": False, "error": err})

        # --- Validate requested toolsets against the canonical registry. ---
        from agents.utils.tools import list_toolsets

        available = list_toolsets()
        unknown = [ts for ts in toolsets if ts not in available]
        if unknown:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        f"Unknown toolsets: {unknown}. Available: {sorted(available)}"
                    ),
                }
            )

        # --- Validate db_id against the live registry entries. ---
        from registry.databases import create_db_entries

        available_db_ids = [getattr(db, "id", None) for db in create_db_entries()]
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

        # --- Custom YAML tool names + metadata the builder just authored.
        # These extend the per-component allowlist beyond the curated toolsets.
        # Missing file is fine — the agent is toolset-only.
        extra_tools, extra_inventory, yaml_err = _read_agent_yaml_scope(agent_id)
        if yaml_err is not None:
            return yaml_err

        # Per-component scope. Lives in ``config.dependencies`` — Agno deep-copies
        # this fresh into ``run_context.dependencies`` on every run, so LLM
        # mutations can't leak across runs. IBMiToolkit._resolve_scope reads
        # these keys at call time. ``ibmi_tools_dir`` scopes the CLI backend's
        # ``--tools`` lookup to this agent's own YAML so it can't resolve another
        # built agent's custom tools.
        dependencies = {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": extra_tools,
            "ibmi_extra_inventory": extra_inventory,
            "ibmi_tools_dir": str(USER_TOOLS_DIR / agent_id),
        }

        config, stripped = _build_agent_config(
            name=name,
            description=description,
            instructions=instructions,
            model_dict=model_dict,
            db_id=db_id,
            dependencies=dependencies,
            num_history_runs=num_history_runs,
            add_history_to_context=add_history_to_context,
            session_state=session_state,
            add_session_state_to_context=add_session_state_to_context,
            enable_agentic_state=enable_agentic_state,
            enable_agentic_memory=enable_agentic_memory,
            update_memory_on_run=update_memory_on_run,
            metadata=metadata,
            config_overrides=config_overrides,
        )

        resolved_component_id = component_id or f"{agent_id}-{uuid.uuid4().hex[:6]}"

        # Create the component with config in a single call so only one version
        # is created (avoids an empty version 1).
        component_data = {
            "name": name,
            "component_id": resolved_component_id,
            "component_type": "agent",
            "description": description,
            "stage": stage,
            "config": config,
        }
        try:
            resp = httpx.post(
                f"{_AGENTOS_URL}/components", json=component_data, timeout=30
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Component creation failed for '%s': %s",
                resolved_component_id,
                exc,
            )
            return json.dumps(
                {"ok": False, "error": f"Component creation failed: {exc}"}
            )

        logger.info(
            "Registered agent '%s' (%s) stage=%s",
            resolved_component_id,
            name,
            stage,
        )
        return json.dumps(
            {
                "ok": True,
                "component_id": resolved_component_id,
                "stage": stage,
                "config_keys": sorted(config.keys()),
                "stripped_overrides": stripped,
            }
        )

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
                        f"Unknown toolsets: {unknown}. Available: {sorted(available)}"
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
            return json.dumps({"ok": False, "error": f"Fetch failed: {exc}"})

        try:
            current_config_row = resp.json()
            current_config = current_config_row.get("config") or {}
        except Exception as exc:
            return json.dumps({"ok": False, "error": f"Config parse failed: {exc}"})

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
            return json.dumps({"ok": False, "error": f"New version POST failed: {exc}"})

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

    def list_available_models(self) -> str:
        """List model ids a new agent can use — the Studio MODEL-dropdown analogue.

        Returns the registry-registered models plus the project default and
        team default plus a curated known-good set, each annotated with whether
        it actually resolves given the current API keys. Pass one as
        ``model_id="provider:model-id"`` to ``register_agent``/``update_agent``;
        any other ``provider:model-id`` string is also accepted and validated
        on use.

        Returns:
            JSON ``{"ok": true, "default": str, "team_default": str,
            "models": [{"id": str, "available": bool, "source": str}, ...]}``.
        """
        from agents.config import DEFAULT_TEAM_MODEL_ID

        candidates: dict[str, str] = {}

        def _add(model_id: str | None, source: str) -> None:
            if model_id and model_id not in candidates:
                candidates[model_id] = source

        try:
            from registry.models import create_model_entries

            for m in create_model_entries():
                provider = (getattr(m, "provider", "") or "").lower()
                ident = getattr(m, "id", "") or ""
                if provider and ident:
                    _add(f"{provider}:{ident}", "registry")
        except Exception as exc:  # pragma: no cover - best-effort registry read
            logger.warning("Could not enumerate registry models: %s", exc)
        _add(DEFAULT_MODEL_ID, "default")
        _add(DEFAULT_TEAM_MODEL_ID, "team_default")
        for mid in _CURATED_MODELS:
            _add(mid, "curated")

        models: list[dict[str, Any]] = []
        for mid, source in candidates.items():
            _, err = _resolve_model_dict(mid)
            models.append({"id": mid, "available": err is None, "source": source})
        return json.dumps(
            {
                "ok": True,
                "default": DEFAULT_MODEL_ID,
                "team_default": DEFAULT_TEAM_MODEL_ID,
                "models": models,
                "note": (
                    "Other 'provider:model-id' strings are also accepted — "
                    "they're validated when you call register_agent/update_agent."
                ),
            }
        )

    def get_agent_config_schema(self) -> str:
        """Return a readable reference for the new-agent config form.

        Mirrors the Agno Studio "Create Agent" form's five sections (Basics,
        Context Management, Session State, Agent Memory, Advanced). Call this
        BEFORE ``register_agent``/``update_agent`` so you author the config
        against a stable reference instead of guessing field names. Anything
        not listed that is a valid ``Agent`` constructor kwarg can still be set
        via ``config_overrides`` — the component config is splatted into
        ``Agent(**config)``; unknown keys are silently dropped.

        Returns:
            JSON with ``sections``, ``stage``, ``passthrough_note``,
            ``extra_agent_kwargs_sample`` (real ``Agent`` kwargs from the live
            signature, filtered to safe declarative ones), and
            ``common_mistakes``.
        """
        try:
            from agno.agent import Agent

            sig_params = set(inspect.signature(Agent.__init__).parameters)
        except Exception:  # pragma: no cover - defensive
            sig_params = set()
        sample = [
            k for k in _SAFE_EXTRA_AGENT_KWARGS if not sig_params or k in sig_params
        ]
        return json.dumps(
            {
                "ok": True,
                "sections": _AGENT_CONFIG_SECTIONS,
                "stage": (
                    "'published' — served by AgentOS immediately; or 'draft' — "
                    "saved but NOT served until re-published."
                ),
                "passthrough_note": (
                    "The config is splatted into Agent(**config); any other "
                    "valid Agent constructor kwarg can be set via "
                    "config_overrides. Unknown keys are silently dropped."
                ),
                "extra_agent_kwargs_sample": sample,
                "common_mistakes": _AGENT_CONFIG_COMMON_MISTAKES,
            },
            indent=2,
        )

    def update_agent(
        self,
        component_id: str,
        agent_id: str,
        name: str | None = None,
        description: str | None = None,
        instructions: str | None = None,
        toolsets: list[str] | None = None,
        db_id: str | None = None,
        model_id: str | None = None,
        num_history_runs: int | None = None,
        add_history_to_context: bool | None = None,
        session_state: dict[str, Any] | None = None,
        add_session_state_to_context: bool | None = None,
        enable_agentic_state: bool | None = None,
        enable_agentic_memory: bool | None = None,
        update_memory_on_run: bool | None = None,
        metadata: dict[str, Any] | None = None,
        config_overrides: dict[str, Any] | None = None,
        stage: str = "published",
        notes: str = "full-field update via builder",
    ) -> str:
        """Publish a new config version of a builder-made agent with edited fields.

        Fetches the agent's current config, applies only the fields you pass
        (everything else is preserved), and POSTs a new published/draft config
        version — mirroring the Agno Studio edit form. For a scope-only change
        use ``update_agent_scope`` instead. Only builder-created (DB-backed)
        components have editable configs; the built-in registry agents will
        fail the fetch — use ``list_user_agents`` to find editable ones.

        Args:
            component_id: Existing component identifier (find via
                ``list_user_agents`` or the id returned by ``register_agent``).
            agent_id: The agent's YAML directory name under
                ``~/.ixora/user_tools/`` — used to re-read custom tool metadata
                when ``toolsets`` changes. Usually the unsuffixed prefix of
                ``component_id``.
            name: New display name.
            description: New description.
            instructions: New system instructions.
            toolsets: New curated-toolset selection — triggers a dependencies
                refresh (re-reads ``tools.yaml``); validated against
                :func:`agents.utils.tools.list_toolsets`.
            db_id: New Ixora-registry database id.
            model_id: New ``provider:model-id`` string.
            num_history_runs: §Context Management.
            add_history_to_context: §Context Management.
            session_state: §Session State — replacement session-state dict.
            add_session_state_to_context: §Session State.
            enable_agentic_state: §Session State.
            enable_agentic_memory: §Agent Memory (mutually exclusive with
                ``update_memory_on_run``, checked against the merged config).
            update_memory_on_run: §Agent Memory (mutually exclusive with
                ``enable_agentic_memory``).
            metadata: §Advanced — replacement metadata dict.
            config_overrides: §Advanced — any other Agent kwarg;
                ``tools``/``dependencies``/``db`` are ignored if passed.
            stage: ``"published"`` or ``"draft"``.
            notes: Free-text note stored on the new config version.

        Returns:
            JSON with the new ``version`` and ``changed_keys`` on success, or
            an error envelope.
        """
        # --- Validations that don't need the current config. ---
        if stage not in ("published", "draft"):
            return json.dumps(
                {
                    "ok": False,
                    "error": f"stage must be 'published' or 'draft', got {stage!r}.",
                }
            )

        if enable_agentic_memory and update_memory_on_run:
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "enable_agentic_memory and update_memory_on_run are "
                        "mutually exclusive — pass one (or False for the other)."
                    ),
                }
            )

        model_dict: dict[str, Any] | None = None
        if model_id is not None:
            model_dict, model_err = _resolve_model_dict(model_id)
            if model_dict is None:
                return json.dumps(
                    {"ok": False, "error": model_err or f"Bad model_id {model_id!r}."}
                )

        session_state, err = _coerce_json_object(session_state, "session_state")
        if err is not None:
            return json.dumps({"ok": False, "error": err})
        metadata, err = _coerce_json_object(metadata, "metadata")
        if err is not None:
            return json.dumps({"ok": False, "error": err})
        config_overrides, err = _coerce_json_object(
            config_overrides, "config_overrides"
        )
        if err is not None:
            return json.dumps({"ok": False, "error": err})

        if toolsets is not None:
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

        if db_id is not None:
            from registry.databases import create_db_entries

            available_db_ids = [getattr(db, "id", None) for db in create_db_entries()]
            if db_id not in available_db_ids:
                return json.dumps(
                    {
                        "ok": False,
                        "error": (
                            f"Unknown db_id: {db_id!r}. Available: {available_db_ids}."
                        ),
                    }
                )

        # --- Fetch the current config. ---
        try:
            resp = httpx.get(
                f"{_AGENTOS_URL}/components/{component_id}/configs/current",
                timeout=30,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Failed to fetch current config for '%s': %s", component_id, exc
            )
            return json.dumps({"ok": False, "error": f"Fetch failed: {exc}"})
        try:
            current_config = resp.json().get("config") or {}
        except Exception as exc:
            return json.dumps({"ok": False, "error": f"Config parse failed: {exc}"})

        new_config: dict[str, Any] = dict(current_config)
        changed: list[str] = []

        def _set(key: str, value: Any) -> None:
            new_config[key] = value
            changed.append(key)

        if name is not None:
            _set("name", name)
        if description is not None:
            _set("description", description)
        if instructions is not None:
            _set("instructions", instructions)
        if model_dict is not None:
            _set("model", model_dict)
        if db_id is not None:
            _set("db", {"id": db_id})
        if num_history_runs is not None:
            _set("num_history_runs", num_history_runs)
        if add_history_to_context is not None:
            _set("add_history_to_context", add_history_to_context)
        if session_state:
            _set("session_state", session_state)
        if add_session_state_to_context is not None:
            _set("add_session_state_to_context", add_session_state_to_context)
        if enable_agentic_state is not None:
            _set("enable_agentic_state", enable_agentic_state)
        if enable_agentic_memory is not None:
            _set("enable_agentic_memory", enable_agentic_memory)
        if update_memory_on_run is not None:
            _set("update_memory_on_run", update_memory_on_run)
        if metadata:
            _set("metadata", metadata)

        if toolsets is not None:
            extra_tools, extra_inventory, yaml_err = _read_agent_yaml_scope(agent_id)
            if yaml_err is not None:
                return yaml_err
            _set(
                "dependencies",
                {
                    "ibmi_toolsets": list(toolsets),
                    "ibmi_extra_tools": extra_tools,
                    "ibmi_extra_inventory": extra_inventory,
                },
            )

        stripped: list[str] = []
        if config_overrides:
            for key in _PROTECTED_CONFIG_KEYS:
                if key in config_overrides:
                    stripped.append(key)
            for k, v in config_overrides.items():
                if k not in _PROTECTED_CONFIG_KEYS:
                    _set(k, v)

        # --- Re-check memory exclusivity on the *merged* config. ---
        if new_config.get("enable_agentic_memory") and new_config.get(
            "update_memory_on_run"
        ):
            return json.dumps(
                {
                    "ok": False,
                    "error": (
                        "Resulting config has both enable_agentic_memory and "
                        "update_memory_on_run set — they are mutually exclusive. "
                        "Pass False for one before re-applying."
                    ),
                }
            )

        # Never let the tool list change here — only dependencies (above).
        new_config["tools"] = current_config.get(
            "tools", [dict(t) for t in _IBMI_CLI_TOOLS]
        )

        try:
            post_resp = httpx.post(
                f"{_AGENTOS_URL}/components/{component_id}/configs",
                json={"config": new_config, "stage": stage, "notes": notes},
                timeout=30,
            )
            post_resp.raise_for_status()
        except Exception as exc:
            logger.error(
                "Config version creation failed for '%s': %s", component_id, exc
            )
            return json.dumps({"ok": False, "error": f"New version POST failed: {exc}"})

        new_version = post_resp.json().get("version")
        logger.info(
            "Updated agent '%s' → v%s (changed=%s)",
            component_id,
            new_version,
            changed,
        )
        return json.dumps(
            {
                "ok": True,
                "component_id": component_id,
                "version": new_version,
                "stage": stage,
                "changed_keys": changed,
                "stripped_overrides": stripped,
            }
        )
