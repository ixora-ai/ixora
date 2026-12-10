"""Manifest v2 — the pydantic schema for an agent manifest (``agent.yaml``).

The manifest is an input format. The CLI sends it with the files it references
as one bundle (:class:`Bundle`); :mod:`app.manifest.compile` turns the bundle
into an agno component config and :mod:`app.manifest.apply` stores that as a
published component version. A schema change here is a compiler change, never
a data migration.

Conventions:

- ``kind`` is required and ``apiVersion`` optional (``ixora/v2``).
- Keys are snake_case. Fields that map one-to-one onto an agno ``Agent`` field
  travel under ``options`` with agno's names; only fields with Ixora semantics
  are top-level.
- ``extra="forbid"`` on every model: a typo'd key is a 422, never a silently
  dropped field.
- A manifest names no host, user profile, credential, schedule, or model
  binding. ``profiles`` declares slots and the authority each needs; which
  connection fills a slot is instance wiring (``ixora agents bind``).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from typing import Annotated, Any, Literal

from agno.registry._reserved import RESERVED_MANAGER_IDS
from agno.utils.string import validate_component_id
from annotated_types import MaxLen
from pydantic import (
    BaseModel,
    ValidationError,
    ValidatorFunctionWrapHandler,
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
from runtime.authority import MAX_CHECKED, Finding

API_VERSION: Literal["ixora/v2"] = "ixora/v2"
# The most each list and map of a manifest holds, and the most JSON each
# free-form field holds: at least 10 times the largest real value, or bounded by
# a catalogue or store (the table in docs/agent-builder.md says which). Every
# entry costs compile, and many cost the checks, memory; a body past one is
# refused before pydantic builds its entries (_Strict) and before compile. The
# declared requirements of all profiles together are at most MAX_CHECKED, the
# checks' cap, and tools.ibmi with its ibmi_files at most MAX_MANIFEST_TOOLS
# (bundle.resolve_tools).
MAX_PROFILES = 32
MAX_BUNDLE_FILES = 256
MAX_MANIFEST_TOOLS = 1000
# The JSON values (each mapping, list and scalar, at any depth) of all SQL tools
# of a manifest together, tools.ibmi and its ibmi_files: compile writes each
# into the canonical YAML, about 0.24 KB apiece. All 176 curated tools hold
# 2,927; the largest real manifest 109.
MAX_TOOL_VALUES = 32768
TOO_MANY_TOOL_VALUES = (
    f"the SQL tools hold at most {MAX_TOOL_VALUES:,} JSON values together "
    "(tools.ibmi and tools.ibmi_files)"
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
# The agent's and a profile's description; the longest real is 149 characters.
MAX_DESCRIPTION = 2048
# A bundle file, and instructions written inline: a model's context is far
# smaller, and the longest real instructions are 1,277 bytes.
MAX_FILE_BYTES = 256 * 1024
_REQUIRES_KINDS = ("objects", "sql_privileges", "special_authorities", "function_usage")

SlotName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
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
    """What a slot's user profile needs. Guidance: reported, never enforced."""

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


class Profile(_Strict):
    """A slot: the authority a set of the agent's tools needs."""

    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION)
    requires: Requires = Field(default_factory=Requires)


