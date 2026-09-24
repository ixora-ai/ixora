"""``/skills`` — upload, list, inspect and delete platform skills.

Every skill lives in one scope (``skills.store``): ``builtin`` (the image's
``.skills/``, read-only), ``instance`` (admins push and delete it; everyone
sees it) or ``personal`` (the pushing person's own; only they and admins see
it). The caller is the principal the caller middleware resolved: a service
account pushes into its person's personal scope.

- A list shows builtin, instance and the caller's personal skills; an admin
  adds ``?all=true`` for everyone's personal ones.
- A name resolves for the caller: their personal skill, then the instance
  one, then the builtin one. ``?scope=`` picks a scope; ``?owner=`` (admin
  only) addresses another person's personal skill.
- Someone else's personal skill is 404 to a member, never 403, so its
  existence does not leak.

Files travel in the request body, never on a shared filesystem, so the same
``ixora agents skills push ./dir`` works against a remote ``--url`` target.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from skills.store import (
    BUILTIN,
    INSTANCE,
    PERSONAL,
    Scope,
    SkillParseError,
    SkillSecretError,
    SkillsStore,
    scope_label,
)

skills_router = APIRouter(prefix="/skills", tags=["skills"], route_class=ApiRoute)

_SCOPE = Query(
    default=None,
    description="Only this scope (a name otherwise resolves personal → instance → builtin).",
)
_OWNER = Query(
    default=None,
    description="Another person's personal skill (admin only; implies scope=personal).",
)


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
    scope: Literal["personal", "instance"] = Field(
        default="personal",
        description="personal (yours) or instance (everyone's; admin only).",
    )


class SkillResponse(BaseModel):
    id: str
    name: str
    version: int
    scope: Scope
    owner: str | None = Field(
        description="The person whose personal skill it is; null in other scopes"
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


def _admin_required(detail: str) -> ApiError:
    return ApiError(403, "admin_required", detail)


def _namespace(
    store: SkillsStore,
    principal: Principal,
    name: str,
    scope: Scope | None,
    owner: str | None,
) -> tuple[Scope, str | None]:
    """The namespace ``name`` addresses for the caller; 404 when none has it."""
    if owner is not None:
        if not principal.is_admin:
            raise _admin_required("Only an admin may address another person's skill.")
        if scope not in (None, PERSONAL):
            raise ApiError(
                422, "invalid_request", "owner applies to scope=personal only"
            )
        found: tuple[Scope, str | None] | None = (
            (PERSONAL, owner)
            if store.versions(name, scope=PERSONAL, owner=owner)
            else None
        )
        scope = PERSONAL
    else:
        found = store.resolve(name, person=principal.name, scope=scope)
    if found is None:
        where = (
            "" if scope is None else f" ({scope_label(scope, owner or principal.name)})"
        )
        raise ApiError(404, "skill_not_found", f"Skill '{name}'{where} not found")
    return found


def _push_sync(body: PushSkillRequest, principal: Principal) -> dict[str, Any]:
    if body.scope == INSTANCE and not principal.is_admin:
        raise _admin_required("Only an admin may push an instance skill.")
    store = get_skills_store()
    owner = principal.name if body.scope == PERSONAL else None
    try:
        record, action = store.push(
            body.files,
            scope=body.scope,
            owner=owner,
            pushed_by=principal.name,
            fallback_name=body.name,
        )
    except SkillParseError as exc:
        raise ApiError(400, "skill_invalid", "; ".join(exc.errors)) from exc
    except SkillSecretError as exc:
        raise ApiError(400, "skill_secret_detected", str(exc)) from exc
    refs = store.referenced_by(
        store.version_ids(record.name, scope=record.scope, owner=record.owner)
    )
    return {**record.to_public(), "action": action, "referenced_by": refs}


def _list_sync(
    principal: Principal, scope: Scope | None, owner: str | None, everyone: bool
) -> list[dict[str, Any]]:
    if (owner is not None or everyone) and not principal.is_admin:
        raise _admin_required(
            "Only an admin may list another person's skills (owner, all)."
        )
    if owner is not None:
        if scope not in (None, PERSONAL):
            raise ApiError(
                422, "invalid_request", "owner applies to scope=personal only"
            )
        records = get_skills_store().list_skills(person=owner, scope=PERSONAL)
    else:
        records = get_skills_store().list_skills(
            person=principal.name, everyone=everyone, scope=scope
        )
    return [r.to_public() for r in records]


def _get_sync(
    principal: Principal,
    name: str,
    scope: Scope | None,
    owner: str | None,
    version: int | None,
    include_files: bool,
) -> dict[str, Any]:
    store = get_skills_store()
    found, found_owner = _namespace(store, principal, name, scope, owner)
    record = store.get(name, scope=found, owner=found_owner, version=version)
    if record is None:
        where = scope_label(found, found_owner)
        raise ApiError(
            404, "skill_not_found", f"Skill '{name}' ({where}) has no version {version}"
        )
    return {
        **record.to_public(include_files=include_files),
        "versions": store.versions(name, scope=found, owner=found_owner),
    }


def _delete_sync(
    principal: Principal, name: str, scope: Scope | None, owner: str | None
) -> None:
    store = get_skills_store()
    found, found_owner = _namespace(store, principal, name, scope, owner)
    label = f"'{name}' ({scope_label(found, found_owner)})"
    if found == BUILTIN:
        raise ApiError(
            409, "skill_builtin", f"Skill {label} is builtin and cannot be deleted"
        )
    if found == INSTANCE and not principal.is_admin:
        raise _admin_required(f"Skill {label} — only an admin can delete it.")
    ids = store.version_ids(name, scope=found, owner=found_owner)
    users = sorted({r["component_id"] for r in store.referenced_by(ids)})
    if users:
        raise ApiError(
            409,
            "skill_in_use",
            f"Skill {label} is referenced by the current config of: "
            f"{', '.join(users)}. Re-apply those agents without it first.",
        )
    store.delete(name, scope=found, owner=found_owner)


@skills_router.post("", response_model=PushSkillResponse, status_code=201)
async def push_skill(
    body: PushSkillRequest, principal: Principal = Depends(current_principal)
) -> dict[str, Any]:
    """Store a skill bundle as the next version in the caller's personal scope,
    or the instance scope (admin); a no-op when the content is unchanged."""
    return await asyncio.to_thread(_push_sync, body, principal)


@skills_router.get("", response_model=list[SkillResponse])
async def list_skills(
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
    all: bool = Query(  # noqa: A002 — the query parameter's name
        default=False, description="Every person's personal skills too (admin only)."
    ),
) -> list[dict[str, Any]]:
    """The latest version of each skill the caller sees, sorted by name."""
    return await asyncio.to_thread(_list_sync, principal, scope, owner, all)


@skills_router.get("/{name}", response_model=SkillDetailResponse)
async def get_skill(
    name: str = Path(description="Skill name"),
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
    version: int | None = Query(default=None, description="A specific version"),
    files: bool = Query(default=False, description="Include file contents"),
) -> dict[str, Any]:
    """One skill (latest unless ``version``) with its version list."""
    return await asyncio.to_thread(
        _get_sync, principal, name, scope, owner, version, files
    )


@skills_router.delete("/{name}", status_code=204)
async def delete_skill(
    name: str = Path(description="Skill name"),
    principal: Principal = Depends(current_principal),
    scope: Scope | None = _SCOPE,
    owner: str | None = _OWNER,
) -> None:
    """Delete every version of a skill in its scope: a personal one by its
    owner or an admin, an instance one by an admin; builtin skills are
    read-only (409)."""
    await asyncio.to_thread(_delete_sync, principal, name, scope, owner)
