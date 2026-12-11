"""Manifest bundle → agno component config, definition, and digest.

:func:`compile_bundle` is read-only. It resolves the bundle's files, checks the
manifest's sources and tools (:func:`app.manifest.v3.check`) and the platform
catalogs (toolsets, knowledge bases, skills, toolkits), and returns:

- ``config`` — the agno ``Agent`` config :mod:`app.manifest.apply` stores as a
  published component version, assembled by the helpers the Studio agent uses
  (``agents.tools.ibmi_studio_shared``). ``dependencies`` carries the IBM i
  scope plus where each IBM i tool runs (``ibmi_tool_sources``, and
  ``ibmi_default_source`` for the built-in tools and the toolsets), each
  source's connection and access (``sources``), the Toolbox sources and tools
  (``toolbox``), the skill and toolkit markers the load hook attaches
  (``skills``, ``toolkits``), the Company opt-out it reads (``company:
  false``, stored only then), the file systems it attaches (``filesystem``,
  :mod:`filesystems.attach`, always written: by default the Company files
  read_write and the shared ``notes`` store), the tools whose large results
  are stored (``offload``, :mod:`filesystems.offload`, only when one is), and
  ``metadata.ixora`` stamps the version
  (manifest, digest, git source, model preference). agno projects that
  metadata onto the component row, which is where the definition guard reads
  ``managed_by``. ``id`` is the agent's id, so the load hook knows it before
  agno sets it on the loaded agent.
- ``definition`` — the canonical normalized manifest: instructions inlined,
  tool files merged, each named source with the connection it resolved to,
  each ibmi source's ``requires`` in full, skills pinned to a version, and
  every skill and toolkit named with the scope (and, for a personal one, the
  person) its name resolved to for the applier. It is stored beside the
  config as ``ixora_definition`` (not in ``metadata``, which agno copies into
  every session and run) and is what the next apply compares against.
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
from app.manifest.bundle import resolve_instructions
from app.manifest.schema import (
    API_VERSION_V3,
    AgentManifestV3,
    Bundle,
    ManifestError,
    OffloadSpec,
    SkillRef,
    SkillUse,
    StoreSpec,
    ToolkitRef,
    ToolkitUse,
)
from auth.principals import Principal
from db import get_postgres_db
from skills import secret_scan
from runtime.agents import MANAGED_BY, REFUSED_CONFIG_KEYS
from runtime.models import MODEL_ROLES, catalog_model_ids

if TYPE_CHECKING:
    from app.manifest.v3 import Checked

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
    # The sources and tools the manifest's checks split out
    # (:mod:`app.manifest.v3`).
    v3: Checked
    warnings: list[str] = field(default_factory=list)
    # The toolkits the agent calls and the skills it reads, in the manifest's
    # order, with the scope each name resolved to.
    toolkits: list[ToolkitUse] = field(default_factory=list)
    skills: list[SkillUse] = field(default_factory=list)
    # The shared file store the agent attaches (``filesystem.store.name``).
    shared_store: str | None = None

    @property
    def ibmi_sources(self) -> list[str]:
        """The ibmi sources, in the manifest's order."""
        return [n for n, s in self.v3.sources.items() if s.engine == "ibmi"]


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
            f"prebuilt: unknown toolsets {', '.join(unknown)}. "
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


def _filesystem(manifest: AgentManifestV3) -> tuple[dict[str, Any], list[str]]:
    """``(dependencies.filesystem, warnings)``: the setting as the load hook
    reads it (:mod:`filesystems.attach`), defaults included.

    A toolkit narrowed to a tool name the store registers is refused: agno
    keeps the first tool registered under a name, so the two would split the
    agent's reads and writes between them. The default store gives way
    instead: it is left off, with a warning. Likewise the "Company is off"
    warning is for a written ``company`` only.
    """
    from agno.fs.toolkit import FileSystemTools

    from config import settings

    spec = manifest.filesystem
    written = spec.model_fields_set
    # ``company: none`` is left out of the marker, as the load hook reads it.
    marker: dict[str, Any] = {} if spec.company == "none" else {"company": spec.company}
    warnings: list[str] = []
    if (
        spec.company != "none"
        and "company" in written
        and not settings.features.company
    ):
        warnings.append(
            f"filesystem.company {spec.company!r}: Company is off on this "
            "instance (IXORA_COMPANY), so the agent gets no Company file tools."
        )
    # The schema turns a written ``none`` into None, so a store is a StoreSpec.
    store = spec.store if isinstance(spec.store, StoreSpec) else None
    if store is not None:
        store_tools = set(FileSystemTools.FULL_TOOLS)
        clash = next(
            (
                (ref.name, sorted(store_tools.intersection(ref.include_tools or [])))
                for ref in manifest.toolkits
                if not isinstance(ref, str)
                and store_tools.intersection(ref.include_tools or [])
            ),
            None,
        )
        if clash is None:
            marker["store"] = store.model_dump(exclude_none=True)
        elif "store" in written:
            raise ManifestError(
                f"toolkits: {clash[0]!r} offers {', '.join(clash[1])}, "
                "which the file store registers too; an agent with "
                "filesystem.store holds no other file tools."
            )
        else:
            warnings.append(
                f"toolkits: {clash[0]!r} offers {', '.join(clash[1])}, which "
                f"the default file store {store.name!r} registers too, so "
                "the agent gets no file store. Write filesystem.store: none to "
                "say so."
            )
    return marker, warnings