class ManifestTools(_Strict):
    profile: SlotName | None = Field(
        default=None,
        description=(
            "Slot for the built-in IBM i tools, the toolsets, and tools without "
            "their own `profile:`. Defaults to the only slot when there is one."
        ),
    )
    toolsets: list[Name] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description="Curated IBM i toolset names (see GET /toolsets).",
    )
    ibmi: dict[Name, dict[str, Any]] = Field(
        default_factory=dict,
        max_length=MAX_MANIFEST_TOOLS,
        description=(
            "SQL tools keyed by tool name — the `tools:` block of a "
            "sql-tools-config file."
        ),
    )
    ibmi_files: list[str] = Field(
        default_factory=list,
        max_length=MAX_BUNDLE_FILES,
        description=(
            "sql-tools-config files whose `tools:` blocks join `ibmi`. Paths "
            "are relative to the manifest."
        ),
    )
    toolkits: list[Name | ToolkitRef] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description=(
            "External MCP servers stored on the instance (ixora toolkits add); "
            "tools.toolsets are curated IBM i SQL bundles. Every call sends "
            "data to the toolkit's host, outside the instance."
        ),
    )

    @field_validator("ibmi", mode="before")
    @classmethod
    def _small_tools(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        refuse_long_tool_names(list(value))
        for name, spec in value.items():
            within_json_bytes(spec, f"tool {name!r}")
        if tool_values(value) > MAX_TOOL_VALUES:
            raise ValueError(TOO_MANY_TOOL_VALUES)
        return value

    @field_validator("toolsets", mode="before")
    @classmethod
    def _unique_toolsets(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        names = Counter(name for name in value if isinstance(name, str))
        repeated = sorted(name for name, n in names.items() if n > 1)
        if repeated:
            raise ValueError(f"listed more than once: {brief(repeated)}")
        return value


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
    """The agent's file systems: the shared Company files and its own store."""

    company: Literal["none", "read", "read_write"] = Field(
        default="none",
        description=(
            "The Company file tree (wiki/, goals/, tasks/), under agno's rules. "
            "Everyone on the instance reads what the agent writes there."
        ),
    )
    store: StoreSpec | None = Field(
        default=None, description="An agno FileSystem store; omit for none."
    )


class AgentManifest(_Strict):
    """``kind: Agent`` — an IBM i agent: instructions, skills, and SQL tools."""

    apiVersion: Literal["ixora/v2"] = Field(
        default=API_VERSION, description="Manifest schema version."
    )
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
        default=None,
        description=(
            "`provider:model-id` that plans before the agent answers (agno's "
            "reasoning_model). Used only when the instance's catalog has it; "
            "otherwise the agent runs with no reasoning step."
        ),
    )
    followup_model: str | None = Field(
        default=None,
        description=(
            "`provider:model-id` that suggests follow-up prompts after each "
            "answer (agno's followup_model). Used only when the instance's "
            "catalog has it; otherwise the agent suggests none."
        ),
    )
    profiles: dict[SlotName, Profile] = Field(
        default_factory=dict,
        max_length=MAX_PROFILES,
        description=(
            "Profile slots. None declared means one implicit slot, `default`."
        ),
    )
    tools: ManifestTools = Field(default_factory=ManifestTools)
    skills: list[Name | SkillRef] = Field(
        default_factory=list,
        max_length=MAX_NAMED,
        description=(
            "Platform skills: a name (its latest version), `owner/name` or "
            "{name, owner} for another member's personal skill, {name, "
            "version} to pin, {name, scope} to pick a scope, or {path} for "
            "the CLI to push."
        ),
    )
    knowledge: str | None = Field(
        default=None, description="Knowledge base display name."
    )
    learning: bool | None = Field(
        default=None, description="`true` wires the shared learning machine."
    )
    company: bool = Field(
        default=True,
        description=(
            "Company tools: read Goals, Projects and Tasks and propose a "
            "Project or Task. false leaves them off."
        ),
    )
    filesystem: FileSystemSpec = Field(
        default_factory=FileSystemSpec,
        description=(
            "Files the agent reads and writes across runs: the shared Company "
            "files and an agno FileSystem store."
        ),
    )
    options: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Raw agno Agent fields under agno's own names (num_history_runs, "
            "markdown, …). Keys with a top-level field of their own are refused."
        ),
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

    @model_validator(mode="before")
    @classmethod
    def _few_requirements(cls, data: Any) -> Any:
        """Counted before any requirement is validated; a shape that is not
        lists in mappings is left to validation to report."""
        profiles = data.get("profiles") if isinstance(data, dict) else None
        declared = 0
        for profile in profiles.values() if isinstance(profiles, dict) else []:
            requires = profile.get("requires") if isinstance(profile, dict) else None
            if isinstance(requires, dict):
                declared += sum(
                    len(entries)
                    for kind in _REQUIRES_KINDS
                    if isinstance(entries := requires.get(kind), list)
                )
        if declared > MAX_CHECKED:
            raise ValueError(
                f"the profiles declare at most {MAX_CHECKED:,} requirements "
                f"together (objects, sql_privileges, special_authorities and "
                f"function_usage); these declare {declared:,}"
            )
        return data

    @field_validator("id")
    @classmethod
    def _component_id(cls, value: str) -> str:
        return component_id(value)


