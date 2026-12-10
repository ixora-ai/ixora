"""Class-free helpers shared by the IBM i Studio toolkit and the apply router.

These build the agno component ``config`` dict, validate SQL-tool YAML against
the official ``sql-tools-config`` schema, and derive per-agent IBM i tool
scope. They are deliberately Toolkit-free so both ``IBMiStudioTools`` (the
LLM-facing builder) and the manifest compiler (``app/manifest/compile.py``,
behind ``POST /manifests:apply``) build configs the same way.
"""

from __future__ import annotations

import itertools
import json
import logging
from pathlib import Path
from typing import Any

import jsonschema  # type: ignore[import-untyped]
import yaml

from agents.config import USER_TOOLS_DIR
from app.yaml_safe import load_no_aliases
from learning import LEARNING_MACHINE_NAME

logger = logging.getLogger(__name__)

# The legacy user-memory pair. Both it and a learning machine with user_memory
# register a tool named ``update_user_memory``, and the legacy one shadows the
# store's — so a config never carries both (see ``_apply_learning``).
_LEGACY_MEMORY_KEYS: tuple[str, ...] = ("enable_agentic_memory", "update_memory_on_run")

# Keys in `config` that the builder owns outright — they wire the IBM i
# toolkit, the per-component tool scope, and the registry db, and agno's
# registry rehydration depends on them being byte-for-byte. Never let
# config_overrides clobber these.
_PROTECTED_CONFIG_KEYS: tuple[str, ...] = ("tools", "dependencies", "db")

# Registry name of the IBMiToolkit stored agents bind to. Every instance
# (the registry's shared one and the static agents' own) runs the same
# in-process Mapepire backend and resolves scope per call, so they all share
# the ``ibmi`` identity agno binds a stored tool's (toolkit, name) against.
IBMI_TOOLKIT_NAME = "ibmi"

# The fixed IBM i toolkit surface every builder-created (database) agent gets.
# ``discover_services`` is deliberately left off — builder agents reach SQL
# through validate_and_run_sql. A YAML tool with ``security.readOnly: false``
# runs only through run_write_tool (with confirmation). ORDER AND CONTENTS ARE
# PART OF THE REHYDRATION CONTRACT.
_IBMI_TOOL_NAMES: tuple[str, ...] = (
    "validate_and_run_sql",
    "run_cl",
    "run_tool",
    "run_write_tool",
    "describe_tool",
    "list_tools",
    "list_schemas",
    "list_tables",
    "list_columns",
    "describe",
    "validate_sql",
)


def _build_ibmi_tools() -> list[dict[str, Any]]:
    """Serialize the fixed IBM i toolkit surface for a stored agent config.

    Full ``Function.to_dict()`` payloads (description, parameter schema,
    confirmation flag) tagged with their owning toolkit: agno resolves a stored
    tool by ``(toolkit, name)`` against the live registry and refuses a bare
    name-only reference outright. Behavior that never serializes — the
    list→describe→run pre_hook on ``run_tool`` — is copied back from the
    registry's live Function at rehydration, so it survives the DB round-trip
    without a config-level mirror.
    """
    from agents.tools.ibmi import IBMiToolkit

    toolkit = IBMiToolkit(name=IBMI_TOOLKIT_NAME)
    return [
        {**toolkit.functions[name].to_dict(), "toolkit": IBMI_TOOLKIT_NAME}
        for name in _IBMI_TOOL_NAMES
    ]


_IBMI_TOOLS: list[dict[str, Any]] = _build_ibmi_tools()

# The three reserved toolset names an ixora/v3 ``prebuilt`` entry on an ibmi
# source may list beside the YAML toolsets: each attaches these built-in
# tools, and nothing else attaches them. No YAML toolset takes one of these
# names (tests/yaml checks it).
RESERVED_TOOLSETS: dict[str, tuple[str, ...]] = {
    "sql": ("validate_and_run_sql", "validate_sql"),
    "discovery": ("list_schemas", "list_tables", "list_columns", "describe"),
    "cl": ("run_cl",),
}
RESERVED_TOOLSET_DESCRIPTIONS: dict[str, tuple[str, str]] = {
    "sql": (
        "Ad-hoc SQL",
        "Write, validate and run SQL; a statement that is not a read pauses "
        "for approval.",
    ),
    "discovery": (
        "Schema discovery",
        "List schemas, tables and columns, and describe an object.",
    ),
    "cl": ("CL commands", "Run a CL command, after the user approves it."),
}
# The tools that reach an agent's YAML tools (its ibmi-sql tools and the
# tools of its toolsets): they attach on their own whenever it has any.
_CARRIER_TOOLS = ("list_tools", "describe_tool", "run_tool")


def attached_ibmi_tools(
    reserved: list[str], toolsets: list[str], tools: dict[str, dict[str, Any]]
) -> list[str]:
    """The built-in IBM i tools an ixora/v3 agent carries, in
    :data:`_IBMI_TOOL_NAMES` order: those of its ``reserved`` toolsets, the
    carriers when it has an ibmi-sql tool (``tools``, by name) or a YAML
    toolset, and ``run_write_tool`` when one of those tools changes data."""
    from agents.tools.ibmi.backends.mapepire import find_yaml_tool, is_write_tool
    from agents.utils.tools import get_toolsets

    names = {tool for name in reserved for tool in RESERVED_TOOLSETS[name]}
    if tools or toolsets:
        names.update(_CARRIER_TOOLS)
    specs = list(tools.values()) + [
        spec
        for tool in get_toolsets(*toolsets)
        if (spec := find_yaml_tool(tool, None)) is not None
    ]
    if any(is_write_tool(spec) for spec in specs):
        names.add("run_write_tool")
    return [name for name in _IBMI_TOOL_NAMES if name in names]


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
        "Tools carry no connection details: no 'sources' block and no "
        "'source' key. The IBM i connection is bound to the agent."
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
    failure.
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
        data = load_no_aliases(tools_yaml)
    except (yaml.YAMLError, RecursionError) as exc:  # too deeply nested
        return None, [f"Invalid YAML: {exc}"]
    if not isinstance(data, dict):
        return None, ["YAML must be a mapping"]
    return _canonicalize_tools_dict(data)


