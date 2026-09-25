"""IBM i Studio toolkit — agno ``StudioTools`` with Db2-for-i tool authoring.

``IBMiStudioTools`` subclasses agno's ``StudioTools`` to reuse its registry-backed
component discovery, per-request rebuild, and draft/published versioning, while
overriding ``create_agent`` / ``edit_agent`` so every built agent carries the IBM
i toolkit, its per-agent tool scope, and (optionally) custom Db2-for-i SQL
tools authored as YAML and stored **in the component config** — version-
snapshotted and portable across hosts.

The overrides build the component ``config`` through the same
``agents.tools.ibmi_studio_shared`` helpers the manifest compiler
(``app.manifest.compile``) uses. Studio agents declare no profiles: their IBM
i tools run on the connection bound to the implicit ``default`` slot
(``ixora agents bind <id> <connection>``). An agent a manifest defines is not
edited here: it changes only through ``ixora agents apply``, as the HTTP
definition guard (``app.manifest.guard``) keeps it.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from agno.db.base import ComponentType
from agno.os.routers.components.components import _resolve_db_in_config
from agno.tools.studio import StudioTools

from agents.tools.ibmi_studio_shared import (
    _COMMON_YAML_MISTAKES,
    _CURATED_MODELS,
    _IBMI_TOOLS,
    _SCHEMA_PATH,
    _TOOLS_SCHEMA,
    _YAML_TOOL_EXAMPLE,
    _apply_learning,
    _build_agent_config,
    _build_dependencies,
    _canonicalize_tools_yaml,
    _render_schema_props,
    _resolve_model_dict,
)
from runtime.agents import is_manifest_managed
from runtime.models import default_model_id

logger = logging.getLogger(__name__)

# StudioTools discovery tools dropped from the IBM i surface:
#   list_tools / list_functions collide with IBMiToolkit.list_tools (YAML tools);
#   list_models returns bare registry ids, but our create/edit args expect the
#     'provider:model-id' form list_available_models surfaces;
#   list_knowledge / list_schemas feed create_agent(knowledge_name=,
#     output_schema_name=) arguments our override does not take.
_DROPPED_STUDIO_TOOLS: tuple[str, ...] = (
    "list_tools",
    "list_functions",
    "list_models",
    "list_knowledge",
    "list_schemas",
)


class IBMiStudioTools(StudioTools):
    """StudioTools specialized for authoring IBM i Db2-for-i database agents."""

    def __init__(self, registry: Any, *, db: Any = None, **kwargs: Any) -> None:
        # Force the agents-only, versioned profile regardless of caller kwargs.
        # add_instructions stays off: the shipped StudioTools prose names tools
        # we exclude and a draft-first lifecycle create_agent does not follow.
        for forced in (
            "create_agents",
            "create_teams",
            "create_workflows",
            "versions",
            "add_instructions",
        ):
            kwargs.pop(forced, None)

        # The IBM i authoring/discovery tools are registered AFTER super().__init__,
        # so hold back any confirmation gate on them — otherwise the Toolkit base
        # warns about a not-yet-registered tool. We restore the full list before
        # registering so register() still gates them.
        full_rct = list(kwargs.pop("requires_confirmation_tools", []) or [])
        post_init_names = {fn.__name__ for fn in self._post_init_tools()}
        kwargs["requires_confirmation_tools"] = [
            t for t in full_rct if t not in post_init_names
        ]
        # Drop the StudioTools discovery tools we replace (list_models uses a bare
        # id form; our list_available_* surface the provider:id form) or don't
        # want (list_tools/list_functions collide with IBMiToolkit; list_knowledge/
        # list_schemas serve create_agent args we don't expose). exclude_tools is
        # honored by the Toolkit base during the parent's registration pass.
        kwargs["exclude_tools"] = list(_DROPPED_STUDIO_TOOLS)
        super().__init__(
            registry=registry,
            db=db,
            create_agents=True,
            create_teams=False,
            create_workflows=False,
            versions=True,
            add_instructions=False,
            **kwargs,
        )
        self.requires_confirmation_tools = full_rct

        # Our SYNC create/edit overrides must be authoritative — drop the
        # inherited ASYNC variants (different signature) so AgentOS's async
        # runtime can't shadow the override with the parent's tool_names form.
        # (exclude_tools can't express this — it would drop the sync side too.)
        for name in ("create_agent", "edit_agent"):
            self.async_functions.pop(name, None)

        # Register the IBM i-specific authoring + discovery tools; register()
        # reads self.requires_confirmation_tools (restored above) for gating.
        for fn in self._post_init_tools():
            self.register(fn)

    def _post_init_tools(self) -> tuple[Any, ...]:
        """IBM i tools registered after super().__init__ (not in StudioTools)."""
        return (
            self.get_tool_yaml_schema,
            self.create_tool_yaml,
            self.get_agent_tools,
            self.list_available_toolsets,
            self.list_available_models,
            self.list_available_databases,
        )

    # ------------------------------------------------------------------
    # Component CRUD overrides (build config via the shared, router-aligned
    # helpers; never via Agent(...)+_component_to_dict, which would diverge).
    # ------------------------------------------------------------------

    def create_agent(  # type: ignore[override]
        self,
        name: str,
        instructions: str,
        model_id: str | None = None,
        toolsets: list[str] | None = None,
        ibmi_tools_yaml: str | None = None,
        db_id: str | None = None,
        description: str | None = None,
        learning_name: str | None = None,
        enable_learning: bool | None = None,
    ) -> str:
        """Create and publish a new IBM i database agent.

        Wires the IBM i CLI toolkit, scopes the agent to the chosen curated
        ``toolsets``, and (optionally) attaches custom Db2-for-i SQL tools
        authored as ``ibmi_tools_yaml`` — stored in the config and runnable
        immediately, no restart. Publish-on-create: the agent is live at once.

        Args:
            name: Display name; also the basis of the component id.
            instructions: System instructions for the new agent.
            model_id: ``provider:model-id`` (call ``list_available_models``).
            toolsets: Curated IBM i toolsets the agent may invoke via
                ``run_tool`` (call ``list_available_toolsets``).
            ibmi_tools_yaml: Optional custom SQL-tool YAML (validate first with
                ``create_tool_yaml``). Stored in the agent's config.
            db_id: Registry database id (call ``list_available_databases``).
            description: Optional human-readable description.
            learning_name: Exact name from ``list_learning``; wires that shared
                learning machine (per-system learnings, user memory).
            enable_learning: ``True`` wires the platform's default shared
                machine. A non-empty ``learning_name`` takes precedence.

        Returns:
            JSON ``{ok, status, id, stage, version}`` or an error envelope.
        """
        try:
            db = self._find_db(db_id)
            if db is None:
                return json.dumps(
                    {"ok": False, "error": f"Db not found: {db_id or 'default'}"}
                )

            model_dict, model_err = _resolve_model_dict(model_id or default_model_id())
            if model_dict is None:
                return json.dumps({"ok": False, "error": model_err})

            learning_err = self._check_learning_name(learning_name)
            if learning_err is not None:
                return json.dumps({"ok": False, "error": learning_err})

            toolsets = list(toolsets or [])
            ts_err = _validate_toolsets(toolsets)
            if ts_err is not None:
                return json.dumps({"ok": False, "error": ts_err})

            canonical: str | None = None
            if ibmi_tools_yaml:
                canonical, errors = _canonicalize_tools_yaml(ibmi_tools_yaml)
                if errors:
                    return json.dumps({"ok": False, "errors": errors})

            agent_id = self._unique_component_id(name, db)
            dependencies = _build_dependencies(
                agent_id, toolsets, ibmi_tools_yaml=canonical
            )
            config, _ = _build_agent_config(
                name=name,
                description=description or "",
                instructions=instructions,
                model_dict=model_dict,
                db_id=db.id,
                dependencies=dependencies,
                num_history_runs=None,
                add_history_to_context=None,
                session_state=None,
                add_session_state_to_context=None,
                enable_agentic_state=None,
                enable_agentic_memory=None,
                update_memory_on_run=None,
                learning_name=learning_name,
                enable_learning=enable_learning,
                metadata=None,
                config_overrides=None,
            )
            config = _resolve_db_in_config(config, db, None)

            _, config_row = db.create_component_with_config(
                component_id=agent_id,
                component_type=ComponentType.AGENT,
                name=name,
                description=description or "",
                metadata=None,
                config=config,
                stage="published",
            )
            logger.info("IBMiStudio created agent '%s' (published)", agent_id)
            return json.dumps(
                {
                    "ok": True,
                    "status": "created",
                    "id": agent_id,
                    "stage": "published",
                    "version": config_row.get("version"),
                }
            )
        except Exception as exc:  # noqa: BLE001 — surface to the LLM, never raise
            logger.exception("IBMiStudio create_agent failed")
            return json.dumps({"ok": False, "error": str(exc)})

    def edit_agent(  # type: ignore[override]
        self,
        agent_id: str,
        instructions: str | None = None,
        model_id: str | None = None,
        toolsets: list[str] | None = None,
        ibmi_tools_yaml: str | None = None,
        description: str | None = None,
        learning_name: str | None = None,
        enable_learning: bool | None = None,
    ) -> str:
        """Edit a built IBM i agent — sparse merge onto its current config.

        Pass only the fields that change; everything else is preserved. With
        versioning on, the edit is saved as a **draft** (call
        ``publish_component`` to promote it). Changing ``toolsets`` or
        ``ibmi_tools_yaml`` rebuilds the agent's tool scope; the fixed IBM i CLI
        toolkit list is never touched.

        Args:
            agent_id: Id of the agent to edit (see ``list_components``).
            instructions: New instructions. Omit to keep.
            model_id: New ``provider:model-id``. Omit to keep.
            toolsets: New curated-toolset selection. Omit to keep.
            ibmi_tools_yaml: New custom SQL-tool YAML (replaces existing).
                Omit to keep the current tools.
            description: New description. Omit to keep.
            learning_name: Exact name from ``list_learning``; ``""`` detaches.
            enable_learning: ``True`` wires the platform's default shared
                machine; ``False`` turns learning off. A non-empty
                ``learning_name`` takes precedence. Omit both to keep.

        Returns:
            JSON ``{ok, status, id, stage, version, changed_keys}`` or an error.
        """
        if self.db is None:
            return json.dumps({"ok": False, "error": "StudioTools has no db."})
        try:
            current = self.db.get_config(agent_id)
            if current is None:
                return json.dumps(
                    {"ok": False, "error": f"Agent not found: {agent_id}"}
                )
            cfg: dict[str, Any] = dict(current.get("config") or {})
            if is_manifest_managed(cfg.get("metadata")):
                return json.dumps(
                    {
                        "ok": False,
                        "error": f"{agent_id} is defined by a manifest; change "
                        "it with `ixora agents apply`.",
                    }
                )
            changed: list[str] = []

            learning_err = self._check_learning_name(learning_name)
            if learning_err is not None:
                return json.dumps({"ok": False, "error": learning_err})
            if learning_name is not None or enable_learning is not None:
                _apply_learning(cfg, learning_name, enable_learning)
                changed.append("learning")

            if instructions is not None:
                cfg["instructions"] = instructions
                changed.append("instructions")
            if description is not None:
                cfg["description"] = description
                changed.append("description")
            if model_id is not None:
                model_dict, model_err = _resolve_model_dict(model_id)
                if model_dict is None:
                    return json.dumps({"ok": False, "error": model_err})
                cfg["model"] = model_dict
                changed.append("model")

            if toolsets is not None or ibmi_tools_yaml is not None:
                cur_deps = cfg.get("dependencies") or {}
                if ibmi_tools_yaml is not None:
                    canonical, errors = _canonicalize_tools_yaml(ibmi_tools_yaml)
                    if errors:
                        return json.dumps({"ok": False, "errors": errors})
                else:
                    canonical = cur_deps.get("ibmi_tools")
                new_toolsets = (
                    toolsets
                    if toolsets is not None
                    else cur_deps.get("ibmi_toolsets", [])
                )
                ts_err = _validate_toolsets(list(new_toolsets))
                if ts_err is not None:
                    return json.dumps({"ok": False, "error": ts_err})
                cfg["dependencies"] = _build_dependencies(
                    agent_id, list(new_toolsets), ibmi_tools_yaml=canonical
                )
                changed.append("dependencies")

            # The fixed IBM i toolkit is not user-editable, so it is
            # re-stamped rather than carried over — that is what heals a
            # pre-agno-3.0 agent whose stored config still holds unresolvable
            # name-only tool dicts.
            cfg["tools"] = [dict(t) for t in _IBMI_TOOLS]

            stage = "draft" if self.enable_versions else "published"
            version = (
                self._latest_draft_version(agent_id) if self.enable_versions else None
            )
            result = self.db.upsert_config(
                component_id=agent_id,
                config=cfg,
                version=version,
                stage=stage,
                notes="edit via studio",
            )
            logger.info("IBMiStudio edited agent '%s' (stage=%s)", agent_id, stage)
            return json.dumps(
                {
                    "ok": True,
                    "status": "edited",
                    "id": agent_id,
                    "stage": stage,
                    "version": result.get("version"),
                    "changed_keys": changed,
                }
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("IBMiStudio edit_agent failed")
            return json.dumps({"ok": False, "error": str(exc)})

    def _check_learning_name(self, learning_name: str | None) -> str | None:
        """Error message when ``learning_name`` names no registry machine.

        ``None`` (omitted) and ``""`` (detach) need no lookup. Mirrors the
        parent's ``_resolve_registry_ref("learning", ...)`` — unknown and
        ambiguous names are refused so a published component never carries a
        reference that strict dispatch would then reject.
        """
        if not learning_name:
            return None
        _, err = self._resolve_registry_ref("learning", learning_name)
        if err is None:
            return None
        message = json.loads(err).get("error", {}).get("message") or err
        return f"{message} (call list_learning)"

    # ------------------------------------------------------------------
    # IBM i SQL-tool authoring + discovery
    # ------------------------------------------------------------------

    def get_tool_yaml_schema(self) -> str:
        """Return a readable reference for authoring SQL tool YAML.

        Call this BEFORE ``create_tool_yaml`` so you author against the real,
        live schema (``tools/sql-tools-config.schema.json``) instead of guessing.

        Returns:
            JSON with ``tool_fields`` / ``parameter_fields`` / ``security_fields``
            (each ``key → "type (required?) — description"``), a validated
            ``example``, and a ``common_mistakes`` list.
        """
        if not _TOOLS_SCHEMA:
            return json.dumps(
                {"ok": False, "error": f"SQL tools schema not found at {_SCHEMA_PATH}"}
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
                {"ok": False, "error": f"Schema structure unexpected: {exc}"}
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

    def create_tool_yaml(self, tools_yaml: str) -> str:
        """Validate authored SQL-tool YAML and return its canonical form.

        Does NOT persist anything — pass the returned ``yaml`` to
        ``create_agent`` / ``edit_agent`` as ``ibmi_tools_yaml`` to attach the
        tools to an agent (where they are stored in the agent's config). Call
        ``get_tool_yaml_schema`` first to author against the live schema.

        Args:
            tools_yaml: YAML string with one or more ``tools.<name>`` entries.

        Returns:
            JSON ``{ok, yaml, tools}`` with the canonical YAML + tool names, or
            ``{ok: false, errors: [...]}`` on validation failure.
        """
        canonical, errors = _canonicalize_tools_yaml(tools_yaml)
        if errors:
            return json.dumps({"ok": False, "errors": errors})
        import yaml

        data = yaml.safe_load(canonical or "") or {}
        tool_names = list((data.get("tools") or {}).keys())
        return json.dumps({"ok": True, "yaml": canonical, "tools": tool_names})

    def get_agent_tools(self, agent_id: str) -> str:
        """Return a built agent's stored custom SQL-tool YAML.

        Read the current tools before editing them: call this, modify the YAML,
        then pass the full replacement to ``edit_agent(ibmi_tools_yaml=...)``.

        Args:
            agent_id: Id of the agent (see ``list_components``).

        Returns:
            JSON ``{ok, id, yaml, toolsets}``; ``yaml`` is null for a
            toolset-only agent.
        """
        if self.db is None:
            return json.dumps({"ok": False, "error": "StudioTools has no db."})
        current = self.db.get_config(agent_id)
        if current is None:
            return json.dumps({"ok": False, "error": f"Agent not found: {agent_id}"})
        deps = (current.get("config") or {}).get("dependencies") or {}
        return json.dumps(
            {
                "ok": True,
                "id": agent_id,
                "yaml": deps.get("ibmi_tools"),
                "toolsets": deps.get("ibmi_toolsets", []),
            }
        )

    def list_available_toolsets(self) -> str:
        """List curated IBM i toolsets a new agent can be scoped to.

        Returns:
            JSON ``{ok, toolsets: [{name, tool_count, tools}, ...]}``.
        """
        from agents.utils.tools import get_toolsets, list_toolsets

        entries: list[dict[str, Any]] = []
        for name in sorted(list_toolsets()):
            try:
                tool_names = sorted(get_toolsets(name))
            except KeyError:
                tool_names = []
            entries.append(
                {"name": name, "tool_count": len(tool_names), "tools": tool_names}
            )
        return json.dumps({"ok": True, "toolsets": entries})

    def list_available_databases(self) -> str:
        """List registry databases a new agent can persist to.

        Returns:
            JSON ``{ok, databases: [{id, type}, ...]}``. Pass an ``id`` as
            ``db_id`` so paused (confirmation) runs persist and resume.
        """
        from registry.databases import create_db_entries

        entries = [
            {"id": getattr(db, "id", None), "type": type(db).__name__}
            for db in create_db_entries()
        ]
        return json.dumps({"ok": True, "databases": entries})

    def list_available_models(self) -> str:
        """List ``provider:model-id`` strings a new agent can use.

        Returns:
            JSON ``{ok, default, team_default, models: [{id, available,
            source}, ...]}``. Pass an ``id`` as ``model_id``.
        """
        from agents.config import PINNED_TEAM_MODEL_ID

        default = default_model_id()
        team_default = PINNED_TEAM_MODEL_ID or default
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
        except Exception as exc:  # pragma: no cover — best-effort registry read
            logger.warning("Could not enumerate registry models: %s", exc)
        _add(default, "default")
        _add(team_default, "team_default")
        for mid in _CURATED_MODELS:
            _add(mid, "curated")

        models = [
            {"id": mid, "available": _resolve_model_dict(mid)[1] is None, "source": src}
            for mid, src in candidates.items()
        ]
        return json.dumps(
            {
                "ok": True,
                "default": default,
                "team_default": team_default,
                "models": models,
            }
        )


def _validate_toolsets(toolsets: list[str]) -> str | None:
    """Return an error message if any toolset is unknown, else ``None``."""
    if not toolsets:
        return None
    from agents.utils.tools import list_toolsets

    available = list_toolsets()
    unknown = [ts for ts in toolsets if ts not in available]
    if unknown:
        return f"Unknown toolsets: {unknown}. Available: {sorted(available)}"
    return None
