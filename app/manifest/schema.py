"""The pydantic schema for an agent manifest (``ixora/v3``): the front matter of
an ``agent.md``, or an ``agent.yaml``.

The manifest is an input format. The CLI sends it with the files it references
as one bundle (:class:`Bundle`); :mod:`app.manifest.compile` turns the bundle
into an agno component config and :mod:`app.manifest.apply` stores that as a
published component version. A schema change here is a compiler change, never
a data migration.

Conventions:

- ``apiVersion: ixora/v3`` and ``kind`` are required. An ``ixora/v2``
  manifest is refused with 400 ``manifest_invalid`` (:func:`refuse_v2`).
- Keys are snake_case. Fields that map one-to-one onto an agno ``Agent`` field
  travel under ``options`` with agno's names; only fields with Ixora semantics
  are top-level.
- ``extra="forbid"`` on every model: a typo'd key is a 422, never a silently
  dropped field.
- A manifest names no credential, schedule or model binding. Its
  ``sources`` name stored connections, or carry a document whose secrets are
  ``${NAME}`` references; an ``ibmi`` source may declare the authority its
  tools need (``requires``).
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from agno.registry._reserved import RESERVED_MANAGER_IDS
from agno.utils.string import validate_component_id
from annotated_types import MaxLen
from pydantic_core import PydanticCustomError
from pydantic import (
    BaseModel,
    ConfigDict,
    Discriminator,
    Field,
    SecretStr,
    StringConstraints,
    Tag,
    ValidationInfo,
    field_validator,
    model_validator,
)

from connections.signon import SpecialAuthority
from filesystems.attach import NOTES_STORE
from runtime.authority import MAX_CHECKED, Finding

# The most each list and map of a manifest holds, and the most JSON each
# free-form field holds: at least 10 times the largest real value, or bounded by
# a catalogue or store (the table in docs/agent-builder.md says which). Every
# entry costs compile, and many cost the checks, memory; a body past one is
# refused before pydantic builds its entries (_Strict) and before compile. The
# declared requirements of all ibmi sources together are at most MAX_CHECKED,
# the checks' cap, and the tools with their tool_files at most
# MAX_MANIFEST_TOOLS (bundle.resolve_v3_tools).
MAX_BUNDLE_FILES = 256
MAX_MANIFEST_TOOLS = 1000
# The JSON values (each mapping, list and scalar, at any depth) of all tools of
# a manifest together, tools and its tool_files: compile writes each into the
# canonical YAML, about 0.24 KB apiece. All 176 curated tools hold 2,927; the
# largest real manifest 109.
MAX_TOOL_VALUES = 32768
TOO_MANY_V3_TOOL_VALUES = (
    f"the tools hold at most {MAX_TOOL_VALUES:,} JSON values together "
    "(tools and tool_files)"
)
# toolsets, toolkits and skills: each is named once and must exist, so the
# toolset catalogue, the toolkit store and the skill store bound them; this is
# a backstop against a body full of names nobody has looked up yet.
MAX_NAMED = 256
MAX_TOOLKIT_TOOLS = 1024  # each of a toolkit's include_tools, exclude_tools, confirm
MAX_JSON_BYTES = 64 * 1024  # metadata, options, one inline tool, as canonical JSON
# A name the responses repeat: a tool's in every reference and check of the
# objects its statement names, a requirement's object, type, authority,
# privilege or function usage in each finding, and toolset, toolkit and skill
# names. The longest real one is a curated tool's 52 characters.
MAX_NAME_LENGTH = 1024
# The agent's description; the longest real is 149 characters.
MAX_DESCRIPTION = 2048
# A bundle file, and instructions written inline: a model's context is far
# smaller, and the longest real instructions are 1,277 bytes.
MAX_FILE_BYTES = 256 * 1024
_REQUIRES_KINDS = ("objects", "sql_privileges", "special_authorities", "function_usage")

Name = Annotated[str, StringConstraints(max_length=MAX_NAME_LENGTH)]
# Where a skill or toolkit lives; a bare name resolves personal → instance → builtin.
Scope = Literal["personal", "instance", "builtin"]


class ManifestError(ValueError):
    """A manifest that validates structurally but not against the bundle or
    the platform (HTTP 400)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def brief(items: list[Any]) -> str:
    """The first few of ``items``, each cut short, for a refusal's message."""
    shown = ", ".join(repr(str(item)[:32]) for item in items[:3])
    return shown + (", ..." if len(items) > 3 else "")