API_VERSION_V3: Literal["ixora/v3"] = "ixora/v3"
MAX_SOURCES = 32
# A source name doubles as an IBM i profile slot name (SlotName) and as part of
# a managed connection's name.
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
            "source; the login's grants are the boundary."
        ),
    )
    tools: dict[ToolName, dict[str, Any]] = Field(
        default_factory=dict,
        max_length=MAX_MANIFEST_TOOLS,
        description=(
            "Tool documents keyed by name: each needs `type`, `source` and "
            "`description`. `type: ibmi-sql` is an IBM i SQL tool on an ibmi "
            "source; `confirm: true` pauses a Toolbox tool for approval."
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
        description="Ready-made tools: a source name, or {source, toolsets, exclude, confirm}.",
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
    learning: bool | None = Field(
        default=None, description="`true` wires the shared learning machine."
    )
    company: bool = Field(
        default=True, description="Company tools; false leaves them off."
    )
    filesystem: FileSystemSpec = Field(default_factory=FileSystemSpec)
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

    @field_validator("sources", "tools", mode="before")
    @classmethod
    def _small_documents(cls, value: Any, info: ValidationInfo) -> Any:
        if not isinstance(value, dict):
            return value
        if info.field_name == "tools":
            refuse_long_tool_names(list(value))
            if tool_values(value) > MAX_TOOL_VALUES:
                raise ValueError(TOO_MANY_TOOL_VALUES)
        for name, doc in value.items():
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


def _manifest_version(value: Any) -> str:
    version = (
        value.get("apiVersion")
        if isinstance(value, dict)
        else getattr(value, "apiVersion", None)
    )
    return "v3" if version == API_VERSION_V3 else "v2"


AnyManifest = Annotated[
    Annotated[AgentManifest, Tag("v2")] | Annotated[AgentManifestV3, Tag("v3")],
    Discriminator(_manifest_version),
]


class Bundle(_Strict):
    """``POST /manifests:apply`` / ``:diff`` body: a manifest and its files."""

    manifest: AnyManifest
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
            "ixora/v3 only: the value of each `${NAME}` its sources reference. "
            "A name left out keeps the value stored by an earlier apply. Never "
            "sent on a diff."
        ),
    )
    pins: dict[SourceName, str] = Field(
        default_factory=dict,
        max_length=MAX_SOURCES,
        description=(
            "ixora/v3 only: the TLS certificate (sha256:…) the CLI confirmed "
            "for each new or moved ibmi source."
        ),
    )
    connections: dict[SourceName, Name] = Field(
        default_factory=dict,
        max_length=MAX_SOURCES,
        description=(
            "ixora/v3 only: source name to the stored connection it runs on, "
            "replacing the manifest's `connection` or inline fields "
            "(`ixora agents apply --connection <source>=<name>`)."
        ),
    )
    confirm_lend: list[str] = Field(
        default_factory=list,
        max_length=MAX_SOURCES,
        description=(
            "ixora/v3 only: the ids of the personal connections the applier "
            "agrees to lend to everyone who may run the agent."
        ),
    )

    @field_validator("manifest", mode="wrap")
    @classmethod
    def _manifest_locations(
        cls, value: Any, handler: ValidatorFunctionWrapHandler
    ) -> Any:
        """A manifest's errors name the field (``manifest.stage``, not
        ``manifest.v2.stage``): the union's tag is left out."""
        try:
            return handler(value)
        except ValidationError as exc:
            errors = exc.errors()
            if not all(e["loc"][:1] in (("v2",), ("v3",)) for e in errors):
                raise
            raise ValidationError.from_exception_data(
                exc.title,
                [{**e, "loc": e["loc"][1:]} for e in errors],  # type: ignore[typeddict-item]
            ) from None


ChangeClass = Literal["content", "surface", "authority"]


class Change(BaseModel):
    """One classified difference between two definitions (``class`` on the wire)."""

    class_: ChangeClass = Field(serialization_alias="class")
    summary: str


CheckLevel = Literal["warning", "note"]


class StaticCheck(BaseModel):
    """One observation from checking a tool's SQL against its slot's requires."""

    tool: str | None
    slot: str
    level: CheckLevel
    message: str


ReferenceType = Literal["TABLE", "FUNCTION", "PROCEDURE"]
ReferenceUsage = Literal["read", "write", "execute"]


class Reference(BaseModel):
    """One object a tool's statement names, and the authority its slot needs for it."""

    tool: str
    slot: str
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
    unbound: list[str]
    default_connection: str | None = Field(
        description="The applier's default connection, if they have one."
    )
    defaulted: list[str] = Field(
        description=(
            "Unbound slots the applier's default connection runs for them; "
            "other users and schedules need the bind command."
        )
    )
    covered: bool = Field(
        description=(
            "Whether the applier's default connection may run the unbound slots "
            "of the version that runs: they applied it. False after an "
            "unchanged re-apply of a version someone else applied, or one that "
            "records no author: setting a default does not make it runnable."
        )
    )
    bind_command: str | None
    findings: list[Finding]
    checks: list[StaticCheck]
    suggested_requires: dict[str, Requires] = Field(
        description=(
            "What each checked slot's tools use, in `requires` form; {} when "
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
        description="An ixora/v3 agent's sources; empty for ixora/v2.",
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


def manifest_json_schema() -> dict[str, Any]:
    """The editor-facing JSON Schema for a v2 manifest."""
    schema = AgentManifest.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = (
        "https://github.com/ixora-ai/ixora/docs/schemas/agent-manifest.v2.schema.json"
    )
    schema["title"] = "Ixora agent manifest (ixora/v2)"
    return schema


def manifest_json_schema_v3() -> dict[str, Any]:
    """The editor-facing JSON Schema for a v3 manifest."""
    schema = AgentManifestV3.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = (
        "https://github.com/ixora-ai/ixora/docs/schemas/agent-manifest.v3.schema.json"
    )
    schema["title"] = "Ixora agent manifest (ixora/v3)"
    return schema
