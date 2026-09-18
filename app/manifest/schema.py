"""Manifest v1 — the pydantic schema for ``*.agent.yaml``.

The manifest is an **input format**, never a storage format: the compiler in
:mod:`app.manifest.compile` turns it into the agno component config that
``POST /components`` stores, and only that config is persisted. A schema change
here is therefore a compiler change, never a data migration.

Conventions (see the tracking issue, ixora#275):

- ``apiVersion`` selects the schema; ``kind`` is the discriminator.
- Keys are snake_case. Fields that map one-to-one onto an agno ``Agent`` field
  keep agno's name and travel under ``options`` so agno's docs stay the docs.
  Only fields with Ixora semantics are top-level.
- ``extra="forbid"`` on every model: a typo'd key is a 422, never a silently
  dropped field.
- Client-side forms (``instructions: {file: …}``, ``tools.ibmi_files``) are part
  of the schema so editors validate them, but the compiler refuses them
  unresolved — the CLI reads the files and ships their contents.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

API_VERSION: Literal["ixora/v1"] = "ixora/v1"
STAGES: tuple[str, ...] = ("published", "draft")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FileRef(_Strict):
    """A client-side file reference; the CLI replaces it with the file's text."""

    file: str = Field(description="Path relative to the manifest file.")


class SkillRef(_Strict):
    """A platform skill by name (latest visible version unless pinned) or, on
    the client only, by local folder path — the CLI pushes it first."""

    name: str | None = Field(default=None, description="Skill name in the store.")
    version: int | None = Field(default=None, description="Pin a version.")
    path: str | None = Field(
        default=None,
        description="Local skill folder the CLI pushes before compiling.",
    )

    @model_validator(mode="after")
    def _name_xor_path(self) -> SkillRef:
        if bool(self.name) == bool(self.path):
            raise ValueError("a skill reference needs exactly one of name or path")
        if self.path and self.version is not None:
            raise ValueError("version applies to a named skill, not a path")
        return self


class ManifestTools(_Strict):
    toolsets: list[str] = Field(
        default_factory=list,
        description="Curated IBM i toolset names (see GET /toolsets).",
    )
    ibmi: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Custom Db2-for-i SQL tools keyed by tool name — the `tools:` block "
            "of a sql-tools-config file. Stored in config.dependencies.ibmi_tools."
        ),
    )
    ibmi_files: list[str] = Field(
        default_factory=list,
        description=(
            "sql-tools-config files whose `tools:` blocks the CLI merges into "
            "`ibmi` before compiling. Paths are relative to the manifest."
        ),
    )


class AgentManifest(_Strict):
    """``kind: Agent`` — an IBM i agent built on the CLI-backed IBMiToolkit."""

    apiVersion: Literal["ixora/v1"] = Field(
        default=API_VERSION, description="Manifest schema version."
    )
    kind: Literal["Agent"] = "Agent"
    id: str | None = Field(
        default=None,
        description=(
            "Stable component id. Omit to let AgentOS mint one from the name "
            "(suffixed per user when the caller is scoped)."
        ),
    )
    name: str | None = Field(default=None, description="Display name.")
    description: str | None = None
    model: str | None = Field(
        default=None,
        description="`provider:model-id`, e.g. anthropic:claude-sonnet-4-6.",
    )
    instructions: str | FileRef | None = Field(
        default=None, description="System instructions, inline or `{file: path}`."
    )
    tools: ManifestTools | None = None
    skills: list[str | SkillRef] | None = Field(
        default=None,
        description=(
            "Platform skills the agent may load: a name (latest visible "
            "version), {name, version} to pin, or {path} for the CLI to push."
        ),
    )
    knowledge: str | None = Field(
        default=None, description="Knowledge base display name."
    )
    learning: bool | str | None = Field(
        default=None,
        description=(
            "`true` wires the shared learning machine, `false` detaches, a "
            "string names a registered machine."
        ),
    )
    db: str | None = Field(default=None, description="Registry database id.")
    stage: Literal["published", "draft"] | None = None
    options: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Raw agno Agent fields under agno's own names (num_history_runs, "
            "markdown, …). `tools`, `dependencies` and `db` are protected and "
            "ignored with a warning."
        ),
    )
    metadata: dict[str, Any] | None = None


class CompileRequest(_Strict):
    manifest: AgentManifest
    base: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The component's current config for a sparse merge (update): only "
            "the manifest fields present are applied onto it."
        ),
    )


class CompiledComponent(BaseModel):
    """Exactly the body agno's ``POST /components`` (``ComponentCreate``) takes."""

    component_id: str | None = None
    component_type: Literal["agent"] = "agent"
    name: str
    description: str | None = None
    metadata: dict[str, Any] | None = None
    config: dict[str, Any]
    stage: str


class CompileResolved(BaseModel):
    model: str | None = None
    toolsets: list[str] = Field(default_factory=list)
    ibmi_tools: int = 0
    skills: list[dict[str, Any]] = Field(default_factory=list)


class CompileResponse(BaseModel):
    component: CompiledComponent
    warnings: list[str] = Field(default_factory=list)
    resolved: CompileResolved


def manifest_json_schema() -> dict[str, Any]:
    """The editor-facing JSON Schema for a v1 manifest."""
    schema = AgentManifest.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = (
        "https://github.com/ibmi-agi/ixora/docs/schemas/agent-manifest.v1.schema.json"
    )
    schema["title"] = "Ixora agent manifest (ixora/v1)"
    return schema