def within_limits(model: type[BaseModel], data: Any) -> Any:
    """``data``, or refuse it before any entry is validated: a mapping with
    more keys than ``model`` declares, where pydantic would build one error
    for each unknown key; or a list or map in it longer than its field's
    ``max_length``, where pydantic would check the length only after
    validating them all."""
    if isinstance(data, dict):
        if len(data) > len(model.model_fields):
            known = {field.alias or name for name, field in model.model_fields.items()}
            unknown = [key for key in data if key not in known]
            raise ValueError(f"{len(unknown):,} unknown keys: {brief(unknown)}")
        for name, field in model.model_fields.items():
            value = data.get(field.alias or name)
            limit = next(
                (m.max_length for m in field.metadata if isinstance(m, MaxLen)), None
            )
            if (
                limit is not None
                and isinstance(value, list | dict)
                and len(value) > limit
            ):
                raise ValueError(
                    f"{name}: at most {limit:,} entries; this has {len(value):,}"
                )
    return data


def refuse_long_tool_names(names: list[Any]) -> None:
    """Refuse a tool name past MAX_NAME_LENGTH, before any message repeats it."""
    long = [
        name for name in names if isinstance(name, str) and len(name) > MAX_NAME_LENGTH
    ]
    if long:
        raise ValueError(
            f"a tool's name is at most {MAX_NAME_LENGTH:,} characters; these "
            f"are longer: {brief(long)}"
        )


def json_values(value: Any, stop: int) -> int:
    """How many JSON values ``value`` holds, itself included, counting no
    further than ``stop + 1``."""
    count, pending = 0, [value]
    while pending and count <= stop:
        item = pending.pop()
        count += 1
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return count


def tool_values(tools: dict[str, Any], counted: int = 0) -> int:
    """``counted`` plus the JSON values of each tool's spec in ``tools``,
    counting no further than one past MAX_TOOL_VALUES."""
    for spec in tools.values():
        counted += json_values(spec, MAX_TOOL_VALUES - counted)
        if counted > MAX_TOOL_VALUES:
            break
    return counted


def within_json_bytes(value: Any, field: str) -> Any:
    """``value``, or refuse it past MAX_JSON_BYTES as canonical JSON."""
    try:
        size = len(
            json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                default=str,
            ).encode()
        )
    except RecursionError:
        raise ValueError(f"{field}: nested too deeply") from None
    if size > MAX_JSON_BYTES:
        raise ValueError(
            f"{field}: at most {MAX_JSON_BYTES // 1024} KiB as JSON; this is "
            f"{size:,} bytes"
        )
    return value


def short_instructions(value: Any) -> Any:
    """Inline instructions as long as a referenced file, at most."""
    if isinstance(value, str):
        size = len(value.encode("utf-8", "surrogatepass"))
        if size > MAX_FILE_BYTES:
            raise ValueError(
                f"at most {MAX_FILE_BYTES // 1024} KiB, as a file; this is "
                f"{size:,} bytes"
            )
    return value


def component_id(value: str) -> str:
    """An agent id agno accepts and does not reserve."""
    problem = validate_component_id(value)
    if problem is not None:
        raise ValueError(problem)
    if value in RESERVED_MANAGER_IDS:
        # Apply writes through the database layer, which would store it;
        # agno would then refuse to load, run or list it.
        raise ValueError(
            f"'{value}' is reserved by agno for its built-in managers; "
            "choose another id"
        )
    return value


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _within_limits(cls, data: Any) -> Any:
        return within_limits(cls, data)


class FileRef(_Strict):
    """A file in the bundle, relative to the manifest."""

    file: str = Field(description="Path relative to the manifest file.")


class SkillRef(_Strict):
    """A platform skill by name (its latest version unless pinned) or, on
    the client only, by local folder path — the CLI pushes it and rewrites the
    reference to ``{name, version}`` before sending the bundle."""

    name: Name | None = Field(default=None, description="Skill name in the store.")
    scope: Scope | None = Field(
        default=None,
        description=(
            "Only this scope. Default: the applier's personal skill, else the "
            "instance one, else the builtin one."
        ),
    )
    owner: Name | None = Field(
        default=None,
        description=(
            "Another member's personal skill (implies scope: personal). The "
            "string form is `owner/name`."
        ),
    )
    version: int | None = Field(default=None, description="Pin a version.")
    path: str | None = Field(
        default=None, description="Local skill folder the CLI pushes first."
    )

    @model_validator(mode="after")
    def _name_xor_path(self) -> SkillRef:
        if bool(self.name) == bool(self.path):
            raise ValueError("a skill reference needs exactly one of name or path")
        if self.path and self.version is not None:
            raise ValueError("version applies to a named skill, not a path")
        if self.owner is not None:
            if not self.owner:
                raise ValueError("owner names a person; omit it for your own skill")
            if self.path:
                raise ValueError("owner applies to a named skill, not a path")
            if self.scope not in (None, "personal"):
                raise ValueError("owner applies to scope: personal only")
        return self


