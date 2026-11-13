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

from datetime import datetime
from typing import Annotated, Any, Literal

from agno.registry._reserved import RESERVED_MANAGER_IDS
from agno.utils.string import validate_component_id
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from connections.signon import SpecialAuthority
from runtime.authority import Finding

API_VERSION: Literal["ixora/v2"] = "ixora/v2"

SlotName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]
# Where a skill or toolkit lives; a bare name resolves personal → instance → builtin.
Scope = Literal["personal", "instance", "builtin"]


class ManifestError(ValueError):
    """A manifest that validates structurally but not against the bundle or
    the platform (HTTP 400)."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FileRef(_Strict):
    """A file in the bundle, relative to the manifest."""

    file: str = Field(description="Path relative to the manifest file.")


class SkillRef(_Strict):
    """A platform skill by name (its latest version unless pinned) or, on
    the client only, by local folder path — the CLI pushes it and rewrites the
    reference to ``{name, version}`` before sending the bundle."""

    name: str | None = Field(default=None, description="Skill name in the store.")
    scope: Scope | None = Field(
        default=None,
        description=(
            "Only this scope. Default: the applier's personal skill, else the "
            "instance one, else the builtin one."
        ),
    )
    owner: str | None = Field(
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

    name: str = Field(description="Toolkit name (see `ixora toolkits list`).")
    scope: Scope | None = Field(
        default=None,
        description=(
            "Only this scope. Default: the applier's personal toolkit, else the "
            "instance one, else the builtin one."
        ),
    )
    include_tools: list[str] | None = Field(
        default=None,
        description="Only these of the toolkit's tools (narrows its include_tools).",
    )
    exclude_tools: list[str] = Field(
        default_factory=list, description="Tools to leave out, besides the toolkit's."
    )
    confirm: list[str] = Field(
        default_factory=list,
        description="Tools that pause the run for approval, besides the toolkit's.",
    )


class RequiredObject(_Strict):
    """Authority to one IBM i object, as ``GRTOBJAUT`` would grant it."""

    object: str = Field(
        pattern=r"^[^/\s]+(/[^/\s]+)?$",
        description="LIBRARY for a *LIB, else LIBRARY/OBJECT (e.g. ORDLIB/ORDHDR).",
    )
    type: str = Field(
        pattern=r"^\*[A-Z]+$", description='Object type, e.g. "*LIB", "*FILE".'
    )
    authority: str = Field(
        min_length=1, description='Authority, e.g. "*USE", "*CHANGE", "*EXECUTE".'
    )


class SqlPrivilege(_Strict):
    """An SQL privilege, as ``GRANT <privilege> ON <on>`` would grant it."""

    privilege: str = Field(min_length=1, description="e.g. EXECUTE, SELECT.")
    on: str = Field(
        min_length=1, description="e.g. PROCEDURE ORDLIB.RELEASE_HOLD, TABLE X.Y."
    )


class Requires(_Strict):
    """What a slot's user profile needs. Guidance: reported, never enforced."""

    objects: list[RequiredObject] = Field(default_factory=list)
    sql_privileges: list[SqlPrivilege] = Field(default_factory=list)
    special_authorities: list[SpecialAuthority] = Field(default_factory=list)
    function_usage: list[str] = Field(
        default_factory=list, description="Function usage ids, e.g. QIBM_DB_SQLADM."
    )


class Profile(_Strict):
    """A slot: the authority a set of the agent's tools needs."""

    description: str | None = None
    requires: Requires = Field(default_factory=Requires)


class ManifestTools(_Strict):
    profile: SlotName | None = Field(
        default=None,
        description=(
            "Slot for the built-in IBM i tools, the toolsets, and tools without "
            "their own `profile:`. Defaults to the only slot when there is one."
        ),
    )
    toolsets: list[str] = Field(
        default_factory=list,
        description="Curated IBM i toolset names (see GET /toolsets).",
    )
    ibmi: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "SQL tools keyed by tool name — the `tools:` block of a "
            "sql-tools-config file."
        ),
    )
    ibmi_files: list[str] = Field(
        default_factory=list,
        description=(
            "sql-tools-config files whose `tools:` blocks join `ibmi`. Paths "
            "are relative to the manifest."
        ),
    )
    toolkits: list[str | ToolkitRef] = Field(
        default_factory=list,
        description=(
            "External MCP servers stored on the instance (ixora toolkits add); "
            "tools.toolsets are curated IBM i SQL bundles. Every call sends "
            "data to the toolkit's host, outside the instance."
        ),
    )


class AgentManifest(_Strict):
    """``kind: Agent`` — an IBM i agent: instructions, skills, and SQL tools."""

    apiVersion: Literal["ixora/v2"] = Field(
        default=API_VERSION, description="Manifest schema version."
    )
    kind: Literal["Agent"]
    id: str = Field(description="Stable agent id (URL-safe, no whitespace).")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    description: str | None = None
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
    profiles: dict[SlotName, Profile] = Field(
        default_factory=dict,
        description=(
            "Profile slots. None declared means one implicit slot, `default`."
        ),
    )
    tools: ManifestTools = Field(default_factory=ManifestTools)
    skills: list[str | SkillRef] = Field(
        default_factory=list,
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
            "Company tools: read Products, Projects and Tasks and propose a "
            "Project or Task. false leaves them off."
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

    @field_validator("id")
    @classmethod
    def _component_id(cls, value: str) -> str:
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


class SourceInfo(_Strict):
    """Where the bundle came from: git ref (tag or branch), commit, dirty flag."""

    ref: str | None = None
    commit: str | None = None
    dirty: bool = False


class Bundle(_Strict):
    """``POST /manifests:apply`` / ``:diff`` body: a manifest and its files."""

    manifest: AgentManifest
    files: dict[str, str] = Field(
        default_factory=dict,
        description="Referenced files by path relative to the manifest, as text.",
    )
    source: SourceInfo = Field(default_factory=SourceInfo)
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="The current version this apply replaces; 409 if another landed.",
    )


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


class VersionInfo(BaseModel):
    version: int
    stage: str
    ref: str | None
    commit: str | None
    dirty: bool | None
    created_at: datetime
    current: bool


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
        "https://github.com/ibmi-agi/ixora/docs/schemas/agent-manifest.v2.schema.json"
    )
    schema["title"] = "Ixora agent manifest (ixora/v2)"
    return schema