def _offload(
    manifest: AgentManifestV3, tools: dict[str, bool], yaml_tools: dict[str, bool]
) -> tuple[dict[str, Any] | None, list[str]]:
    """``(dependencies.offload, warnings)``: the tools whose large results are
    stored, as :func:`filesystems.offload.store_for` reads it, or None when
    no tool offloads. ``tools`` and ``yaml_tools`` hold each tool's own
    setting (:attr:`app.manifest.v3.Checked.offload` and ``yaml_offload``)."""
    agent = manifest.offload
    if agent is False:
        named = sorted({n for n, on in [*tools.items(), *yaml_tools.items()] if on})
        warnings = (
            [
                f"offload: false turns offloading off for every tool, "
                f"{', '.join(named)} included."
            ]
            if named
            else []
        )
        return None, warnings
    default = agent is not None
    differ = sorted(n for n, on in tools.items() if on != default)
    yaml_differ = sorted(n for n, on in yaml_tools.items() if on != default)
    if not default and not differ and not yaml_differ:
        return None, []
    if manifest.options.get("compress_tool_results"):
        raise ManifestError(
            "offload and options.compress_tool_results cannot be on together: "
            "compression rewrites the tool results that point to stored ones."
        )
    marker: dict[str, Any] = {
        "default": default,
        "tools": differ,
        "yaml_tools": yaml_differ,
    }
    if isinstance(agent, OffloadSpec):
        if agent.threshold_chars is not None:
            marker["threshold_chars"] = agent.threshold_chars
        if agent.ttl_seconds is not None:
            marker["ttl_seconds"] = agent.ttl_seconds
    return marker, []


def _learning(manifest: AgentManifestV3) -> bool | str:
    """The manifest's ``learning``, or its default when left out: ``true``,
    except ``false`` beside the legacy memory options and ``shared`` for an id
    with ``.`` (see :func:`_learning_mode`). A written value is checked as
    written."""
    if manifest.learning is not None:
        return manifest.learning
    if any(manifest.options.get(key) for key in _LEGACY_MEMORY_KEYS):
        return False
    return "shared" if "." in manifest.id else True