class ToolkitRef(_Strict):
    """A toolkit by name, narrowed for this agent. Options only narrow what the
    stored toolkit offers; its URL and credentials are never the manifest's."""

    name: Name = Field(description="Toolkit name (see `ixora toolkits list`).")
    scope: Scope | None = Field(
        default=None,
        description=(
            "Only this scope. Default: the applier's personal toolkit, else the "
            "instance one, else the builtin one."
        ),
    )
    include_tools: list[Name] | None = Field(
        default=None,
        max_length=MAX_TOOLKIT_TOOLS,
        description="Only these of the toolkit's tools (narrows its include_tools).",
    )
    exclude_tools: list[Name] = Field(
        default_factory=list,
        max_length=MAX_TOOLKIT_TOOLS,
        description="Tools to leave out, besides the toolkit's.",
    )
    confirm: list[Name] = Field(
        default_factory=list,
        max_length=MAX_TOOLKIT_TOOLS,
        description="Tools that pause the run for approval, besides the toolkit's.",
    )


class RequiredObject(_Strict):
    """Authority to one IBM i object, as ``GRTOBJAUT`` would grant it."""

    object: str = Field(
        max_length=MAX_NAME_LENGTH,
        pattern=r"^[^/\s]+(/[^/\s]+)?$",
        description="LIBRARY for a *LIB, else LIBRARY/OBJECT (e.g. ORDLIB/ORDHDR).",
    )
    type: str = Field(
        max_length=MAX_NAME_LENGTH,
        pattern=r"^\*[A-Z]+$",
        description='Object type, e.g. "*LIB", "*FILE".',
    )
    authority: str = Field(
        min_length=1,
        max_length=MAX_NAME_LENGTH,
        description='Authority, e.g. "*USE", "*CHANGE", "*EXECUTE".',
    )


class SqlPrivilege(_Strict):
    """An SQL privilege, as ``GRANT <privilege> ON <on>`` would grant it."""

    privilege: str = Field(
        min_length=1, max_length=MAX_NAME_LENGTH, description="e.g. EXECUTE, SELECT."
    )
    on: str = Field(
        min_length=1,
        max_length=MAX_NAME_LENGTH,
        description="e.g. PROCEDURE ORDLIB.RELEASE_HOLD, TABLE X.Y.",
    )


class Requires(_Strict):
    """What an ibmi source's user profile needs. Guidance: reported, never enforced."""

    objects: list[RequiredObject] = Field(default_factory=list, max_length=MAX_CHECKED)
    sql_privileges: list[SqlPrivilege] = Field(
        default_factory=list, max_length=MAX_CHECKED
    )
    special_authorities: list[SpecialAuthority] = Field(
        default_factory=list, max_length=MAX_CHECKED
    )
    function_usage: list[Name] = Field(
        default_factory=list,
        max_length=MAX_CHECKED,
        description="Function usage ids, e.g. QIBM_DB_SQLADM.",
    )


StoreName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")]


class StoreSpec(_Strict):
    """An agno FileSystem for the agent: one store, by scope."""

    scope: Literal["agent", "user", "shared"] = Field(
        description=(
            "agent: this agent's own store, in every run. user: this agent's "
            "store for the run's user (a run with no user is refused). shared: "
            "the store `name`, reached by every agent that attaches the name."
        )
    )
    name: StoreName | None = Field(
        default=None,
        description=(
            "The shared store's name, lowercase and URL-safe; only for scope: shared."
        ),
    )
    access: Literal["read", "read_write"] = Field(
        default="read_write", description="read registers the read tools only."
    )

    @model_validator(mode="after")
    def _name_for_shared(self) -> StoreSpec:
        if self.scope == "shared" and self.name is None:
            raise ValueError("scope: shared needs a name")
        if self.scope != "shared" and self.name is not None:
            raise ValueError(
                f"a {self.scope} store's name is derived from the agent; name "
                "applies to scope: shared only"
            )
        return self


class FileSystemSpec(_Strict):
    """The agent's file systems: the shared Company files and its own store.

    Left out, an agent reads and writes the Company files and attaches the
    instance's shared notes store."""

    # The compiler tells a default from a written value by
    # ``model_fields_set`` (app.manifest.compile).

    company: Literal["none", "read", "read_write"] = Field(
        default="read_write",
        description=(
            "The Company file tree (wiki/, goals/, tasks/), under agno's rules. "
            "Everyone on the instance reads what the agent writes there. "
            "Default read_write; read or none narrows it."
        ),
    )
    store: StoreSpec | Literal["none"] | None = Field(
        default_factory=lambda: StoreSpec(scope="shared", name=NOTES_STORE),
        description=(
            "An agno FileSystem store. Default: the instance's shared store "
            f"{NOTES_STORE!r}; `none` (or null) for no store."
        ),
    )

    @field_validator("store", mode="after")
    @classmethod
    def _none_store(cls, value: Any) -> StoreSpec | None:
        return None if value == "none" else value


