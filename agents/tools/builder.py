"""Agent builder tools — create YAML tool files and register agent components.

The class-free config/validation helpers live in
:mod:`agents.tools.ibmi_studio_shared` (shared with the apply router and the
StudioTool-backed ``IBMiStudioTools``); this module keeps only the
``AgentBuilderTools`` Toolkit that wraps them.
"""

from __future__ import annotations

import inspect
import json
import logging
import uuid
from typing import Any

import httpx
import yaml
from agno.tools import Toolkit

from agents.config import DEFAULT_MODEL_ID, USER_TOOLS_DIR
from agents.tools.ibmi_studio_shared import (
    _AGENT_CONFIG_COMMON_MISTAKES,
    _AGENT_CONFIG_SECTIONS,
    _build_agent_config,
    _coerce_json_object,
    _COMMON_YAML_MISTAKES,
    _CURATED_MODELS,
    _IBMI_CLI_TOOLS,
    _PROTECTED_CONFIG_KEYS,
    _read_agent_yaml_scope,
    _render_schema_props,
    _resolve_model_dict,
    _SAFE_EXTRA_AGENT_KWARGS,
    _SCHEMA_PATH,
    _TOOLS_SCHEMA,
    _validate_tools_yaml,
    _YAML_TOOL_EXAMPLE,
)
from config import settings

logger = logging.getLogger(__name__)

_AGENTOS_URL = settings.auth.ixora_url

__all__ = [
    "AgentBuilderTools",
    # Re-exported for back-compat with importers that still reference these
    # names via ``agents.tools.builder`` (e.g. tests, tool_builder).
    "_build_agent_config",
    "_coerce_json_object",
    "_IBMI_CLI_TOOLS",
    "_PROTECTED_CONFIG_KEYS",
    "_read_agent_yaml_scope",
    "_resolve_model_dict",
    "_validate_tools_yaml",
]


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