def _split_options(
    options: dict[str, Any], learning: bool | str | None, followup_model: str | None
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


def _learning_mode(agent_id: str, value: bool | str) -> str | None:
    """The stored learning mode of ``learning`` (``true`` is ``own``), or
    ``None`` when it is off. Own namespaces write each ``_`` of the id as
    ``.`` (``learning.namespaces``), so an id with ``.`` is refused for a mode
    that has one."""
    if not value:
        return None
    mode = "own" if value is True else str(value)
    if mode != "shared" and "." in agent_id:
        raise ManifestError(
            f"learning: {'true' if value is True else value} needs an agent id "
            f"without '.', and {agent_id!r} has one: rename the agent or use "
            "learning: shared."
        )
    return mode


_ROLE_OFF = {
    "reasoning_model": "the agent runs with no reasoning step",
    "followup_model": "the agent suggests no follow-up prompts",
}


def _roles(manifest: AgentManifestV3) -> list[str]:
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
    """A warning for each ibmi-sql tool without ``confirm: true`` whose
    statement is not one SELECT, WITH or VALUES: ``run_tool`` refuses it on
    every connection."""
    warnings: list[str] = []
    for name, tool in tools.items():
        if is_write_tool(tool):
            continue
        err = require_read_only_sql(str(tool["statement"]))
        if err is not None and err.code == PREFLIGHT_READ_ONLY_VIOLATION:
            warnings.append(
                f"tools.{name}: the statement changes data or calls a "
                "procedure, and without confirm: true the IBM i refuses it at "
                "run time."
            )
    return warnings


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
    file, a tool on an undeclared source, an unknown toolset, skill, toolkit
    or knowledge base, a toolkit the applier may not use, conflicting
    options).

    The bundle's ``connections`` first remap the manifest's sources, and each
    named source resolves for ``principal``; the definition records a named
    source with its connection's id, so the digest covers it."""
    from app.manifest.v3 import check, remap
    from sources.service import resolve_sources

    manifest = remap(bundle.manifest, bundle.connections)
    checked = check(manifest, bundle.files, resolve_sources(manifest, principal))
    instructions = resolve_instructions(manifest.instructions, bundle.files)
    _refuse_secrets(instructions, manifest.description)
    tools = checked.ibmi_yaml
    ibmi_yaml: str | None = None
    if tools:
        ibmi_yaml, errors = _canonicalize_tools_dict({"tools": tools})
        if errors:
            # Each error is a path and its message; the last may say there
            # are more, which is not a path.
            raise ManifestError(
                "; ".join(
                    f"tools.{e.removeprefix('tools.')}" if e.startswith("tools.") else e
                    for e in errors
                )
            )
    toolsets = checked.toolsets
    knowledge = _validate_knowledge(manifest.knowledge) if manifest.knowledge else None
    skills, skill_uses = _resolve_skills(manifest.skills, principal)
    toolkits, toolkit_uses = _resolve_toolkits(manifest.toolkits, principal)
    learning_value = _learning(manifest)
    known, overrides = _split_options(
        manifest.options, learning_value, manifest.followup_model
    )
    learning = _learning_mode(manifest.id, learning_value)
    file_marker, file_warnings = _filesystem(manifest)
    offload_marker, offload_warnings = _offload(
        manifest, checked.offload, checked.yaml_offload
    )
    if "ixora" in manifest.metadata:
        raise ManifestError("metadata: the key `ixora` is reserved.")

    definition: dict[str, Any] = json.loads(
        canonical_json(
            {
                "apiVersion": API_VERSION_V3,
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
                "skills": [
                    {
                        "name": use.name,
                        "version": use.version,
                        **_scoped(use.scope, use.owner),
                    }
                    for use in skill_uses
                ],
                "knowledge": manifest.knowledge,
                # The effective values, defaults included.
                "learning": learning_value,
                "options": manifest.options,
                "metadata": manifest.metadata,
                # Only the opt-out is written: a manifest that keeps the
                # Company tools compiles to the digest it had without the field.
                **({} if manifest.company else {"company": False}),
                # Only when on: an agent without it keeps its digest.
                **({"allow_override": True} if manifest.allow_override else {}),
                "filesystem": file_marker,
                # Only when written: an agent without it keeps its digest.
                **(
                    {}
                    if manifest.offload is None
                    else {
                        "offload": (
                            manifest.offload
                            if isinstance(manifest.offload, bool)
                            else manifest.offload.model_dump(exclude_none=True)
                        )
                    }
                ),
                # The sources, the Toolbox tools and, with an ibmi source,
                # its requires and its IBM i tools.
                **checked.definition,
            }
        )
    )
    digest = hashlib.sha256(canonical_json(definition).encode()).hexdigest()

    model_dict, warnings = _model(manifest.model)
    warnings += checked.warnings
    warnings += file_warnings
    warnings += offload_warnings
    warnings += _roles(manifest)
    warnings += _not_queries(tools)
    extra_tools, extra_inventory = _derive_scope_from_yaml({"tools": tools})
    dependencies: dict[str, Any] = {
        "ibmi_toolsets": toolsets,
        "ibmi_extra_tools": extra_tools,
        "ibmi_extra_inventory": extra_inventory,
        # Where each IBM i tool runs (runtime.resolve).
        "ibmi_tool_sources": checked.ibmi_tool_sources,
        "ibmi_default_source": checked.ibmi_default_source,
        # Each source's connection and effective access: what the runtime
        # reads (an inline source's connection id is filled in by apply).
        "sources": checked.dependencies(),
        # Whether a person may name other connections for one run
        # (runtime.override).
        "allow_override": manifest.allow_override,
    }
    if ibmi_yaml:
        dependencies["ibmi_tools"] = ibmi_yaml
    if skills:
        dependencies["skills"] = skills
    if toolkits:
        dependencies["toolkits"] = toolkits
    if not manifest.company:
        dependencies["company"] = False
    dependencies["filesystem"] = file_marker
    if checked.toolbox is not None:
        dependencies["toolbox"] = checked.toolbox
    if offload_marker is not None:
        # Which tools' large results are stored (filesystems.offload).
        dependencies["offload"] = offload_marker
    if learning is not None:
        # Which learning machine the agent runs (app._agent_load).
        dependencies["learning"] = learning

    stamp = {
        "manifest": API_VERSION_V3,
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
        enable_learning=learning is not None,
        metadata={**manifest.metadata, "ixora": stamp},
        config_overrides=overrides,
    )
    config = _resolve_db_in_config(config, get_postgres_db(), None)
    # The agent carries only the built-in IBM i tools its prebuilt entry and
    # its YAML tools attach (none without an ibmi source).
    config["tools"] = [
        t
        for t in config.get("tools") or []
        if t.get("toolkit") != "ibmi" or t.get("name") in checked.ibmi_tools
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
        v3=checked,
        warnings=warnings,
        toolkits=toolkit_uses,
        skills=skill_uses,
        shared_store=(
            store["name"]
            if (store := file_marker.get("store")) and store["scope"] == "shared"
            else None
        ),
    )