_DURATION = re.compile(r"^([1-9][0-9]{0,8})([smhd])$")
_DURATION_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class OffloadSpec(_Strict):
    """Offloading on for every tool, with settings of its own."""

    threshold_chars: int | None = Field(
        default=None,
        ge=1,
        description=(
            "A tool result longer than this many characters is stored and the "
            "model gets a preview. Default 16000 (agno's)."
        ),
    )
    ttl: str | None = Field(
        default=None,
        description=(
            "How long a stored result is kept, such as `30m`, `12h` or `7d`. "
            "Default: until its session is deleted."
        ),
    )

    @field_validator("ttl")
    @classmethod
    def _duration(cls, value: str | None) -> str | None:
        if value is not None and not _DURATION.fullmatch(value):
            raise ValueError("ttl is a number and a unit (s, m, h or d), such as 12h")
        return value

    @property
    def ttl_seconds(self) -> int | None:
        match = _DURATION.fullmatch(self.ttl or "")
        if match is None:
            return None
        return int(match.group(1)) * _DURATION_SECONDS[match.group(2)]


API_VERSION_V3: Literal["ixora/v3"] = "ixora/v3"
MAX_SOURCES = 32
# A source name is part of an agent-owned connection's name.
SourceName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,29}$")]
ToolName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")]
# A ``${NAME}`` a source document references; its value is a secret.
SecretName = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$")]


class PrebuiltRef(_Strict):
    """Ready-made tools for one source: Toolbox's prebuilt collections for its
    type, or, for ``type: ibmi``, the built-in IBM i tools and curated toolsets."""

    source: SourceName
    toolsets: list[Name] | None = Field(
        default=None,
        max_length=MAX_NAMED,
        description=(
            "Collections to attach (`all` = every tool). Default: the type's "
            "`data` collection when it has one, else every tool. For ibmi: "
            "curated toolsets (see GET /toolsets), and the reserved `sql`, "
            "`discovery` and `cl`, the only way to get the built-in IBM i tools."
        ),
    )
    exclude: list[ToolName] = Field(
        default_factory=list,
        max_length=MAX_TOOLKIT_TOOLS,
        description="Prebuilt tools to leave off (not for ibmi).",
    )
    confirm: list[ToolName] = Field(
        default_factory=list,
        max_length=MAX_TOOLKIT_TOOLS,
        description="Prebuilt tools that pause the run for approval (not for ibmi).",
    )
    # None, not an empty list, so an entry without it keeps its digest.
    offload: list[ToolName] | None = Field(
        default=None,
        max_length=MAX_TOOLKIT_TOOLS,
        description=(
            "Prebuilt tools whose large results are stored, not sent to the "
            "model whole (see the agent's `offload`)."
        ),
    )


