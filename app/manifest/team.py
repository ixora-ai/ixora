"""Apply or diff a team manifest (``kind: Team``) against this instance.

A team manifest names applied ixora/v3 agents as its members and gives the
leader its instructions, model preference and mode. It compiles to an agno
team config, ``{id, name, description, mode, instructions, markdown,
members: [{type: agent, agent_id}]}``, with the definition beside it
(``ixora_definition``) and the stamp in ``metadata.ixora`` (``kind: Team``),
which makes the team read-only on agno's own routes (:mod:`app.manifest.guard`).
It stores no ``model``: the leader's model is resolved each time the team
loads (``app._agent_load``), from the manifest's preference while the
instance catalog holds it, else the instance default.

Each member must be a stored agent that a manifest applied as ixora/v3 and
that the applier may see under agno's catalog rule (their own, unowned, or
published). A code-defined agent, a Studio-built agent and a team are refused.

Each written version pins every member at its current version, through
agno's own link rows (:func:`_member_links`), as agno's routes and Platform
Builder do: the team runs the pinned member versions until it is applied
again. The pins are not part of the digest, so the same file applied again
is ``unchanged`` when every pin is current, and ``repinned`` (a new version
with the same definition) when a member has moved on.

Steps, as for an agent (:mod:`app.manifest.apply`): an id reserved for an
agent the built-in IBM i team needs is refused first, to everyone (409
``team_id_reserved``); then the bundle compiles; an apply (not a diff) needs the
applier to hold ``agents:<id>:run`` for every member (403
``member_run_denied``), as the team's runs do (:func:`runtime.guard.
member_refusal`); the id must be free or a team a
manifest defines (409 ``team_id_taken`` / ``team_archived``); a team that
exists changes only by its owner or an admin (403 ``not_agent_owner``);
``expected_version`` must be current, and ``0`` means the team must not
exist yet (409 ``version_conflict``, before the owner check).
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from dataclasses import dataclass
from typing import Any

from agno.db.base import ComponentType

from app.manifest.apply import ApplyConflict, _Current, _load_current, _write
from app.manifest.bundle import resolve_instructions
from app.manifest.compile import DEFINITION_KEY, _refuse_secrets, canonical_json
from app.manifest.diff import classify_team
from app.manifest.schema import (
    API_VERSION_V3,
    ManifestError,
    MemberPin,
    MemberState,
    SourceInfo,
    TeamApplyResult,
    TeamBundle,
)
from auth.principals import Principal
from db import get_postgres_db
from runtime.agents import (
    MANAGED_BY,
    code_components,
    require_owner,
    stored_agent,
)
from runtime.models import catalog_model_ids

TEAM_KIND = "Team"


def check_member_links() -> Any:
    """agno's ``_resolve_member_links``, after checking it still builds the
    link rows agno's team loader reads (``link_kind``, ``child_component_id``,
    ``child_version``). Stops the import, and the boot (``app.factory``),
    when it moved: a team written with rows of another shape would load its
    members at their current versions, not the pinned ones."""
    import agno.os.routers.components.components as components

    resolve = getattr(components, "_resolve_member_links", None)
    if resolve is None:
        raise RuntimeError(
            "agno no longer has _resolve_member_links: team manifests could "
            "not pin their members (app.manifest.team)"
        )
    params = list(inspect.signature(resolve).parameters)
    source = inspect.getsource(resolve)
    if params[:2] != ["config", "db"] or not all(
        key in source
        for key in ('"link_kind": "member"', '"child_component_id"', '"child_version"')
    ):
        raise RuntimeError(
            "agno's _resolve_member_links changed its signature or its link "
            "rows: team manifests could not pin their members (app.manifest.team)"
        )
    return resolve


_resolve_member_links = check_member_links()


@dataclass(frozen=True)
class CompiledTeam:
    team_id: str
    config: dict[str, Any]
    definition: dict[str, Any]
    digest: str
    warnings: list[str]


def _check_member(member_id: str, scoped_user_id: str | None) -> None:
    """Refuse (ManifestError) a member that is not an applied ixora/v3 agent
    the applier may see."""
    if code_components(member_id):
        raise ManifestError(
            f"members: {member_id!r} is a code-defined agent or team; a team's "
            "members are agents applied with `ixora agents apply`."
        )
    agent = stored_agent(member_id, scoped_user_id)
    if agent is None:
        component = get_postgres_db().get_component(member_id, user_id=scoped_user_id)
        if component is not None and component.get("component_type") != "agent":
            raise ManifestError(
                f"members: {member_id!r} is a {component.get('component_type')}; "
                "a team's members are agents."
            )
        raise ManifestError(
            f"members: no agent {member_id!r} that you may see; apply it first "
            "with `ixora agents apply`."
        )
    if not agent.from_manifest or agent.ixora.get("manifest") != API_VERSION_V3:
        raise ManifestError(
            f"members: {member_id!r} was not applied from an ixora/v3 manifest; "
            "a team's members are agents applied with `ixora agents apply`."
        )


def compile_team(bundle: TeamBundle, scoped_user_id: str | None) -> CompiledTeam:
    """The team config, definition and digest of ``bundle``; raises
    ManifestError for a missing instructions file, a credential in the text,
    or a member that is not an applied ixora/v3 agent the applier may see."""
    manifest = bundle.manifest
    instructions = resolve_instructions(manifest.instructions, bundle.files)
    _refuse_secrets(instructions, manifest.description)
    for member in manifest.members:
        _check_member(member, scoped_user_id)
    warnings: list[str] = []
    if manifest.model is not None and manifest.model not in catalog_model_ids():
        warnings.append(
            f"model {manifest.model!r} is not in this instance's catalog; the "
            "leader runs on the instance default."
        )
    definition: dict[str, Any] = json.loads(
        canonical_json(
            {
                "apiVersion": API_VERSION_V3,
                "kind": TEAM_KIND,
                "id": manifest.id,
                "name": manifest.name,
                "description": manifest.description,
                "instructions": instructions,
                "model": manifest.model,
                "mode": manifest.mode,
                "members": manifest.members,
            }
        )
    )
    digest = hashlib.sha256(canonical_json(definition).encode()).hexdigest()
    stamp = {
        "manifest": API_VERSION_V3,
        "kind": TEAM_KIND,
        "managed_by": MANAGED_BY,
        "digest": digest,
        "source": bundle.source.model_dump(),
        "model_hint": manifest.model,
    }
    config: dict[str, Any] = {
        "id": manifest.id,
        "name": manifest.name,
        **({"description": manifest.description} if manifest.description else {}),
        **({"instructions": instructions} if instructions else {}),
        "mode": manifest.mode,
        "markdown": True,
        "members": [{"type": "agent", "agent_id": m} for m in manifest.members],
        "metadata": {"ixora": stamp},
        DEFINITION_KEY: definition,
    }
    return CompiledTeam(manifest.id, config, definition, digest, warnings)


def _member_links(config: dict[str, Any]) -> list[dict[str, Any]]:
    """agno's link rows for ``config``'s members: each pinned at its current
    version."""
    links, unresolved = _resolve_member_links(config, get_postgres_db(), None)
    if unresolved:
        raise ManifestError(
            f"members: {', '.join(unresolved)} could not be found; apply them first."
        )
    return list(links)


def _pins(db: Any, team_id: str, version: int | None) -> dict[str, int | None]:
    """The member versions a version of the team pins, by member id."""
    if version is None:
        return {}
    return {
        link["child_component_id"]: link.get("child_version")
        for link in db.get_links(team_id, version) or []
        if link.get("link_kind") == "member" and link.get("child_component_id")
    }


def _state(
    db: Any, agent_id: str, pinned: int | None, component: dict[str, Any] | None
) -> MemberState:
    """How the team runs the member ``agent_id`` it pins at ``pinned``."""
    from toolbox.runtime import _served

    if component is None:
        return "gone"
    current = component.get("current_version")
    if pinned is None or pinned == current:
        return "current"
    old = (db.get_config(agent_id, version=pinned) or {}).get("config")
    now = (db.get_config(agent_id, version=current) or {}).get("config")
    served = _served(old)
    if served is not None and served != _served(now):
        return "blocked"
    return "stale"


def member_pins(
    team_id: str,
    members: list[str],
    pins: dict[str, int | None],
    previous: dict[str, int | None] | None = None,
    scoped_user_id: str | None = None,
) -> list[MemberPin]:
    """Each member of a team version with ``pins``, its current version and
    the state the team runs it in; ``previous`` are the pins an apply
    replaced. A member that ``scoped_user_id`` (agno's scoped user id) may
    not see under agno's catalog rule shows only its id and pins, in state
    ``hidden``."""
    db = get_postgres_db()
    out: list[MemberPin] = []
    for agent_id in members:
        component = db.get_component(agent_id)
        pinned = pins.get(agent_id)
        if (
            component is not None
            and scoped_user_id is not None
            and db.get_component(agent_id, user_id=scoped_user_id) is None
        ):
            out.append(
                MemberPin(
                    agent_id=agent_id,
                    name=None,
                    pinned_version=pinned,
                    previous_pinned_version=(previous or {}).get(agent_id),
                    current_version=None,
                    state="hidden",
                )
            )
            continue
        out.append(
            MemberPin(
                agent_id=agent_id,
                name=None if component is None else component.get("name"),
                pinned_version=pinned,
                previous_pinned_version=(previous or {}).get(agent_id),
                current_version=(
                    None if component is None else component.get("current_version")
                ),
                state=_state(db, agent_id, pinned, component),
            )
        )
    return out


def _agent_members(config: Any) -> list[str]:
    members = config.get("members") if isinstance(config, dict) else None
    return [
        str(m["agent_id"])
        for m in members or []
        if isinstance(m, dict) and m.get("type") == "agent" and m.get("agent_id")
    ]


def team_members(team_id: str, scoped_user_id: str | None) -> list[MemberPin] | None:
    """The members of the stored team ``team_id`` at its current version,
    with their pins and states; ``None`` when the caller may not see such a
    team (agno's catalog rule)."""
    db = get_postgres_db()
    component = db.get_component(
        team_id, component_type=ComponentType.TEAM, user_id=scoped_user_id
    )
    if component is None:
        return None
    row = db.get_config(team_id)
    if row is None:
        return []
    return member_pins(
        team_id,
        _agent_members(row.get("config")),
        _pins(db, team_id, row.get("version")),
        scoped_user_id=scoped_user_id,
    )


def _decide(
    compiled: CompiledTeam,
    bundle: TeamBundle,
    principal: Principal,
    write: bool,
    scoped_user_id: str | None,
    creator: str | None,
) -> TeamApplyResult:
    db = get_postgres_db()
    team_id = compiled.team_id
    current: _Current = _load_current(db, team_id, scoped_user_id, ComponentType.TEAM)
    expected = bundle.expected_version
    if expected == 0 and current.exists:
        raise ApplyConflict(
            f"Team '{team_id}' already exists at version {current.version}, and "
            "this apply creates a team (expected_version 0). Apply it without "
            "expected_version 0 to change the team, or choose another id.",
            current.version,
        )
    if write and current.exists:
        require_owner(team_id, current.owner, scoped_user_id)
    if expected not in (None, 0) and expected != current.version:
        actual = (
            f"it is {current.version}: another apply landed first"
            if current.version is not None
            else "the team does not exist"
        )
        raise ApplyConflict(
            f"Expected version {expected} of '{team_id}' to be current, but {actual}.",
            current.version,
        )
    members = list(compiled.definition["members"])
    links = _member_links(compiled.config)
    pins = {link["child_component_id"]: link["child_version"] for link in links}
    previous = _pins(db, team_id, current.version) if current.exists else {}
    if current.exists and current.digest == compiled.digest:
        if all(previous.get(m) == pins.get(m) for m in members):
            return TeamApplyResult(
                team_id=team_id,
                action="unchanged",
                version=current.version,
                previous_version=current.version,
                source=current.source or SourceInfo(),
                previous_source=current.source,
                changes=[],
                warnings=compiled.warnings,
                members=member_pins(team_id, members, previous, previous),
            )
        action = "repinned"
        changes = []
    elif current.exists:
        action = "updated"
        changes = classify_team(current.definition or {}, compiled.definition)
    else:
        action = "created"
        changes = []
    version = (
        _write(
            db,
            team_id,
            compiled.config,
            current,
            bundle.source.commit,
            principal.name,
            creator,
            component_type=ComponentType.TEAM,
            links=links,
        )
        if write
        else None
    )
    return TeamApplyResult(
        team_id=team_id,
        action=action,  # type: ignore[arg-type]
        version=version,
        previous_version=current.version,
        source=bundle.source,
        previous_source=current.source,
        changes=changes,
        warnings=compiled.warnings,
        members=member_pins(
            team_id, members, pins, previous if current.exists else None
        ),
    )


def refuse_reserved_team(team_id: str) -> None:
    """409 ``team_id_reserved`` for an id of :data:`runtime.agents.
    BUILTIN_IDS`, for every caller, an admin included: those ids name the
    agents the built-in IBM i team needs, never a team."""
    from app.errors import ApiError
    from runtime.agents import BUILTIN_IDS

    if team_id in BUILTIN_IDS:
        raise ApiError(
            409,
            "team_id_reserved",
            f"{team_id} is reserved for an agent the built-in IBM i team needs, "
            "so no team may take it. Choose another id.",
        )


class MemberRunDenied(PermissionError):
    """The applier may not run a member (HTTP 403 ``member_run_denied``)."""


def refuse_unrunnable(team_id: str, members: list[str], scopes: list[str]) -> None:
    """Raise :class:`MemberRunDenied` when ``scopes`` (the applier's) do not
    hold ``agents:<id>:run`` for a member: a team's runs need it for every
    member (:func:`runtime.guard.member_refusal`)."""
    from auth.scopes import holds

    for member in members:
        if not holds(scopes, f"agents:{member}:run"):
            raise MemberRunDenied(
                f"Team {team_id} names agent {member}, which you may not run: "
                f"a team's members need agents:{member}:run, as its runs do."
            )


async def run(
    bundle: TeamBundle,
    principal: Principal,
    *,
    write: bool,
    scoped_user_id: str | None = None,
    creator: str | None = None,
    scopes: list[str] | None = None,
) -> TeamApplyResult:
    """Apply (``write=True``) or diff a team bundle as ``principal``
    (module docs). ``scoped_user_id`` and ``creator`` are as for an agent's
    apply (:func:`app.manifest.apply.run`); an apply also needs ``scopes``
    (the applier's) to hold the run scope of every member."""
    refuse_reserved_team(bundle.manifest.id)
    compiled = await asyncio.to_thread(compile_team, bundle, scoped_user_id)
    if write:
        refuse_unrunnable(
            compiled.team_id, list(compiled.definition["members"]), scopes or []
        )
    return await asyncio.to_thread(
        _decide, compiled, bundle, principal, write, scoped_user_id, creator
    )