# The most schema errors _validate_tools_yaml reports for one document, and the
# most of each it keeps: jsonschema writes the offending value into the message
# (a 200 KB parameters string made one line of 200 KB).
_MAX_ERRORS = 20
_MAX_ERROR_TEXT = 512


def _validate_tools_yaml(data: dict[str, Any]) -> list[str]:
    """Validate against the official SQL tools config JSON Schema.

    Returns a list of human-readable error messages, empty if valid.
    """
    if not _TOOLS_SCHEMA:
        logger.warning(
            "SQL tools schema not found at %s — skipping validation", _SCHEMA_PATH
        )
        return []

    # Only the first errors are built: each is a few KB, and a document with
    # many invalid entries would otherwise hold one per entry before any is
    # reported (21,000 empty parameters in each of 64 tools: 7 GiB).
    validator = jsonschema.Draft7Validator(_TOOLS_SCHEMA)
    found = list(itertools.islice(validator.iter_errors(data), _MAX_ERRORS + 1))
    errors: list[str] = []
    for error in sorted(found[:_MAX_ERRORS], key=lambda e: list(e.path)):
        path = ".".join(str(p) for p in error.absolute_path) or "(root)"
        line = f"{path}: {error.message}"
        errors.append(
            line if len(line) <= _MAX_ERROR_TEXT else line[:_MAX_ERROR_TEXT] + "..."
        )
    if len(found) > _MAX_ERRORS:
        errors.append(f"and more: only the first {_MAX_ERRORS} errors are listed")
    return errors


def _resolve_model_dict(model_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """Validate a ``provider:model-id`` string and serialize it for the config.

    Resolves the string via the ixora resolver (instantiation is lazy — no API
    key required) and returns the ``{"id", "name", "provider"}`` dict that
    ``Agent.from_dict`` expects. Named-endpoint models (``IXORA_ENDPOINTS``)
    serialize with ``provider``/``name`` stamped to the endpoint prefix,
    matching the instance registered at startup — rehydration prefers that
    registered instance, which is the only place ``base_url`` survives.
    Returns ``(None, error_message)`` if the string doesn't resolve.
    """
    try:
        from agents.base import get_model

        model = get_model(model_id)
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
    snapshotted and portable across hosts — and the Mapepire backend parses
    them from the calling agent's own ``dependencies`` at call time (never the
    run's, which a caller can override; DECISIONS #13). The scope extras
    (``ibmi_extra_tools`` / ``ibmi_extra_inventory``) are derived from that
    string. With no custom tools, only the curated toolsets are scoped.
    """
    if ibmi_tools_yaml:
        data = load_no_aliases(ibmi_tools_yaml) or {}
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


def _apply_learning(
    config: dict[str, Any],
    learning_name: str | None,
    enable_learning: bool | None,
) -> None:
    """Author ``config["learning"]`` from the Studio learning knobs, in place.

    Mirrors agno's StudioTools: a non-empty ``learning_name`` wires that
    registry machine (the caller validates the name) and ``""`` detaches;
    otherwise ``enable_learning`` turns the platform's shared machine on or
    off. Ixora never writes agno's zero-config ``learning: True`` — that
    would build a default machine on the component's own model outside the
    per-system namespace — so "on" always means the shared ``ixora`` machine.
    Whenever the call ends with learning wired, the legacy memory pair is
    dropped (both register ``update_user_memory``; the legacy tool would
    shadow the store's).
    """
    if learning_name is None and enable_learning is None:
        return
    if learning_name == "":
        config.pop("learning", None)
    if learning_name:
        config["learning"] = {"name": learning_name}
    elif enable_learning:
        config["learning"] = {"name": LEARNING_MACHINE_NAME}
    elif enable_learning is False:
        config.pop("learning", None)
    if config.get("learning"):
        for key in _LEGACY_MEMORY_KEYS:
            config.pop(key, None)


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
    learning_name: str | None,
    enable_learning: bool | None,
    metadata: dict[str, Any] | None,
    config_overrides: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """Assemble the ``/components`` ``config`` dict for a new agent.

    Starts from the base config (name/description/instructions/model/db/
    dependencies + the fixed ``_IBMI_TOOLS`` list), layers in each optional
    Studio-form knob only when it was provided (learning via
    :func:`_apply_learning`), then merges ``config_overrides`` last — after
    stripping ``_PROTECTED_CONFIG_KEYS`` so an override can't break the IBM i
    toolkit wiring. Returns ``(config, stripped_keys)``.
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
        # See _IBMI_TOOLS — serialized Functions tagged with their owning
        # toolkit; the registry rebinds them to the live Mapepire-backed toolkit.
        "tools": [dict(t) for t in _IBMI_TOOLS],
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
    _apply_learning(config, learning_name, enable_learning)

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