class AgentManifestV3(_Strict):
    """``apiVersion: ixora/v3`` — an agent that carries its own database
    connections: Toolbox sources and tools, and native IBM i sources."""

    apiVersion: Literal["ixora/v3"] = Field(description="Manifest schema version.")
    kind: Literal["Agent"]
    id: str = Field(description="Stable agent id (URL-safe, no whitespace).")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    instructions: str | FileRef | None = Field(
        default=None, description="System instructions, inline or `{file: path}`."
    )
    model: str | None = Field(
        default=None,
        description=(
            "Preferred `provider:model-id`, used only when the instance's "
            "catalog has it; otherwise the instance default runs."
        ),
    )
    reasoning_model: str | None = Field(
        default=None, description="`provider:model-id` that plans before answering."
    )
    followup_model: str | None = Field(
        default=None, description="`provider:model-id` that suggests follow-ups."
    )
    sources: dict[SourceName, dict[str, Any]] = Field(
        default_factory=dict,
        max_length=MAX_SOURCES,
        description=(
            "Database connections keyed by name. Either a stored connection "
            "(`{type, connection: <name>}`, with an optional `access` that may "
            "only narrow the connection's), or an inline document: a Toolbox "
            "source (`type: postgres`, …) or `type: ibmi` (host, port, user, "
            "password, fingerprint, options). Inline secrets are `${NAME}` "
            "references; the CLI sends their values. `access: "
            "read_only|read_write` (default read_only) on an inline Toolbox "
            "source; the login's grants are the boundary. An ibmi source, "
            "inline or named, may declare `requires` (objects, "
            "sql_privileges, special_authorities, function_usage): the "
            "authority its tools need, reported at apply."
        ),
    )
    tools: dict[ToolName, dict[str, Any]] = Field(
        default_factory=dict,
        max_length=MAX_MANIFEST_TOOLS,
        description=(
            "Tool documents keyed by name: each needs `type`, `source` and "
            "`description`. `type: ibmi-sql` is an IBM i SQL tool on an ibmi "
            "source; `confirm: true` pauses the tool for approval (an "
            "ibmi-sql tool then runs through run_write_tool); `offload: "
            "true|false` turns result offloading on or off for the tool."
        ),
    )
    tool_files: list[str] = Field(
        default_factory=list,
        max_length=MAX_BUNDLE_FILES,
        description="Files whose `tools:` maps join `tools`, relative to the manifest.",
    )
    prebuilt: list[SourceName | PrebuiltRef] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description=(
            "Ready-made tools: a source name, or {source, toolsets, exclude, "
            "confirm, offload}."
        ),
    )
    toolkits: list[Name | ToolkitRef] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description=(
            "External MCP servers stored on the instance (ixora toolkits add). "
            "Every call sends data to the toolkit's host, outside the instance."
        ),
    )
    skills: list[Name | SkillRef] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description="Platform skills, as in ixora/v2.",
    )
    knowledge: str | None = Field(
        default=None, description="Knowledge base display name."
    )
    learning: bool | Literal["shared", "isolated"] | None = Field(
        default=None,
        description=(
            "Where the agent's learnings go. `true` (default): its own "
            "namespace, and it also reads the instance base. `shared`: the "
            "instance base. `isolated`: its own namespace only. `false`: off."
        ),
    )
    company: bool = Field(
        default=True, description="Company tools; false leaves them off."
    )
    allow_override: bool = Field(
        default=False,
        description=(
            "`true` lets a person who runs the agent name another connection "
            "of a source's type for one run (`ixora agents run --connection "
            "<source>=<name>`). The run never gets wider access than the "
            "source was applied with."
        ),
    )
    filesystem: FileSystemSpec = Field(default_factory=FileSystemSpec)
    # Validated by input type, so a bad mapping reports the mapping's error
    # only, not a "valid boolean" one as well.
    offload: (
        Annotated[
            Annotated[bool, Tag("bool")] | Annotated[OffloadSpec, Tag("settings")],
            Discriminator(lambda v: "settings" if isinstance(v, dict) else "bool"),
        ]
        | None
    ) = Field(
        default=None,
        description=(
            "Result offloading: a tool result longer than the threshold is "
            "stored, and the model gets a preview and tools to read or search "
            "the rest. `true` or a mapping: every tool (a tool opts out with "
            "`offload: false`). Left out: only the tools that set `offload: "
            "true` and the prebuilt tools an entry's `offload` names. `false`: "
            "off for every tool."
        ),
    )
    options: dict[str, Any] = Field(
        default_factory=dict, description="Raw agno Agent fields, as in ixora/v2."
    )
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("options", "metadata", mode="before")
    @classmethod
    def _small_json(cls, value: Any, info: ValidationInfo) -> Any:
        return within_json_bytes(value, str(info.field_name))

    @field_validator("instructions", mode="before")
    @classmethod
    def _short_instructions(cls, value: Any) -> Any:
        return short_instructions(value)

    @field_validator("sources", mode="before")
    @classmethod
    def _few_requirements(cls, value: Any) -> Any:
        """The ``requires`` of all ibmi sources are counted before any is
        validated; a shape that is not lists in mappings is left to the
        compiler to report."""
        declared = 0
        for source in value.values() if isinstance(value, dict) else []:
            requires = source.get("requires") if isinstance(source, dict) else None
            if isinstance(requires, dict):
                declared += sum(
                    len(entries)
                    for kind in _REQUIRES_KINDS
                    if isinstance(entries := requires.get(kind), list)
                )
        if declared > MAX_CHECKED:
            raise ValueError(
                f"the sources declare at most {MAX_CHECKED:,} requirements "
                f"together (objects, sql_privileges, special_authorities and "
                f"function_usage); these declare {declared:,}"
            )
        return value

    @field_validator("sources", "tools", mode="before")
    @classmethod
    def _small_documents(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, dict):
            return value
        if info.field_name == "tools":
            refuse_long_tool_names(list(value))
            if tool_values(value) > MAX_TOOL_VALUES:
                raise ValueError(TOO_MANY_V3_TOOL_VALUES)
        for name, doc in value.items():
            # A source's ``requires`` has its own cap (:meth:`_few_requirements`).
            if info.field_name == "sources" and isinstance(doc, dict):
                doc = {k: v for k, v in doc.items() if k != "requires"}
            within_json_bytes(doc, f"{info.field_name} {name!r}")
        return value

    @field_validator("id")
    @classmethod
    def _component_id(cls, value: str) -> str:
        return component_id(value)


