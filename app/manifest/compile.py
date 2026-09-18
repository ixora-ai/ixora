"""Manifest v1 → agno component config.

:func:`compile_manifest` is pure and read-only: it validates a manifest against
the platform catalogs (toolsets, models, databases, knowledge bases, learning
machines), assembles the agno ``Agent`` config through the same helpers the
Studio agent uses (``agents.tools.ibmi_studio_shared``), and returns exactly the
body agno's native ``POST /components`` / ``POST /components/{id}/configs``
routes take. It never reads or writes components — the caller (the ``ixora``
CLI) does that through agno's routes, which own identity, ownership, link
resolution and compare-and-set.

With ``base`` (the component's current config) it performs a sparse merge:
only the manifest fields the caller set are applied onto ``base``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml
from agno.os.routers.components.components import _resolve_db_in_config
from agno.utils.string import validate_component_id

from agents.config import DEFAULT_MODEL_ID
from agents.tools.ibmi_studio_shared import (
    _IBMI_CLI_TOOLS,
    _LEGACY_MEMORY_KEYS,
    _PROTECTED_CONFIG_KEYS,
    _apply_learning,
    _build_agent_config,
    _canonicalize_tools_dict,
    _coerce_json_object,
    _derive_scope_from_yaml,
    _resolve_model_dict,
)
from app.manifest.schema import (
    API_VERSION,
    AgentManifest,
    CompiledComponent,
    CompileResolved,
    FileRef,
    ManifestTools,
    SkillRef,
)
from db import get_postgres_db
from learning import LEARNING_MACHINE_NAME

# agno Agent knobs the manifest routes through ``options`` and the shared
# builder accepts as named parameters; every other ``options`` key is a raw
# config override.
_KNOWN_OPTION_KEYS: tuple[str, ...] = (
    "num_history_runs",
    "add_history_to_context",
    "session_state",
    "add_session_state_to_context",
    "enable_agentic_state",
    "enable_agentic_memory",
    "update_memory_on_run",
)
# Learning is a top-level manifest field; refuse the raw knobs under options so
# a manifest has exactly one way to say it.
_LEARNING_OPTION_KEYS: tuple[str, ...] = (
    "learning_name",
    "enable_learning",
    "learning",
)


class ManifestError(ValueError):
    """A manifest that validates structurally but not against the platform."""

    def __init__(self, detail: str, status: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status = status


@dataclass
class CompileResult:
    component: CompiledComponent
    warnings: list[str] = field(default_factory=list)
    resolved: CompileResolved = field(default_factory=CompileResolved)


# ---------------------------------------------------------------------------
# Catalog validation
# ---------------------------------------------------------------------------


def _primary_db_id() -> str:
    return get_postgres_db().id


def _resolve_db_id(db: str | None) -> str:
    from registry.databases import create_db_entries

    db_id = db if db and db != "default" else _primary_db_id()
    available = [getattr(d, "id", None) for d in create_db_entries()]
    if db_id not in available:
        names = ", ".join(a for a in available if a)
        raise ManifestError(f"db: unknown database {db_id!r}. Available: {names}.")
    return db_id


def _validate_knowledge_name(name: str) -> None:
    from registry.databases import create_knowledge_entries

    available = [k.name for k in create_knowledge_entries()]
    if name not in available:
        names = ", ".join(a for a in available if a)
        raise ManifestError(
            f"knowledge: unknown knowledge base {name!r}. Available: {names}."
        )


def _validate_toolsets(toolsets: list[str]) -> None:
    from agents.utils.tools import list_toolsets

    available = list_toolsets()
    unknown = [ts for ts in toolsets if ts not in available]
    if unknown:
        raise ManifestError(
            f"tools.toolsets: unknown toolsets {', '.join(unknown)}. "
            f"Available: {', '.join(sorted(available))}."
        )


def _resolve_model(model: str | None) -> dict[str, Any]:
    model_id = model or DEFAULT_MODEL_ID
    provider, _, ident = model_id.partition(":")
    if not provider or not ident:
        raise ManifestError(f"model: {model_id!r} is not a 'provider:model-id' string.")
    model_dict, err = _resolve_model_dict(model_id)
    if model_dict is None:
        raise ManifestError(f"model: {err}")
    return model_dict


def _resolve_instructions(value: str | FileRef | None) -> str:
    if isinstance(value, FileRef):
        raise ManifestError(
            f"instructions: unresolved file reference {value.file!r}; the CLI "
            "reads the file and ships its contents."
        )
    return value or ""


def _learning_knobs(
    learning: bool | str | None,
) -> tuple[str | None, bool | None]:
    """Map the manifest's ``learning`` onto the shared builder's two knobs."""
    if learning is None:
        return None, None
    if isinstance(learning, bool):
        return None, learning
    if learning == "":
        return "", None
    if learning != LEARNING_MACHINE_NAME:
        raise ManifestError(
            f"learning: unknown learning machine {learning!r}. "
            f"Available: {LEARNING_MACHINE_NAME}."
        )
    return learning, None


def _split_options(
    options: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    options = options or {}
    misplaced = [k for k in _LEARNING_OPTION_KEYS if k in options]
    if misplaced:
        raise ManifestError(
            f"options: {', '.join(misplaced)} is not an option; use the "
            "top-level `learning` field."
        )
    known = {k: options[k] for k in _KNOWN_OPTION_KEYS if k in options}
    if known.get("enable_agentic_memory") and known.get("update_memory_on_run"):
        raise ManifestError(
            "options: enable_agentic_memory and update_memory_on_run are "
            "mutually exclusive."
        )
    overrides = {k: v for k, v in options.items() if k not in _KNOWN_OPTION_KEYS}
    overrides_c, err = _coerce_json_object(overrides, "options")
    if err is not None:
        raise ManifestError(err)
    session_state, err = _coerce_json_object(
        known.get("session_state"), "options.session_state"
    )
    if err is not None:
        raise ManifestError(err)
    if "session_state" in known:
        known["session_state"] = session_state or None
    return known, overrides_c or {}


def _check_exclusivity(config: dict[str, Any]) -> None:
    if config.get("learning") and any(config.get(k) for k in _LEGACY_MEMORY_KEYS):
        raise ManifestError(
            "learning and the legacy memory flags (enable_agentic_memory / "
            "update_memory_on_run) are mutually exclusive: both register "
            "update_user_memory."
        )


def _resolve_skills(
    refs: list[str | SkillRef] | None, scoped_user_id: str | None
) -> list[dict[str, Any]]:
    """Resolve manifest skill references to stored ``{id, name, version}`` markers.

    A name resolves to the latest version visible to the caller (owned rows
    shadow shared ones) and is pinned at compile time, so the agent keeps that
    version until it is re-applied. A ``{path}`` entry is a client-side form
    the CLI must push first.
    """
    if not refs:
        return []
    from skills.router import get_skills_store

    store = get_skills_store()
    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ref in refs:
        if isinstance(ref, str):
            name, version = ref, None
        elif ref.path:
            raise ManifestError(
                f"skills: unresolved path {ref.path!r}; the CLI pushes it with "
                "`ixora agents skills push` and rewrites the reference to a name."
            )
        else:
            name, version = str(ref.name), ref.version
        record = store.get(name, scoped_user_id=scoped_user_id, version=version)
        if record is None:
            pin = f" version {version}" if version is not None else ""
            raise ManifestError(
                f"skills: unknown skill {name!r}{pin}; push it with "
                "`ixora agents skills push <dir>` or check `ixora agents skills list`."
            )
        if record.name in seen:
            raise ManifestError(f"skills: {record.name!r} is listed twice.")
        seen.add(record.name)
        resolved.append(
            {"id": record.id, "name": record.name, "version": record.version}
        )
    return resolved


# ---------------------------------------------------------------------------
# Tools → dependencies
# ---------------------------------------------------------------------------


def _canonical_ibmi_yaml(tools: ManifestTools | None) -> tuple[str | None, int]:
    """Validate ``tools.ibmi`` and re-dump it as the canonical stored YAML."""
    if tools is None:
        return None, 0
    if tools.ibmi_files:
        raise ManifestError(
            f"tools.ibmi_files: unresolved file references "
            f"{', '.join(tools.ibmi_files)}; the CLI merges them into tools.ibmi."
        )
    if not tools.ibmi:
        return None, 0
    canonical, errors = _canonicalize_tools_dict({"tools": tools.ibmi})
    if errors:
        raise ManifestError("tools.ibmi: " + "; ".join(errors))
    return canonical, len(tools.ibmi)


def _dependencies(
    toolsets: list[str], ibmi_yaml: str | None, skills: list[dict[str, Any]]
) -> dict[str, Any]:
    """Per-component IBM i scope, same keys as ``_build_dependencies``.

    Custom tools live in the config (``ibmi_tools``) and the scope extras are
    derived from that string; a v1 manifest never reads the legacy on-disk
    ``user_tools/<id>/tools.yaml``.
    """
    deps: dict[str, Any]
    if not ibmi_yaml:
        deps = {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": [],
            "ibmi_extra_inventory": [],
        }
    else:
        extra_tools, extra_inventory = _derive_scope_from_yaml(
            yaml.safe_load(ibmi_yaml) or {}
        )
        deps = {
            "ibmi_toolsets": list(toolsets),
            "ibmi_extra_tools": extra_tools,
            "ibmi_extra_inventory": extra_inventory,
            "ibmi_tools": ibmi_yaml,
        }
    if skills:
        deps["skills"] = list(skills)
    return deps


# ---------------------------------------------------------------------------
# Compile
# ---------------------------------------------------------------------------


def _component_id(manifest: AgentManifest) -> str | None:
    if manifest.id is None:
        return None
    component_id = manifest.id.strip()
    problem = validate_component_id(component_id)
    if problem is not None:
        raise ManifestError(f"id: {problem}")
    return component_id


def _stamped_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    return {**(metadata or {}), "ixora": {"manifest_version": API_VERSION}}


def compile_manifest(
    manifest: AgentManifest,
    *,
    base: dict[str, Any] | None = None,
    scoped_user_id: str | None = None,
) -> CompileResult:
    """Compile a v1 manifest into a ``ComponentCreate`` body.

    Raises :class:`ManifestError` for anything the schema cannot catch: an
    unknown toolset, model, database, knowledge base or learning machine, an
    unresolved client-side file reference, or conflicting memory knobs.
    """
    if base is not None:
        return _compile_merge(manifest, base, scoped_user_id)
    return _compile_full(manifest, scoped_user_id)


def _compile_full(manifest: AgentManifest, scoped_user_id: str | None) -> CompileResult:
    name = (manifest.name or "").strip()
    if not name:
        raise ManifestError("name: required.")
    component_id = _component_id(manifest)
    db_id = _resolve_db_id(manifest.db)
    model_dict = _resolve_model(manifest.model)
    instructions = _resolve_instructions(manifest.instructions)

    toolsets = list(manifest.tools.toolsets) if manifest.tools else []
    _validate_toolsets(toolsets)
    ibmi_yaml, tools_written = _canonical_ibmi_yaml(manifest.tools)
    skills = _resolve_skills(manifest.skills, scoped_user_id)

    learning_name, enable_learning = _learning_knobs(manifest.learning)
    known, overrides = _split_options(manifest.options)
    if (learning_name or enable_learning) and any(
        known.get(k) for k in _LEGACY_MEMORY_KEYS
    ):
        raise ManifestError(
            "learning and options.enable_agentic_memory / update_memory_on_run "
            "are mutually exclusive: both register update_user_memory."
        )
    metadata, err = _coerce_json_object(manifest.metadata, "metadata")
    if err is not None:
        raise ManifestError(err)

    config, stripped = _build_agent_config(
        name=name,
        description=manifest.description or "",
        instructions=instructions,
        model_dict=model_dict,
        db_id=db_id,
        dependencies=_dependencies(toolsets, ibmi_yaml, skills),
        num_history_runs=known.get("num_history_runs"),
        add_history_to_context=known.get("add_history_to_context"),
        session_state=known.get("session_state"),
        add_session_state_to_context=known.get("add_session_state_to_context"),
        enable_agentic_state=known.get("enable_agentic_state"),
        enable_agentic_memory=known.get("enable_agentic_memory"),
        update_memory_on_run=known.get("update_memory_on_run"),
        learning_name=learning_name,
        enable_learning=enable_learning,
        metadata=metadata or None,
        config_overrides=overrides,
    )
    config = _resolve_db_in_config(config, get_postgres_db(), None)
    if manifest.knowledge:
        _validate_knowledge_name(manifest.knowledge)
        config["knowledge"] = {"name": manifest.knowledge}

    return CompileResult(
        component=CompiledComponent(
            component_id=component_id,
            name=name,
            description=manifest.description or "",
            metadata=_stamped_metadata(metadata),
            config=config,
            stage=manifest.stage or "published",
        ),
        warnings=[f"options.{k} ignored: protected key" for k in stripped],
        resolved=CompileResolved(
            model=manifest.model or DEFAULT_MODEL_ID,
            toolsets=toolsets,
            ibmi_tools=tools_written,
            skills=skills,
        ),
    )


def _compile_merge(
    manifest: AgentManifest, base: dict[str, Any], scoped_user_id: str | None
) -> CompileResult:
    """Sparse merge: apply only the fields the caller set onto ``base``."""
    provided = manifest.model_fields_set
    config: dict[str, Any] = dict(base)
    warnings: list[str] = []
    tools_written = 0
    component_id = _component_id(manifest)

    if "name" in provided:
        name = (manifest.name or "").strip()
        if not name:
            raise ManifestError("name: cannot be empty.")
        config["name"] = name
    if "description" in provided:
        config["description"] = manifest.description or ""
    if "instructions" in provided:
        config["instructions"] = _resolve_instructions(manifest.instructions)
    if "model" in provided and manifest.model:
        config["model"] = _resolve_model(manifest.model)
    if "db" in provided:
        config["db"] = {"id": _resolve_db_id(manifest.db)}
    if "knowledge" in provided:
        if manifest.knowledge:
            _validate_knowledge_name(manifest.knowledge)
            config["knowledge"] = {"name": manifest.knowledge}
        else:
            config.pop("knowledge", None)
    metadata: dict[str, Any] | None = base.get("metadata")
    if "metadata" in provided:
        metadata, err = _coerce_json_object(manifest.metadata, "metadata")
        if err is not None:
            raise ManifestError(err)
        config["metadata"] = metadata
    if "options" in provided:
        known, overrides = _split_options(manifest.options)
        for key, val in known.items():
            config[key] = val
        for key, val in overrides.items():
            if key in _PROTECTED_CONFIG_KEYS:
                warnings.append(f"options.{key} ignored: protected key")
                continue
            config[key] = val
    if "learning" in provided:
        learning_name, enable_learning = _learning_knobs(manifest.learning)
        _apply_learning(config, learning_name, enable_learning)
    if config.get("enable_agentic_memory") and config.get("update_memory_on_run"):
        raise ManifestError(
            "resulting config has both enable_agentic_memory and "
            "update_memory_on_run set — they are mutually exclusive."
        )
    _check_exclusivity(config)

    cur_deps = base.get("dependencies") or {}
    skills = (
        _resolve_skills(manifest.skills, scoped_user_id)
        if "skills" in provided
        else list(cur_deps.get("skills") or [])
    )
    if "tools" in provided:
        tools = manifest.tools or ManifestTools()
        toolset_fields = tools.model_fields_set
        toolsets = (
            list(tools.toolsets)
            if "toolsets" in toolset_fields
            else list(cur_deps.get("ibmi_toolsets", []))
        )
        _validate_toolsets(toolsets)
        if "ibmi" in toolset_fields or tools.ibmi_files:
            ibmi_yaml, tools_written = _canonical_ibmi_yaml(tools)
        else:
            ibmi_yaml = cur_deps.get("ibmi_tools")
        config["dependencies"] = _dependencies(toolsets, ibmi_yaml, skills)
    elif "skills" in provided:
        deps = dict(cur_deps)
        deps.pop("skills", None)
        if skills:
            deps["skills"] = skills
        config["dependencies"] = deps

    # The fixed IBM i CLI toolkit is not user-editable: re-stamped, never
    # carried over, so a stale stored tool list heals on the next update.
    config["tools"] = [dict(t) for t in _IBMI_CLI_TOOLS]
    config = _resolve_db_in_config(config, get_postgres_db(), None)

    deps = config.get("dependencies") or {}
    return CompileResult(
        component=CompiledComponent(
            component_id=component_id,
            name=str(config.get("name") or ""),
            description=str(config.get("description") or ""),
            metadata=_stamped_metadata(metadata),
            config=config,
            stage=manifest.stage or "published",
        ),
        warnings=warnings,
        resolved=CompileResolved(
            model=manifest.model if "model" in provided else None,
            toolsets=list(deps.get("ibmi_toolsets", [])),
            ibmi_tools=tools_written,
            skills=list(deps.get("skills") or []),
        ),
    )
