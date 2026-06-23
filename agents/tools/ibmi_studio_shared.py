"""Class-free helpers shared by the IBM i Studio toolkit and the apply router.

These build the agno component ``config`` dict, validate SQL-tool YAML against
the official ``sql-tools-config`` schema, inject the default ``sources`` block,
and derive per-agent IBM i tool scope. They are deliberately Toolkit-free so
both ``IBMiStudioTools`` (the LLM-facing builder) and
``app/agents_builder_router.py`` (the declarative ``POST /agents:apply`` path)
produce **byte-identical** configs from the same inputs.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import jsonschema  # type: ignore[import-untyped]
import yaml

from agents.config import USER_TOOLS_DIR

logger = logging.getLogger(__name__)

# Keys in `config` that the builder owns outright — they wire the IBM i CLI
# toolkit, the per-component tool scope, and the registry db, and
# IxoraRegistry.rehydrate_function depends on them being byte-for-byte. Never
# let config_overrides clobber these.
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
# via the Agno model factory when an agent is created/edited.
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
        "managed by the builder to preserve the IBM i CLI toolkit wiring."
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


def _inject_sources(data: dict[str, Any]) -> dict[str, Any]:
    """Add the default ``sources`` block in-place if the YAML omits one.

    Env-var placeholders (``${DB2i_*}``) are expanded by the ibmi-mcp-server /
    ``ibmi`` CLI at tool-execution time, not by Python — so the stored YAML never
    carries real credentials.
    """
    # TODO: multi-system support — resolve source per SYSTEM_ID instead of a
    # single default.
    if "sources" not in data:
        data["sources"] = {
            "default": {
                "host": "${DB2i_HOST}",
                "user": "${DB2i_USER}",
                "password": "${DB2i_PASS}",
                "port": 8076,
            }
        }
    return data


def _render_schema_props(
    props: dict[str, Any],
    required_list: list[str],
    *,
    skip_deprecated: bool,
) -> dict[str, str]:
    """Flatten a JSON-Schema ``properties`` block into a readable map.

    Each entry is ``key → "type (required?) — description"`` so the LLM can see
    the valid keys, their types, whether they're required, and what they do —
    without having to parse raw JSON Schema.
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
    """Read an agent's on-disk YAML tool file and derive scope extras.

    Returns ``(extra_tools, extra_inventory, error_json)``. The first two are the
    builder's per-agent tool-name allowlist and rich per-tool metadata
    (description + parameter names) consumed by IBMiToolkit.list_tools's extras
    fallback. The third is a JSON error string or ``None`` on success.

    A missing YAML file is not an error: it means the agent is toolset-only.
    This is the legacy on-disk path; new agents derive scope from the in-config
    YAML string via :func:`_derive_scope_from_yaml`.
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
    extra_tools, extra_inventory = _derive_scope_from_yaml(data)
    return extra_tools, extra_inventory, None


def _derive_scope_from_yaml(
    data: dict[str, Any],
) -> tuple[list[str], list[dict[str, Any]]]:
    """Derive ``(extra_tools, extra_inventory)`` from a parsed tools-YAML dict.

    Pulls the per-tool allowlist and the rich inventory (name, description,
    parameter names) IBMiToolkit.list_tools surfaces. Source-agnostic: the dict
    may come from disk (legacy) or from the in-config YAML string (new path).
    """
    tools_section = data.get("tools") or {} if isinstance(data, dict) else {}
    extra_tools: list[str] = []
    extra_inventory: list[dict[str, Any]] = []
    if not isinstance(tools_section, dict):
        return extra_tools, extra_inventory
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
    return extra_tools, extra_inventory


def _canonicalize_tools_dict(
    data: dict[str, Any],
) -> tuple[str | None, list[str]]:
    """Validate a tools mapping and re-dump it to a canonical YAML string.

    Returns ``(canonical_yaml, [])`` on success or ``(None, errors)`` on schema
    failure. The default ``sources`` block is **not** injected here — it carries
    ``${DB2i_*}`` placeholders that stay out of the stored config and are added
    at materialization time instead (see the CLI backend).
    """
    errors = _validate_tools_yaml(data)
    if errors:
        return None, errors
    return yaml.dump(data, default_flow_style=False, sort_keys=False), []


def _canonicalize_tools_yaml(tools_yaml: str) -> tuple[str | None, list[str]]:
    """Parse + validate an authored tools-YAML string into canonical form.

    Returns ``(canonical_yaml, [])`` or ``(None, errors)``. Used by the builder
    to validate before storing the YAML in ``config.dependencies.ibmi_tools``.
    """
    try:
        data = yaml.safe_load(tools_yaml)
    except yaml.YAMLError as exc:
        return None, [f"Invalid YAML: {exc}"]
    if not isinstance(data, dict):
        return None, ["YAML must be a mapping"]
    return _canonicalize_tools_dict(data)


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
    empty dict for ``None``), or ``(None, error_message)`` on failure.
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


def _build_dependencies(
    agent_id: str,
    toolsets: list[str],
    ibmi_tools_yaml: str | None = None,
) -> dict[str, Any]:
    """Per-component IBM i scope from curated toolsets + custom-tool YAML.

    Lives in ``config.dependencies`` — Agno deep-copies this fresh into
    ``run_context.dependencies`` on every run, so LLM mutations can't leak across
    runs. IBMiToolkit._resolve_scope reads these keys at call time.

    When ``ibmi_tools_yaml`` (a validated, canonical YAML string) is given, the
    custom tools travel **in the config** under ``ibmi_tools`` — version-
    snapshotted and portable across hosts — and the CLI backend materializes
    them to a RAM-backed path just-in-time. The scope extras
    (``ibmi_extra_tools`` / ``ibmi_extra_inventory``) are derived from that
    string. With no custom tools, only the curated toolsets are scoped.
    """
    if ibmi_tools_yaml:
        data = yaml.safe_load(ibmi_tools_yaml) or {}
        extra_tools, extra_inventory = _derive_scope_from_yaml(data)
        return {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": extra_tools,
            "ibmi_extra_inventory": extra_inventory,
            "ibmi_tools": ibmi_tools_yaml,
        }
    extra_tools, extra_inventory, yaml_err = _read_agent_yaml_scope(agent_id)
    if yaml_err is not None:
        raise ValueError(f"Tool scope read failed: {yaml_err}")
    return {
        "ibmi_toolsets": list(toolsets),
        "ibmi_extra_tools": extra_tools,
        "ibmi_extra_inventory": extra_inventory,
    }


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