class SourceInfo(_Strict):
    """Where the bundle came from: git ref (tag or branch), commit, dirty flag."""

    ref: str | None = None
    commit: str | None = None
    dirty: bool = False


V2_REFUSED = (
    "ixora/v2 manifests are no longer applied; convert the agent to ixora/v3 "
    "(docs/agent-builder.md)"
)
# The keys only an ixora/v2 manifest has, at the top level and under ``tools``
# (where an ixora/v3 manifest keeps tool documents, each a mapping with a
# ``type``).
_V2_KEYS = ("profiles",)
_V2_TOOL_KEYS = ("profile", "toolsets", "ibmi", "ibmi_files", "toolkits")


def is_v2(manifest: Any) -> bool:
    """Whether ``manifest`` (as sent) is an ixora/v2 manifest: its
    ``apiVersion`` is ``ixora/v2`` or missing, or it has a key only v2 has."""
    if not isinstance(manifest, dict):
        return False
    if manifest.get("apiVersion") in (None, "ixora/v2"):
        return True
    if any(key in manifest for key in _V2_KEYS):
        return True
    tools = manifest.get("tools")
    return isinstance(tools, dict) and any(
        not (isinstance(tools[key], dict) and "type" in tools[key])
        for key in _V2_TOOL_KEYS
        if key in tools
    )


def refuse_v2(manifest: Any) -> Any:
    """``manifest`` unchanged, unless it is ixora/v2 (:func:`is_v2`): then a
    validation error that :mod:`app.errors` answers as 400
    ``manifest_invalid`` with :data:`V2_REFUSED`."""
    if is_v2(manifest):
        raise PydanticCustomError("manifest_invalid", V2_REFUSED)
    return manifest


class Bundle(_Strict):
    """``POST /manifests:apply`` / ``:diff`` body: a manifest and its files."""

    manifest: AgentManifestV3
    files: dict[str, str] = Field(
        default_factory=dict,
        max_length=MAX_BUNDLE_FILES,
        description="Referenced files by path relative to the manifest, as text.",
    )
    source: SourceInfo = Field(default_factory=SourceInfo)
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="The current version this apply replaces; 409 if another landed.",
    )
    secrets: dict[SecretName, SecretStr] = Field(
        default_factory=dict,
        max_length=MAX_NAMED,
        description=(
            "The value of each `${NAME}` its sources reference. "
            "A name left out keeps the value stored by an earlier apply. Never "
            "sent on a diff."
        ),
    )
    pins: dict[SourceName, str] = Field(
        default_factory=dict,
        max_length=MAX_SOURCES,
        description=(
            "The TLS certificate (sha256:…) the CLI confirmed "
            "for each new or moved ibmi source."
        ),
    )
    connections: dict[SourceName, Name] = Field(
        default_factory=dict,
        max_length=MAX_SOURCES,
        description=(
            "Source name to the stored connection it runs on, "
            "replacing the manifest's `connection` or inline fields "
            "(`ixora agents apply --connection <source>=<name>`)."
        ),
    )
    confirm_lend: list[str] = Field(
        default_factory=list,
        max_length=MAX_SOURCES,
        description=(
            "The ids of the personal connections the applier "
            "agrees to lend to everyone who may run the agent."
        ),
    )

    @field_validator("manifest", mode="before")
    @classmethod
    def _not_v2(cls, value: Any) -> Any:
        return refuse_v2(value)


ChangeClass = Literal["content", "surface", "authority"]


class Change(BaseModel):
    """One classified difference between two definitions (``class`` on the wire)."""

    class_: ChangeClass = Field(serialization_alias="class")
    summary: str


CheckLevel = Literal["warning", "note"]


class StaticCheck(BaseModel):
    """One observation from checking a tool's SQL against its source's requires."""

    tool: str | None
    source: str
    level: CheckLevel
    message: str


ReferenceType = Literal["TABLE", "FUNCTION", "PROCEDURE"]
ReferenceUsage = Literal["read", "write", "execute"]


class Reference(BaseModel):
    """One object a tool's statement names, and the authority its source's
    login needs for it."""

    tool: str
    source: str
    object: str = Field(
        description="As the statement names it, qualified: ORDLIB.ORDER_HEADERS."
    )
    type: ReferenceType
    usage: ReferenceUsage
    requires: Requires = Field(
        description="In CL system-name form; empty when *PUBLIC already gives it."
    )
    note: str | None = None


class ToolkitUse(BaseModel):
    """A toolkit the agent calls: every call sends data to ``host``."""

    name: str
    scope: Scope = Field(description="The scope the name resolved to")
    owner: str | None = Field(description="The person, for a personal toolkit")
    host: str
    builtin: bool


