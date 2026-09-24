"""``/skills`` — upload, list, inspect and delete platform skills.

Every skill is visible to every caller on the instance. A name has one owner:
the first push claims it for the caller (``request.state.user_id``, which agno
sets to the person's name or ``sa:<name>`` for a service account, as agent
owners are recorded). Only the owner or an admin may push the name again or
delete it; an admin is a caller agno's ``get_scoped_user_id`` leaves unscoped
(``None``).

Files travel in the request body, never on a shared filesystem, so the same
``ixora agents skills push ./dir`` works against a remote ``--url`` target.
"""

from __future__ import annotations

import asyncio
from typing import Any

from agno.os.middleware.user_scope import get_scoped_user_id
from fastapi import APIRouter, Path, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.errors import ApiError, ApiRoute
from skills.store import (
    SkillNameReservedError,
    SkillNameTakenError,
    SkillParseError,
    SkillRecord,
    SkillSecretError,
    SkillsStore,
)

skills_router = APIRouter(prefix="/skills", tags=["skills"], route_class=ApiRoute)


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
    owner: str | None = Field(
        description="Who pushed the name first (null for a builtin skill)"
    )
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
    """``(caller, scoped)``: who pushes, and agno's scope (``None`` = admin)."""
    scoped = get_scoped_user_id(request)
    caller = scoped or getattr(request.state, "user_id", None)
    return (caller if isinstance(caller, str) else None), scoped


def _not_found(name: str) -> ApiError:
    return ApiError(404, "skill_not_found", f"Skill '{name}' not found")


def _push_sync(
    body: PushSkillRequest, caller: str | None, is_admin: bool
) -> dict[str, Any]:
    store = get_skills_store()
    try:
        record, action = store.push(
            body.files, owner=caller, is_admin=is_admin, fallback_name=body.name
        )
    except SkillParseError as exc:
        raise ApiError(400, "skill_invalid", "; ".join(exc.errors)) from exc
    except SkillSecretError as exc:
        raise ApiError(400, "skill_secret_detected", str(exc)) from exc
    except SkillNameTakenError as exc:
        raise ApiError(409, "skill_name_taken", str(exc), owner=exc.owner) from exc
    except SkillNameReservedError as exc:
        raise ApiError(409, "skill_name_reserved", str(exc)) from exc
    refs = store.referenced_by(store.version_ids(record.name))
    return {**record.to_public(), "action": action, "referenced_by": refs}


def _list_sync() -> list[dict[str, Any]]:
    return [r.to_public() for r in get_skills_store().list_skills()]


def _get_sync(name: str, version: int | None, include_files: bool) -> dict[str, Any]:
    store = get_skills_store()
    record = store.get(name, version=version)
    if record is None:
        raise _not_found(name)
    return {
        **record.to_public(include_files=include_files),
        "versions": store.versions(name),
    }


def _delete_sync(name: str, scoped: str | None) -> None:
    store = get_skills_store()
    record: SkillRecord | None = store.get(name)
    if record is None:
        raise _not_found(name)
    if record.builtin:
        raise ApiError(
            409, "skill_builtin", f"Skill '{name}' is builtin and cannot be deleted"
        )
    if scoped is not None and scoped != record.owner:
        who = (
            f"belongs to {record.owner}; only {record.owner} or an admin"
            if record.owner
            else "has no owner; only an admin"
        )
        raise ApiError(403, "not_skill_owner", f"Skill '{name}' {who} may delete it.")
    users = sorted(
        {r["component_id"] for r in store.referenced_by(store.version_ids(name))}
    )
    if users:
        raise ApiError(
            409,
            "skill_in_use",
            f"Skill '{name}' is referenced by the current config of: "
            f"{', '.join(users)}. Re-apply those agents without it first.",
        )
    store.delete(name)


@skills_router.post("", response_model=PushSkillResponse, status_code=201)
async def push_skill(request: Request, body: PushSkillRequest) -> dict[str, Any]:
    """Store a skill bundle as the next version (no-op when the content is unchanged).

    The first push of a name claims it; later pushes need its owner or an admin.
    """
    caller, scoped = _identity(request)
    return await asyncio.to_thread(_push_sync, body, caller, scoped is None)


@skills_router.get("", response_model=list[SkillResponse])
async def list_skills() -> list[dict[str, Any]]:
    """The latest version of every skill on the instance, sorted by name."""
    return await asyncio.to_thread(_list_sync)


@skills_router.get("/{name}", response_model=SkillDetailResponse)
async def get_skill(
    name: str = Path(description="Skill name"),
    version: int | None = Query(default=None, description="A specific version"),
    files: bool = Query(default=False, description="Include file contents"),
) -> dict[str, Any]:
    """One skill (latest unless ``version``) with its version list."""
    return await asyncio.to_thread(_get_sync, name, version, files)


@skills_router.delete("/{name}", status_code=204)
async def delete_skill(
    request: Request, name: str = Path(description="Skill name")
) -> None:
    """Delete every version of a skill (its owner or an admin); builtin skills
    are reserved (409)."""
    _, scoped = _identity(request)
    await asyncio.to_thread(_delete_sync, name, scoped)
