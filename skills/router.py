"""``/skills`` — upload, list, inspect and delete platform skills.

Identity follows agno's components routes exactly: a create stamps
``request.state.user_id`` (what ``APIKeyAuthMiddleware`` sets; ``None`` on the
unauthenticated local stack), and reads/writes are scoped through agno's
``get_scoped_user_id`` — ``None`` (isolation off, or admin) sees and may write
everything. Ownership rules copy ``_require_write_ownership``: a scoped caller
cannot modify a shared row (403), and another owner's row is invisible (404).

Files travel in the request body, never on a shared filesystem, so the same
``ixora agents skills push ./dir`` works against a remote ``--url`` target.
"""

from __future__ import annotations

import asyncio
from typing import Any

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, HTTPException, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from skills.store import (
    SkillNameReservedError,
    SkillParseError,
    SkillRecord,
    SkillsStore,
)

skills_router = APIRouter(prefix="/skills", tags=["skills"])


class PushSkillRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        description=(
            "Fallback name when SKILL.md's frontmatter has none (the folder name)."
        ),
    )
    files: dict[str, str] = Field(
        description=(
            "Bundle contents keyed by relative path: SKILL.md plus references/… "
            "and scripts/… text files."
        )
    )


class SkillResponse(BaseModel):
    id: str
    name: str
    version: int
    user_id: str | None = None
    builtin: bool
    description: str
    frontmatter: dict[str, Any]
    scripts: list[str]
    references: list[str]
    content_hash: str
    created_at: str
    files: dict[str, str] | None = None


class SkillReferenceResponse(BaseModel):
    component_id: str
    name: str | None = None
    version: int = Field(description="The skill version this component pins")


class PushSkillResponse(SkillResponse):
    action: str  # created | unchanged
    referenced_by: list[SkillReferenceResponse] = Field(
        description=(
            "Components whose current config pins any version of this skill; "
            "a version older than the one returned needs a re-apply to move."
        )
    )


class SkillDetailResponse(SkillResponse):
    versions: list[int]


def get_skills_store() -> SkillsStore:
    """Process-wide store on the shared engine (overridable in tests)."""
    return SkillsStore()


def _identity(request: Request) -> tuple[str | None, str | None]:
    """``(creator_user_id, scoped_user_id)`` — agno's own split."""
    scoped = get_scoped_user_id(request)
    creator = scoped or getattr(request.state, "user_id", None)
    return (creator if isinstance(creator, str) else None), scoped


def _public(record: SkillRecord, *, include_files: bool = False) -> dict[str, Any]:
    return record.to_public(include_files=include_files)


def _push_sync(body: PushSkillRequest, creator: str | None) -> dict[str, Any]:
    store = get_skills_store()
    try:
        record, action = store.push(
            body.files, user_id=creator, fallback_name=body.name
        )
    except SkillParseError as exc:
        raise HTTPException(status_code=400, detail=exc.errors) from exc
    except SkillNameReservedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    refs = store.referenced_by(store.version_ids(record.name, user_id=record.user_id))
    return {**_public(record), "action": action, "referenced_by": refs}


def _list_sync(scoped: str | None) -> list[dict[str, Any]]:
    return [_public(r) for r in get_skills_store().list_skills(scoped_user_id=scoped)]


def _get_sync(
    name: str, scoped: str | None, version: int | None, include_files: bool
) -> dict[str, Any]:
    store = get_skills_store()
    record = store.get(name, scoped_user_id=scoped, version=version)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Skill '{name}' not found")
    return {
        **_public(record, include_files=include_files),
        "versions": store.versions(name, user_id=record.user_id),
    }


def _delete_sync(name: str, scoped: str | None) -> None:
    store = get_skills_store()
    record = store.get(name, scoped_user_id=scoped)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Skill '{name}' not found")
    if record.builtin:
        raise HTTPException(
            status_code=409, detail=f"Skill '{name}' is builtin and cannot be deleted"
        )
    if scoped is not None and record.user_id is None:
        raise HTTPException(status_code=403, detail="Cannot delete shared skill")
    ids = store.version_ids(name, user_id=record.user_id)
    users = sorted({r["component_id"] for r in store.referenced_by(ids)})
    if users:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Skill '{name}' is referenced by the current config of: "
                f"{', '.join(users)}. Re-apply those agents without it first."
            ),
        )
    store.delete(name, user_id=record.user_id)


@skills_router.post("", response_model=PushSkillResponse, status_code=201)
async def push_skill(request: Request, body: PushSkillRequest) -> dict[str, Any]:
    """Store a skill bundle as the next version (no-op when the content is unchanged)."""
    creator, _ = _identity(request)
    return await asyncio.to_thread(_push_sync, body, creator)


@skills_router.get("", response_model=list[SkillResponse])
async def list_skills(request: Request) -> list[dict[str, Any]]:
    """Latest visible version of every skill (owned rows shadow shared ones)."""
    _, scoped = _identity(request)
    return await asyncio.to_thread(_list_sync, scoped)


@skills_router.get("/{name}", response_model=SkillDetailResponse)
async def get_skill(
    request: Request,
    name: str = Path(description="Skill name"),
    version: int | None = Query(default=None, description="A specific version"),
    files: bool = Query(default=False, description="Include file contents"),
) -> dict[str, Any]:
    """One skill (latest unless ``version``) with its owner's version list."""
    _, scoped = _identity(request)
    return await asyncio.to_thread(_get_sync, name, scoped, version, files)


@skills_router.delete("/{name}", status_code=204)
async def delete_skill(
    request: Request, name: str = Path(description="Skill name")
) -> None:
    """Delete every version of an owned skill; builtin skills are reserved (409)."""
    _, scoped = _identity(request)
    await asyncio.to_thread(_delete_sync, name, scoped)