class SkillUse(BaseModel):
    """A skill the agent reads, pinned to one version."""

    name: str
    scope: Scope = Field(description="The scope the name resolved to")
    owner: str | None = Field(description="The person, for a personal skill")
    version: int


SourceStatus = Literal["created", "updated", "unchanged", "removed", "new", "changed"]


class SourceConnection(BaseModel):
    """The connection a source runs on."""

    id: str
    name: str
    scope: Literal["personal", "instance"]
    owner: str
    agent_owned: bool


class SourceResult(BaseModel):
    """One of a v3 agent's sources, and what the apply (or a diff) does to it."""

    name: str
    type: str
    engine: Literal["toolbox", "ibmi"]
    status: SourceStatus = Field(
        description=(
            "apply: created, updated, unchanged or removed; diff: new, changed, "
            "unchanged or removed (a diff sends no secrets, so a new password "
            "shows only on apply)."
        )
    )
    connection: SourceConnection | None = Field(
        description=(
            "The connection the source runs on: a stored one, or the source's "
            "agent-owned one; null for a removed source, and on a diff for an "
            "inline source."
        )
    )
    access: Literal["read_only", "read_write"] | None = Field(
        default=None,
        description="The effective access at apply; null for a removed source.",
    )
    enforced_by: Literal["statement_gate", "grants"] = Field(
        description=(
            "What enforces access: the IBM i statement gate, or the login's "
            "grants on every Toolbox type."
        )
    )
    tools: list[str] = Field(description="The tools that run on this source.")


class Lend(BaseModel):
    """A personal connection an apply makes usable by the agent's runners."""

    source: str
    connection: str
    connection_id: str
    type: str
    runners: str


class ApplyResult(BaseModel):
    agent_id: str
    action: Literal["created", "updated", "unchanged"]
    version: int | None = Field(
        description="The version written (apply) or current (unchanged)."
    )
    previous_version: int | None
    source: SourceInfo = Field(
        description=(
            "The git source of `version`: the bundle's for a write or a would-be "
            "write, the current version's when unchanged."
        )
    )
    previous_source: SourceInfo | None = Field(
        description="The git source of `previous_version`, if there is one."
    )
    changes: list[Change]
    warnings: list[str]
    owner: str | None = Field(
        default=None,
        description=(
            "Who owns the agent (agno's user_id): its owner, or for a create, "
            "the caller. An apply never changes it."
        ),
    )
    findings: list[Finding]
    checks: list[StaticCheck]
    suggested_requires: dict[str, Requires] = Field(
        description=(
            "What each checked ibmi source's tools use, in `requires` form; {} when "
            "nothing was checked."
        )
    )
    references: list[Reference] = Field(
        description="Each object a checked tool references, and what it needs."
    )
    toolkits: list[ToolkitUse] = Field(
        description=(
            "The toolkits of the definition that runs (a diff's would-be one): "
            "each sends data to its host, outside this instance."
        )
    )
    skills: list[SkillUse] = Field(
        description=(
            "The skills of the definition that runs (a diff's would-be one), "
            "each with the scope its name resolved to for the applier."
        )
    )
    sources: list[SourceResult] = Field(
        default_factory=list,
        description="The agent's sources and the connection each runs on.",
    )
    lends: list[Lend] = Field(
        default_factory=list,
        description=(
            "The personal connections the apply lent (a diff's would-be lends)."
        ),
    )


class VersionInfo(BaseModel):
    version: int
    stage: str
    ref: str | None
    commit: str | None
    dirty: bool | None
    created_at: datetime
    current: bool
    model: str | None = Field(
        default=None, description="The version's manifest `model` preference."
    )
    reasoning_model: str | None = Field(
        default=None, description="The version's manifest `reasoning_model`."
    )
    followup_model: str | None = Field(
        default=None, description="The version's manifest `followup_model`."
    )


class RollbackRequest(BaseModel):
    """``POST /agents/{id}/versions/{version}/current`` body (optional)."""

    confirm_lend: list[str] = Field(default_factory=list, max_length=MAX_SOURCES)


class RollbackResult(BaseModel):
    agent_id: str
    version: int
    previous_version: int | None
    source: SourceInfo


def manifest_json_schema_v3() -> dict[str, Any]:
    """The editor-facing JSON Schema for a v3 manifest."""
    schema = AgentManifestV3.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = (
        "https://github.com/ixora-ai/ixora/docs/schemas/agent-manifest.v3.schema.json"
    )
    schema["title"] = "Ixora agent manifest (ixora/v3)"
    return schema


# ---------------------------------------------------------------------------
# Team manifest (``team.md`` or ``team.yaml``, ``kind: Team``)
# ---------------------------------------------------------------------------

# The members a team names; a leader delegating to more than this many
# agents has more member descriptions in its prompt than it can route on.
MAX_TEAM_MEMBERS = 32
TeamMode = Literal["coordinate", "route", "broadcast"]


