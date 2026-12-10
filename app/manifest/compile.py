"""Manifest v2 bundle → agno component config, definition, and digest.

:func:`compile_bundle` is read-only. It resolves the bundle's files, validates
the manifest against its own profile slots and the platform catalogs
(toolsets, knowledge bases, skills, toolkits), and returns:

- ``config`` — the agno ``Agent`` config :mod:`app.manifest.apply` stores as a
  published component version, assembled by the helpers the Studio agent uses
  (``agents.tools.ibmi_studio_shared``). ``dependencies`` carries the IBM i
  scope plus the slot wiring the toolkit reads at call time
  (``ibmi_profiles`` — a list, so slots keep the manifest's order through
  JSONB — ``ibmi_tool_profiles``, ``ibmi_default_profile``), the skill and
  toolkit markers the load hook attaches (``skills``, ``toolkits``), the
  Company opt-out it reads (``company: false``, stored only then), the file
  systems it attaches (``filesystem``, :mod:`filesystems.attach`), and
  ``metadata.ixora`` stamps the version (manifest, digest, git source, model
  preference). agno projects that metadata onto the component row, which is
  where the definition guard reads ``managed_by``. ``id`` is the agent's id,
  so the load hook knows it before agno sets it on the loaded agent.
- ``definition`` — the canonical normalized manifest: instructions inlined,
  tools merged with every tool's slot explicit, skills pinned to a version,
  and every skill and toolkit named with the scope (and, for a personal one,
  the person) its name resolved to for the applier.
  It is stored beside the config as ``ixora_definition`` (not in
  ``metadata``, which agno copies into every session and run) and is what the
  next apply compares against.
- ``digest`` — sha256 of the definition's canonical JSON. An equal digest means
  an apply has nothing to write.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from agno.os.routers.components.components import _resolve_db_in_config

from agents.config import DEFAULT_MODEL_ID
from agents.tools.ibmi.backends.mapepire import is_write_tool
from agents.tools.ibmi.envelope import PREFLIGHT_READ_ONLY_VIOLATION
from agents.tools.ibmi.preflight import require_read_only_sql
from agents.tools.ibmi_studio_shared import (
    _LEGACY_MEMORY_KEYS,
    _build_agent_config,
    _canonicalize_tools_dict,
    _coerce_json_object,
    _derive_scope_from_yaml,
    _resolve_model_dict,
)
from app.manifest.bundle import resolve_instructions, resolve_tools
from app.manifest.schema import (
    API_VERSION,
    API_VERSION_V3,
    AgentManifest,
    AgentManifestV3,
    Bundle,
    ManifestError,
    Profile,
    SkillRef,
    SkillUse,
    ToolkitRef,
    ToolkitUse,
)
from auth.principals import Principal
from db import get_postgres_db
from skills import secret_scan
from runtime.agents import MANAGED_BY, REFUSED_CONFIG_KEYS
from runtime.bindings import DEFAULT_SLOT
from runtime.models import MODEL_ROLES, catalog_model_ids

if TYPE_CHECKING:
    from app.manifest.v3 import Lowered

DEFINITION_KEY = "ixora_definition"

# agno Agent knobs the shared builder takes as named parameters; every other
# ``options`` key is a raw config override.
_KNOWN_OPTION_KEYS: tuple[str, ...] = (
    "num_history_runs",
    "add_history_to_context",
    "session_state",
    "add_session_state_to_context",
    "enable_agentic_state",
    "enable_agentic_memory",
    "update_memory_on_run",
)
# Keys a manifest says another way, so ``options`` cannot contradict them or
# overwrite what the compiler owns (the IBM i toolkit wiring and the stamp),
# and the keys no stored agent carries.
_REFUSED_OPTION_KEYS: dict[str, str] = {
    **dict.fromkeys(
        ("learning", "learning_name", "enable_learning"),
        "use the top-level `learning` field",
    ),
    **dict.fromkeys(
        (
            "name",
            "description",
            "instructions",
            "model",
            "reasoning_model",
            "followup_model",
            "knowledge",
            "metadata",
        ),
        "use the top-level field of that name",
    ),
    **dict.fromkeys(
        ("tools", "dependencies", "db", DEFINITION_KEY), "set by the compiler"
    ),
    **dict.fromkeys(REFUSED_CONFIG_KEYS, "a stored agent cannot set it"),
}


@dataclass(frozen=True)
class Compiled:
    agent_id: str
    config: dict[str, Any]
    definition: dict[str, Any]
    digest: str
    # Profile slots in the manifest's order (``definition`` sorts its keys).
    slots: list[str]
    warnings: list[str] = field(default_factory=list)
    # The toolkits the agent calls and the skills it reads, in the manifest's
    # order, with the scope each name resolved to.
    toolkits: list[ToolkitUse] = field(default_factory=list)
    skills: list[SkillUse] = field(default_factory=list)
    # The shared file store the agent attaches (``filesystem.store.name``).
    shared_store: str | None = None
    # An ixora/v3 manifest's sources and secrets (:mod:`app.manifest.v3`).
    v3: Lowered | None = None


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


# ---------------------------------------------------------------------------
# Catalog validation
# ---------------------------------------------------------------------------


def _validate_toolsets(toolsets: list[str]) -> None:
    from agents.utils.tools import list_toolsets

    available = list_toolsets()
    unknown = [name for name in toolsets if name not in available]
    if unknown:
        raise ManifestError(
            f"tools.toolsets: unknown toolsets {', '.join(unknown)}. "
            f"Available: {', '.join(sorted(available))}."
        )


def _validate_knowledge(name: str) -> str:
    """agno's name for the knowledge base ``name`` (a display name, or a
    created knowledge base's id): what the agent's config stores."""
    from knowledge.bases import available_names, resolve_name

    resolved = resolve_name(name)
    if resolved is None:
        raise ManifestError(
            f"knowledge: unknown knowledge base {name!r}. "
            f"Available: {', '.join(available_names())}."
        )
    return resolved


def _scoped(scope: str, owner: str | None) -> dict[str, Any]:
    """``{"scope"}``, with ``"owner"`` for a personal item."""
    return {"scope": scope, **({"owner": owner} if scope == "personal" else {})}


def _where(scope: str | None, person: str | None) -> str:
    """`` (personal: alice)``, `` (instance)``; ``""`` for no scope."""
    if scope is None:
        return ""
    return f" ({scope}: {person})" if scope == "personal" else f" ({scope})"


def _resolve_skills(
    refs: list[str | SkillRef], principal: Principal | None
) -> tuple[list[dict[str, Any]], list[SkillUse]]:
    """Resolve skill references to stored ``{id, name, version}`` markers and
    the scope each resolved to.

    A name resolves for the applier: their personal skill, else the instance
    one, else the builtin one, or only the reference's ``scope`` (without a
    principal: instance and builtin only). ``owner/name`` or ``{name, owner}``
    names a member's personal skill; a bare name never reaches another
    member's. A name is pinned to its latest version, so the agent keeps that
    version until a later apply moves it.
    """
    if not refs:
        return [], []
    from skills.router import get_skills_store

    store = get_skills_store()
    person = None if principal is None else principal.name
    markers: list[dict[str, Any]] = []
    uses: list[SkillUse] = []
    for ref in refs:
        if isinstance(ref, SkillRef) and ref.path:
            raise ManifestError(
                f"skills: unresolved path {ref.path!r}; the CLI pushes it with "
                "`ixora agents skills push` and sends the name instead."
            )
        if isinstance(ref, str):
            owner, _, bare = ref.rpartition("/")
            if "/" in ref and not (owner and bare):
                raise ManifestError(
                    f"skills: {ref!r} is neither a name nor owner/name."
                )
            ref = SkillRef(name=bare, owner=owner or None)
        name = str(ref.name)
        # An owner names that member's personal scope, never a fallback.
        whose = ref.owner or person
        scope = "personal" if ref.owner else ref.scope
        found = store.resolve(name, person=whose, scope=scope)
        record = (
            None
            if found is None
            else store.get(name, scope=found[0], owner=found[1], version=ref.version)
        )
        if record is None:
            pin = f" version {ref.version}" if ref.version is not None else ""
            where = _where(*found) if found else _where(scope, whose)
            raise ManifestError(
                f"skills: unknown skill {name!r}{pin}{where}; push it with "
                "`ixora agents skills push <dir>` or check `ixora agents skills list`."
            )
        if any(m["name"] == record.name for m in markers):
            raise ManifestError(f"skills: {record.name!r} is listed twice.")
        markers.append(
            {"id": record.id, "name": record.name, "version": record.version}
        )
        uses.append(
            SkillUse(
                name=record.name,
                scope=record.scope,
                owner=record.owner,
                version=record.version,
            )
        )
    return markers, uses


def _resolve_toolkits(
    refs: list[str | ToolkitRef], principal: Principal | None
) -> tuple[list[dict[str, Any]], list[ToolkitUse]]:
    """Resolve toolkit references to ``dependencies.toolkits`` markers and
    what each sends where.

    A name resolves for the applier: their personal toolkit, else the
    instance one, else the built-in one, or only the reference's ``scope``
    (without a principal: instance and built-in only). Nobody else's personal
    toolkit is ever a candidate. A reference only narrows: its
    ``include_tools`` stay within the toolkit's; for ``slack`` every name it
    lists must be one of the tools ``slack`` offers. The marker holds the
    toolkit's id, scope, and (for a personal one) owner, and the narrowing —
    never the URL or credentials.
    """
    if not refs:
        return [], []
    from toolkits.service import (
        SLACK,
        SLACK_ID,
        WEB,
        WEB_ID,
        ToolkitNotConfigured,
        ToolkitNotFound,
        get_toolkits_service,
        slack_tool_names,
    )

    service = get_toolkits_service()
    markers: list[dict[str, Any]] = []
    uses: list[ToolkitUse] = []
    for ref in refs:
        ref = ToolkitRef(name=ref) if isinstance(ref, str) else ref
        if any(m["name"] == ref.name for m in markers):
            raise ManifestError(f"toolkits: {ref.name!r} is listed twice.")
        try:
            toolkit = service.get(principal, ref.name, scope=ref.scope)
        except ToolkitNotFound:
            raise ManifestError(
                f"toolkits: unknown toolkit {ref.name!r}"
                f"{_where(ref.scope, None if principal is None else principal.name)}; "
                "add it with `ixora toolkits add` "
                "or check `ixora toolkits list`."
            ) from None
        except ToolkitNotConfigured as exc:
            raise ManifestError(f"toolkits: {exc}") from None
        scoped = _scoped(toolkit.scope, toolkit.owner)
        use = ToolkitUse(
            name=ref.name,
            scope=toolkit.scope,
            owner=toolkit.owner,
            host=toolkit.host,
            builtin=toolkit.builtin,
        )
        if ref.name == WEB and toolkit.builtin:
            if ref.model_fields_set - {"name", "scope"}:
                raise ManifestError(
                    f"toolkits: {WEB!r} is built in and takes no options."
                )
            markers.append({"id": WEB_ID, "name": WEB, **scoped})
            uses.append(use)
            continue
        if ref.name == SLACK and toolkit.builtin:
            offered = slack_tool_names()
            unknown = [
                tool
                for tool in dict.fromkeys(
                    [*(ref.include_tools or []), *ref.exclude_tools, *ref.confirm]
                )
                if tool not in offered
            ]
            if unknown:
                raise ManifestError(
                    f"toolkits: {SLACK!r} does not offer "
                    f"{', '.join(repr(tool) for tool in unknown)}; "
                    f"it offers {', '.join(offered)}."
                )
        for tool in ref.include_tools or []:
            if (
                toolkit.include_tools is not None and tool not in toolkit.include_tools
            ) or tool in toolkit.exclude_tools:
                raise ManifestError(
                    f"toolkits: {ref.name!r} does not offer {tool!r} "
                    "(include_tools may only narrow)."
                )
        markers.append(
            {
                "id": SLACK_ID if toolkit.builtin else str(toolkit.id),
                "name": ref.name,
                **scoped,
                "include_tools": ref.include_tools,
                "exclude_tools": ref.exclude_tools,
                "confirm": ref.confirm,
            }
        )
        uses.append(use)
    return markers, uses


def _filesystem(manifest: AgentManifest) -> tuple[dict[str, Any] | None, list[str]]:
    """``(dependencies.filesystem, warnings)``: the setting as the load hook
    reads it (:mod:`filesystems.attach`), ``None`` when it turns nothing on.

    A toolkit narrowed to a tool name the store registers is refused: agno
    keeps the first tool registered under a name, so the two would split the
    agent's reads and writes between them.
    """
    from agno.fs.toolkit import FileSystemTools

    from config import settings

    spec = manifest.filesystem
    marker: dict[str, Any] = {}
    warnings: list[str] = []
    if spec.company != "none":
        marker["company"] = spec.company
        if not settings.features.company:
            warnings.append(
                f"filesystem.company {spec.company!r}: Company is off on this "
                "instance (IXORA_COMPANY), so the agent gets no Company file tools."
            )
    if spec.store is not None:
        marker["store"] = spec.store.model_dump(exclude_none=True)
        store_tools = set(FileSystemTools.FULL_TOOLS)
        for ref in manifest.tools.toolkits:
            if isinstance(ref, str):
                continue
            clash = sorted(store_tools.intersection(ref.include_tools or []))
            if clash:
                raise ManifestError(
                    f"tools.toolkits: {ref.name!r} offers {', '.join(clash)}, "
                    "which the file store registers too; an agent with "
                    "filesystem.store holds no other file tools."
                )
    return marker or None, warnings


def _split_options(
    options: dict[str, Any], learning: bool | None, followup_model: str | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """``(builder knobs, raw config overrides)`` from ``options``."""
    refused = [key for key in options if key in _REFUSED_OPTION_KEYS]
    if refused:
        raise ManifestError(
            "options: "
            + "; ".join(
                f"{key} is not allowed ({_REFUSED_OPTION_KEYS[key]})" for key in refused
            )
        )
    # agno's FollowupConfig form carries its own model, which would run outside
    # the catalog, and agno refuses it beside a top-level followup_model.
    followups = options.get("followups")
    if isinstance(followups, dict) and (
        "model" in followups or followup_model is not None
    ):
        raise ManifestError(
            "options: followups as a mapping is not allowed with a model or "
            "beside `followup_model`; set the model with the top-level "
            "`followup_model` and the count with options.num_followups."
        )
    known = {key: options[key] for key in _KNOWN_OPTION_KEYS if key in options}
    if known.get("enable_agentic_memory") and known.get("update_memory_on_run"):
        raise ManifestError(
            "options: enable_agentic_memory and update_memory_on_run are "
            "mutually exclusive."
        )
    if learning and any(known.get(key) for key in _LEGACY_MEMORY_KEYS):
        raise ManifestError(
            "learning and options.enable_agentic_memory / update_memory_on_run "
            "are mutually exclusive: both register update_user_memory."
        )
    if "session_state" in known:
        session_state, err = _coerce_json_object(
            known["session_state"], "options.session_state"
        )
        if err is not None:
            raise ManifestError(err)
        known["session_state"] = session_state or None
    overrides = {k: v for k, v in options.items() if k not in _KNOWN_OPTION_KEYS}
    return known, overrides


_ROLE_OFF = {
    "reasoning_model": "the agent runs with no reasoning step",
    "followup_model": "the agent suggests no follow-up prompts",
}


def _roles(manifest: AgentManifest) -> list[str]:
    """Warnings for the model roles this instance's catalog does not have: such
    a role is switched off, never run on another model. A role in the catalog
    must resolve. The runtime resolves each role again when the agent loads
    (:func:`runtime.models.role_model`), so nothing is stored for it here."""
    warnings: list[str] = []
    hints = {role: hint for role in MODEL_ROLES if (hint := getattr(manifest, role))}
    catalog = catalog_model_ids() if hints else []
    for role, hint in hints.items():
        if hint not in catalog:
            warnings.append(
                f"{role} {hint!r} is not in this instance's catalog; {_ROLE_OFF[role]}."
            )
            continue
        _, err = _resolve_model_dict(hint)
        if err is not None:
            raise ManifestError(f"{role}: {err}")
    return warnings


def _model(hint: str | None) -> tuple[dict[str, Any], list[str]]:
    """``(stored model, warnings)``: the manifest's preference when this
    instance's catalog has it, else the instance default (D8). The runtime
    resolves the model again when the agent loads."""
    warnings: list[str] = []
    model_id = DEFAULT_MODEL_ID
    if hint is not None and hint in catalog_model_ids():
        model_id = hint
    elif hint is not None:
        warnings.append(
            f"model {hint!r} is not in this instance's catalog; the agent runs "
            "on the instance default unless `ixora agents set-model` overrides it."
        )
    model_dict, err = _resolve_model_dict(model_id)
    if model_dict is None:
        raise ManifestError(f"model: {err}")
    return model_dict, warnings


def _not_queries(tools: dict[str, dict[str, Any]]) -> list[str]:
    """A warning for each tool not declared a write whose statement is not one
    SELECT, WITH or VALUES: ``run_tool`` refuses it on every connection."""
    warnings: list[str] = []
    for name, tool in tools.items():
        if is_write_tool(tool):
            continue
        err = require_read_only_sql(str(tool["statement"]))
        if err is not None and err.code == PREFLIGHT_READ_ONLY_VIOLATION:
            warnings.append(
                f"tools.ibmi.{name}: run_tool runs only one SELECT, WITH or "
                "VALUES statement, so it will refuse this tool on every "
                "connection. Declare it `security.readOnly: false` to run it "
                "through run_write_tool, which asks the user to confirm each call."
            )
    return warnings


# ---------------------------------------------------------------------------
# Profile slots
# ---------------------------------------------------------------------------


def _profiles(manifest: AgentManifest, implicit: bool = True) -> dict[str, Profile]:
    """The declared slots; with none, the implicit ``default`` (unless an
    ixora/v3 agent has no ibmi source: then it has no slot at all)."""
    if manifest.profiles or not implicit:
        return dict(manifest.profiles)
    return {DEFAULT_SLOT: Profile()}


def _slot_tools(
    manifest: AgentManifest,
    tools: dict[str, dict[str, Any]],
    slots: list[str],
) -> tuple[str | None, dict[str, dict[str, Any]]]:
    """``(default slot, tools with their slot explicit)``.

    The default slot is ``tools.profile``, else the only slot. Every tool runs
    under its own ``profile:`` or the default; with several slots and no
    default, a tool must name its slot.
    """
    declared = ", ".join(slots)
    default = manifest.tools.profile
    if default is not None and default not in slots:
        raise ManifestError(
            f"tools.profile: {default!r} is not a declared profile ({declared})."
        )
    if default is None and len(slots) == 1:
        default = slots[0]
    slotted: dict[str, dict[str, Any]] = {}
    for name, tool in tools.items():
        slot = tool.get("profile") or default
        if slot is None:
            raise ManifestError(
                f"tools: {name!r} has no profile; set `profile:` on it or "
                f"`tools.profile` ({declared})."
            )
        if slot not in slots:
            raise ManifestError(
                f"tools: {name!r} names profile {slot!r}, which is not declared "
                f"({declared})."
            )
        if not tool.get("statement"):
            raise ManifestError(f"tools: {name!r} has no statement.")
        slotted[name] = {**tool, "profile": slot}
    if manifest.tools.toolsets and default is None:
        raise ManifestError(
            "tools.toolsets: set `tools.profile` to choose the profile the "
            f"toolsets run under ({declared})."
        )
    return default, slotted


# ---------------------------------------------------------------------------
# Compile
# ---------------------------------------------------------------------------


def _refuse_secrets(instructions: str, description: str | None) -> None:
    """Refuse a credential or a password in text every reader of the agent
    sees (and every run sends to the model): :mod:`skills.secret_scan`."""
    findings = secret_scan.scan(
        {"instructions": instructions, "description": description or ""}
    )
    if findings:
        raise ManifestError(
            "a credential or password is not stored in an agent definition: "
            + "; ".join(str(f) for f in findings)
            + ". Keep secrets in the vault (connections, toolkits, `ixora secrets set`)."
        )


def compile_bundle(bundle: Bundle, *, principal: Principal | None = None) -> Compiled:
    """Compile a bundle as ``principal`` (the applier); raises
    :class:`ManifestError` for anything the schema cannot catch (a missing
    file, an undeclared slot, an unknown toolset, skill, toolkit or knowledge
    base, a toolkit the applier may not use, conflicting options).

    An ixora/v3 manifest is lowered onto the same compiler
    (:func:`app.manifest.v3.lower`), after the bundle's ``connections``
    remap its sources and each named source resolves for ``principal``; its
    definition adds ``sources`` (a named source with its connection's id,
    so the digest covers it) and ``toolbox``, and its config
    ``dependencies.sources`` and, when a source runs on Toolbox,
    ``dependencies.toolbox``."""
    if isinstance(bundle.manifest, AgentManifestV3):
        from app.manifest.v3 import lower, remap
        from sources.service import resolve_sources

        manifest = remap(bundle.manifest, bundle.connections)
        lowered = lower(manifest, bundle.files, resolve_sources(manifest, principal))
        return _compile(lowered.manifest, bundle, principal, lowered)
    if bundle.secrets or bundle.pins or bundle.connections or bundle.confirm_lend:
        raise ManifestError(
            "secrets, pins, connections and confirm_lend belong to an ixora/v3 "
            "manifest's sources; an ixora/v2 agent runs on connections bound "
            "with `ixora agents bind`."
        )
    return _compile(bundle.manifest, bundle, principal, None)


def _compile(
    manifest: AgentManifest,
    bundle: Bundle,
    principal: Principal | None,
    v3: Lowered | None,
) -> Compiled:
    """Compile a v2 manifest (or the v2 part of a lowered v3 one)."""
    instructions = resolve_instructions(manifest.instructions, bundle.files)
    _refuse_secrets(instructions, manifest.description)
    profiles = _profiles(manifest, implicit=v3 is None or v3.ibmi)
    default_slot, tools = _slot_tools(
        manifest, resolve_tools(manifest.tools, bundle.files), list(profiles)
    )
    ibmi_yaml: str | None = None
    if tools:
        ibmi_yaml, errors = _canonicalize_tools_dict({"tools": tools})
        if errors:
            # Files were validated on their own; what is left is inline tools.
            # Each error is a path and its message; the last may say there
            # are more, which is not a path.
            raise ManifestError(
                "; ".join(
                    f"tools.ibmi.{e.removeprefix('tools.')}"
                    if e.startswith("tools.")
                    else e
                    for e in errors
                )
            )
    toolsets = list(manifest.tools.toolsets)
    _validate_toolsets(toolsets)
    knowledge = _validate_knowledge(manifest.knowledge) if manifest.knowledge else None
    skills, skill_uses = _resolve_skills(manifest.skills, principal)
    toolkits, toolkit_uses = _resolve_toolkits(manifest.tools.toolkits, principal)
    known, overrides = _split_options(
        manifest.options, manifest.learning, manifest.followup_model
    )
    if "ixora" in manifest.metadata:
        raise ManifestError("metadata: the key `ixora` is reserved.")

    definition: dict[str, Any] = json.loads(
        canonical_json(
            {
                "apiVersion": API_VERSION if v3 is None else API_VERSION_V3,
                "kind": "Agent",
                "id": manifest.id,
                "name": manifest.name,
                "description": manifest.description,
                "instructions": instructions,
                "model": manifest.model,
                # Written only when set, so a manifest without them keeps the
                # digest it had before the roles existed.
                **{
                    role: getattr(manifest, role)
                    for role in MODEL_ROLES
                    if getattr(manifest, role) is not None
                },
                "profiles": {slot: p.model_dump() for slot, p in profiles.items()},
                "tools": {
                    "profile": default_slot,
                    "toolsets": toolsets,
                    "ibmi": tools,
                    "toolkits": [
                        {
                            "name": t["name"],
                            **_scoped(t["scope"], t.get("owner")),
                            "include_tools": (
                                None
                                if t.get("include_tools") is None
                                else sorted(t["include_tools"])
                            ),
                            "exclude_tools": sorted(t.get("exclude_tools", [])),
                            "confirm": sorted(t.get("confirm", [])),
                        }
                        for t in toolkits
                    ],
                },
                "skills": [
                    {
                        "name": use.name,
                        "version": use.version,
                        **_scoped(use.scope, use.owner),
                    }
                    for use in skill_uses
                ],
                "knowledge": manifest.knowledge,
                "learning": manifest.learning,
                "options": manifest.options,
                "metadata": manifest.metadata,
                # Only the opt-out is written: a manifest that keeps the
                # Company tools compiles to the digest it had without the field.
                **({} if manifest.company else {"company": False}),
                # Written only when set, so an agent without file systems
                # keeps the digest it had before the field.
                **(
                    {"filesystem": filesystem}
                    if (filesystem := manifest.filesystem.model_dump(exclude_none=True))
                    != {"company": "none"}
                    else {}
                ),
                # An ixora/v3 agent's sources and Toolbox tools.
                **({} if v3 is None else v3.definition),
            }
        )
    )
    digest = hashlib.sha256(canonical_json(definition).encode()).hexdigest()

    model_dict, warnings = _model(manifest.model)
    if v3 is not None:
        warnings += v3.warnings
    file_marker, file_warnings = _filesystem(manifest)
    warnings += file_warnings
    warnings += _roles(manifest)
    warnings += _not_queries(tools)
    extra_tools, extra_inventory = _derive_scope_from_yaml({"tools": tools})
    dependencies: dict[str, Any] = {
        "ibmi_toolsets": toolsets,
        "ibmi_extra_tools": extra_tools,
        "ibmi_extra_inventory": extra_inventory,
        "ibmi_profiles": [
            {"name": slot, **definition["profiles"][slot]} for slot in profiles
        ],
        "ibmi_tool_profiles": {name: tool["profile"] for name, tool in tools.items()},
    }
    if ibmi_yaml:
        dependencies["ibmi_tools"] = ibmi_yaml
    if default_slot is not None:
        dependencies["ibmi_default_profile"] = default_slot
    if skills:
        dependencies["skills"] = skills
    if toolkits:
        dependencies["toolkits"] = toolkits
    if not manifest.company:
        dependencies["company"] = False
    if file_marker is not None:
        dependencies["filesystem"] = file_marker
    if v3 is not None:
        # Each source's connection and effective access: what the runtime
        # reads (an inline source's connection id is filled in by apply).
        dependencies["sources"] = v3.dependencies()
    if v3 is not None and v3.toolbox is not None:
        dependencies["toolbox"] = v3.toolbox

    stamp = {
        "manifest": API_VERSION if v3 is None else API_VERSION_V3,
        "managed_by": MANAGED_BY,
        "digest": digest,
        "source": bundle.source.model_dump(),
        "model_hint": manifest.model,
    }
    config, _ = _build_agent_config(
        name=manifest.name,
        description=manifest.description or "",
        instructions=instructions,
        model_dict=model_dict,
        db_id=get_postgres_db().id,
        dependencies=dependencies,
        num_history_runs=known.get("num_history_runs"),
        add_history_to_context=known.get("add_history_to_context"),
        session_state=known.get("session_state"),
        add_session_state_to_context=known.get("add_session_state_to_context"),
        enable_agentic_state=known.get("enable_agentic_state"),
        enable_agentic_memory=known.get("enable_agentic_memory"),
        update_memory_on_run=known.get("update_memory_on_run"),
        learning_name=None,
        enable_learning=manifest.learning,
        metadata={**manifest.metadata, "ixora": stamp},
        config_overrides=overrides,
    )
    config = _resolve_db_in_config(config, get_postgres_db(), None)
    if v3 is not None:
        # An ixora/v3 agent carries only the built-in IBM i tools its
        # prebuilt entry and its YAML tools attach (none without an ibmi
        # source, so no slot to bind).
        config["tools"] = [
            t
            for t in config.get("tools") or []
            if t.get("toolkit") != "ibmi" or t.get("name") in v3.ibmi_tools
        ]
    config["id"] = manifest.id
    if knowledge:
        config["knowledge"] = {"name": knowledge}
    config[DEFINITION_KEY] = definition
    return Compiled(
        agent_id=manifest.id,
        config=config,
        definition=definition,
        digest=digest,
        slots=list(profiles),
        warnings=warnings,
        toolkits=toolkit_uses,
        skills=skill_uses,
        shared_store=(
            store.name
            if (store := manifest.filesystem.store) is not None
            and store.scope == "shared"
            else None
        ),
        v3=v3,
    )