class TeamManifestV3(_Strict):
    """``apiVersion: ixora/v3``, ``kind: Team`` — a leader model that
    delegates to applied ixora/v3 agents. The leader has no tools of its own:
    each member runs on its own sources, tools and approval settings."""

    apiVersion: Literal["ixora/v3"] = Field(description="Manifest schema version.")
    kind: Literal["Team"]
    id: str = Field(description="Stable team id (URL-safe, no whitespace).")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    instructions: str | FileRef | None = Field(
        default=None,
        description="The leader's instructions, inline or `{file: path}`.",
    )
    model: str | None = Field(
        default=None,
        description=(
            "The leader's preferred `provider:model-id`, used only while the "
            "instance's catalog has it; otherwise the instance default runs."
        ),
    )
    mode: TeamMode = Field(
        default="coordinate",
        description=(
            "How the leader works with its members: `coordinate` (delegate "
            "and combine the answers), `route` (hand the request to one "
            "member and return its answer) or `broadcast` (ask every member)."
        ),
    )
    members: list[str] = Field(
        min_length=1,
        max_length=MAX_TEAM_MEMBERS,
        description=(
            "The ids of applied ixora/v3 agents the leader delegates to. Each "
            "apply pins every member at its current version."
        ),
    )

    @field_validator("instructions", mode="before")
    @classmethod
    def _short_instructions(cls, value: Any) -> Any:
        return short_instructions(value)

    @field_validator("id")
    @classmethod
    def _component_id(cls, value: str) -> str:
        return component_id(value)

    @field_validator("members")
    @classmethod
    def _distinct_members(cls, value: list[str]) -> list[str]:
        for member in value:
            problem = validate_component_id(member)
            if problem is not None:
                raise ValueError(f"member {member[:64]!r}: {problem}")
        repeated = sorted({m for m in value if value.count(m) > 1})
        if repeated:
            raise ValueError(f"a member is listed more than once: {brief(repeated)}")
        return value


class TeamBundle(_Strict):
    """``POST /teams:apply`` / ``:diff`` body: a team manifest and its files."""

    manifest: TeamManifestV3
    files: dict[str, str] = Field(
        default_factory=dict,
        max_length=MAX_BUNDLE_FILES,
        description="Referenced files by path relative to the manifest, as text.",
    )
    source: SourceInfo = Field(default_factory=SourceInfo)
    expected_version: int | None = Field(
        default=None,
        ge=0,
        description=(
            "The current version this apply replaces; 409 if another landed. "
            "0: the team must not exist yet (a create); 409 if it does."
        ),
    )


MemberState = Literal["current", "stale", "blocked", "gone", "hidden"]


class MemberPin(BaseModel):
    """One member of a team, and the version the team runs it at."""

    agent_id: str
    name: str | None = Field(
        description="The member's name; null when it is gone or hidden."
    )
    pinned_version: int | None = Field(
        description=(
            "The member version the team version pins (a diff's would-be pin); "
            "null when the member has no published version."
        )
    )
    previous_pinned_version: int | None = Field(
        default=None,
        description="The version the team's current version pins, before an apply.",
    )
    current_version: int | None = Field(
        description=(
            "The member's current version; null when it is archived or hidden."
        )
    )
    state: MemberState = Field(
        description=(
            "`current`: the pin is the member's current version. `stale`: an "
            "older version is pinned and still runs. `blocked`: the pinned "
            "version declares other sources or tools than the current one, so "
            "the team's runs are refused (409 sources_changed). "
            "`gone`: the member is archived. `hidden`: the caller may not see "
            "the member (agno's catalog rule), so its name and current version "
            "are left out."
        )
    )


class TeamApplyResult(BaseModel):
    team_id: str
    action: Literal["created", "updated", "repinned", "unchanged"] = Field(
        description=(
            "`repinned`: the definition is the same and a new version pins the "
            "members' current versions."
        )
    )
    version: int | None = Field(
        description="The version written (apply) or current (unchanged)."
    )
    previous_version: int | None
    source: SourceInfo
    previous_source: SourceInfo | None
    changes: list[Change]
    warnings: list[str]
    owner: str | None = Field(
        default=None,
        description=(
            "Who owns the team (agno's user_id): its owner, or for a create, "
            "the caller. An apply never changes it."
        ),
    )
    members: list[MemberPin]


def team_manifest_json_schema_v3() -> dict[str, Any]:
    """The editor-facing JSON Schema for a v3 team manifest."""
    schema = TeamManifestV3.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = (
        "https://github.com/ixora-ai/ixora/docs/schemas/team-manifest.v3.schema.json"
    )
    schema["title"] = "Ixora team manifest (ixora/v3)"
    return schema
