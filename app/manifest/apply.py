"""Apply or diff a manifest bundle against this instance.

Both run one pipeline; diff stops before the write:

1. compile the bundle;
2. load the agent's current published version (409 when the id belongs to a
   code-defined agent, an archived component, or one no manifest defined);
3. apply to an agent that exists: the caller must own it or be an admin, as
   agno's own component routes require (403 ``not_agent_owner``;
   :func:`runtime.agents.require_owner`);
4. ``expected_version`` given and not current → 409;
5. same digest as the current version → ``unchanged``;
6. apply writes a new published version through agno's component store, with
   the git source in its stamp (``metadata.ixora.source``), the commit as its
   notes, and the applier's name in its stamp (``metadata.ixora.applied_by``:
   not part of the digest, so an identical re-apply by someone else is
   ``unchanged`` and keeps the author). The first apply makes the creator the
   component's owner (agno's ``user_id``): the person's name, or ``sa:<name>``
   for a service account. An agent that attaches a shared file store is
   refused (403 ``file_store_private``) when the store is private to another
   owner, a diff included, and the first apply with a store's name makes the
   agent's owner the store's (:mod:`filesystems.stores`); the instance's
   ``notes`` store is neither checked nor claimed. The result names
   the owner (``owner``), and an admin's apply or diff that changes an agent
   someone else owns warns that the owner stays theirs
   (:func:`owner_notice`);
7. classify the changes against the current definition;
8. report static checks of each ibmi source's tools with the ``requires``
   they suggest, and — for sources whose ``requires`` or connection changed,
   and on the first apply — authority findings from the connection's user
   profile, with a note when that profile has ``*ALLOBJ``.

Static checks run for every diff, the definition changed or not, so an agent
applied earlier still gets its suggested ``requires``; an apply runs them only
when it writes. They run only through a connection the caller owns, an
instance connection, or any connection for an admin: a check runs as the
connection's user profile, and its answer tells what that profile may do. A
diff of an inline source the instance has no connection for yet skips it with
a note.

Nothing here blocks on authority: ``requires`` is optional guidance (warn only).

The manifest's sources (:mod:`sources.service`): an apply resolves their
secrets, checks them against Toolbox and signs on to its IBM i sources after
step 4 and before anything is written, and stores them after step 6, also when
the definition is unchanged (a rotated password). When the write fails, the
agent-owned connections this apply created are removed; one it changed keeps
the change. A diff sends no secrets: it reports each source as new, changed,
unchanged or removed from the definitions alone.

The result names each toolkit of the definition that runs (a diff's would-be
one) with the scope its name resolved to for the applier (and the person, for
a personal one) and its host: every call through it sends data to that host,
outside the instance. It names each skill the same way, with its pinned
version.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from agno.db.base import ComponentType

from app.manifest.checks import CheckResult, static_checks
from app.manifest.compile import DEFINITION_KEY, Compiled, compile_bundle
from app.manifest.diff import authority_sources, classify
from app.manifest.schema import (
    ApplyResult,
    Bundle,
    Change,
    Lend,
    SourceInfo,
    SourceResult,
    StaticCheck,
)
from auth.principals import Principal
from connections.service import (
    Connection,
    ConnectionsError,
    ConnectionTarget,
    get_connections_service,
)
from db import get_postgres_db
from filesystems.stores import RESERVED, check_attach, claim
from runtime.agents import (
    code_components,
    is_manifest_managed,
    ixora_metadata,
    require_owner,
)
from runtime.authority import (
    Finding,
    allobj_note,
    check_slots,
    checks_running,
    take_check_place,
    too_many_requirements,
)
from vault.errors import VaultError

Action = Literal["created", "updated", "unchanged"]


class ApplyConflict(Exception):
    """The apply cannot land on the agent as it is now (HTTP 409).

    ``error_id`` is ``version_conflict`` when another version landed first,
    ``agent_id_taken`` when the id belongs to an agent no manifest defines,
    and ``agent_archived`` when it belongs to an archived one.
    """

    def __init__(
        self,
        detail: str,
        current_version: int | None,
        *,
        error_id: str = "version_conflict",
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.current_version = current_version
        self.error_id = error_id


def stamp_source(config: Mapping[str, Any]) -> SourceInfo:
    """The git source a version's stamp records (empty for a Studio version)."""
    source = ixora_metadata(config).get("source")
    return (
        SourceInfo.model_validate(source) if isinstance(source, dict) else SourceInfo()
    )


@dataclass(frozen=True)
class _Current:
    exists: bool
    version: int | None = None
    source: SourceInfo | None = None
    digest: str | None = None
    definition: dict[str, Any] | None = None
    # agno's ``components.user_id``.
    owner: str | None = None
    # The stored learning mode (``dependencies.learning``).
    learning: str | None = None


@dataclass(frozen=True)
class _Outcome:
    action: Action
    version: int | None
    previous_version: int | None
    source: SourceInfo
    previous_source: SourceInfo | None
    changes: list[Change]
    authority_sources: set[str]
    # The agent's sources (:mod:`sources.service`), and the personal
    # connections the apply lends (a diff's would-be lends).
    sources: list[SourceResult] = field(default_factory=list)
    lends: list[Lend] = field(default_factory=list)
    # Who owns the agent: its owner, or for a create, the creator.
    owner: str | None = None


def owner_notice(
    noun: str,
    owner: str | None,
    creator: str | None,
    scoped_user_id: str | None,
    action: str,
) -> str | None:
    """The warning an admin's apply or diff gets when it changes an agent or
    team (``noun``) that someone else owns; the owner stays the same. None
    when the caller's own owner id (``creator``) is unknown, since nothing
    then says the owner is someone else."""
    if (
        scoped_user_id is not None
        or owner is None
        or creator is None
        or owner == creator
        or action == "unchanged"
    ):
        return None
    return (
        f"Owned by {owner}, not you: this apply changes their {noun} and the "
        f"owner stays {owner}."
    )


def _holder(component_type: Any, managed: bool, archived: bool) -> str:
    """What holds an id, for a refusal: ``an agent no manifest defines``,
    ``an archived team defined by a team manifest``."""
    if component_type == "agent":
        noun = "agent " + (
            "defined by a manifest" if managed else "no manifest defines"
        )
    elif component_type == "team":
        noun = "team " + (
            "defined by a team manifest" if managed else "no manifest defines"
        )
    else:
        noun = str(component_type)
    if archived:
        return f"an archived {noun}"
    return f"{'an' if noun[0] in 'aeiou' else 'a'} {noun}"


def _load_current(
    db: Any,
    agent_id: str,
    scoped_user_id: str | None,
    component_type: ComponentType = ComponentType.AGENT,
) -> _Current:
    """The component a manifest of ``component_type`` applies to (an agent,
    or a team: its refusals say ``team_id_taken`` and ``team_archived``).

    The id is taken (``*_id_taken``) by a code-defined component, by a
    component of the other kind, archived or not, and by a live component of
    this kind that no manifest defines; each refusal names what holds it.
    ``*_archived`` is an archived component of this kind."""
    noun = component_type.value
    if code_components(agent_id):
        # AgentOS serves the code-defined component; a stored one would never run.
        raise ApplyConflict(
            f"'{agent_id}' is a code-defined agent or team on this instance; "
            "choose another id.",
            None,
            error_id=f"{noun}_id_taken",
        )
    # agno's catalog rule: a scoped caller sees its own rows (archived ones
    # included), unowned rows, and live published rows.
    component = db.get_component(agent_id, user_id=scoped_user_id, include_deleted=True)
    if component is None:
        if scoped_user_id is not None and db.get_component(
            agent_id, include_deleted=True
        ):
            # Another member's draft or archived row. Vague, as agno's own
            # create is: neither its existence nor its state is told.
            raise ApplyConflict(
                f"'{agent_id}' is not available; choose another id.",
                None,
                error_id=f"{noun}_id_taken",
            )
        return _Current(exists=False)
    version = component.get("current_version")
    managed = is_manifest_managed(component.get("metadata"))
    archived = component.get("deleted_at") is not None
    # Another kind holds the id, archived or not: restoring it would not
    # free the id, so the refusal says what holds it.
    kind = component.get("component_type")
    if kind != component_type.value or (not archived and not managed):
        raise ApplyConflict(
            f"'{agent_id}' is {_holder(kind, managed, archived)}; choose another id.",
            None if archived else version,
            error_id=f"{noun}_id_taken",
        )
    if archived:
        raise ApplyConflict(
            f"'{agent_id}' is archived; restore it (POST /components/{agent_id}"
            "/restore) or choose another id.",
            None,
            error_id=f"{noun}_archived",
        )
    row = db.get_config(agent_id, version=version) if version is not None else None
    config: dict[str, Any] = (row or {}).get("config") or {}
    stamp = ixora_metadata(config)
    return _Current(
        exists=True,
        version=version,
        source=stamp_source(config),
        digest=stamp.get("digest"),
        definition=config.get(DEFINITION_KEY),
        owner=component.get("user_id"),
        learning=(config.get("dependencies") or {}).get("learning"),
    )


def _write(
    db: Any,
    component_id: str,
    compiled_config: dict[str, Any],
    current: _Current,
    notes: str | None,
    applied_by: str,
    creator: str | None,
    *,
    component_type: ComponentType = ComponentType.AGENT,
    links: list[dict[str, Any]] | None = None,
) -> int:
    """Write a compiled config (an agent's, or a team's with its member
    ``links``) as a new published version, stamped with ``applied_by``."""
    metadata = compiled_config["metadata"]
    stamp = {**metadata["ixora"], "applied_by": applied_by}
    config = {**compiled_config, "metadata": {**metadata, "ixora": stamp}}
    try:
        if not current.exists:
            _, row = db.create_component_with_config(
                component_id=component_id,
                component_type=component_type,
                name=config["name"],
                config=config,
                description=config.get("description"),
                metadata=config["metadata"],
                stage="published",
                notes=notes,
                links=links,
                user_id=creator,
            )
        else:
            row = db.upsert_config(
                component_id,
                config=config,
                stage="published",
                notes=notes,
                links=links,
                expected_current_version=current.version,
            )
    except ValueError as exc:
        # agno's conflicts (id taken, version moved, archived) are
        # ValueErrors; each means another write landed since the read.
        raise ApplyConflict(str(exc), current.version) from exc
    return int(row["version"])


def _decide(
    compiled: Compiled,
    bundle: Bundle,
    principal: Principal,
    write: bool,
    scoped_user_id: str | None,
    creator: str | None,
) -> _Outcome:
    db = get_postgres_db()
    current = _load_current(db, compiled.agent_id, scoped_user_id)
    if write and current.exists:
        require_owner(compiled.agent_id, current.owner, scoped_user_id)
    expected = bundle.expected_version
    if expected is not None and expected != current.version:
        actual = (
            f"it is {current.version}: another apply landed first"
            if current.version is not None
            else "the agent does not exist"
        )
        raise ApplyConflict(
            f"Expected version {expected} of '{compiled.agent_id}' to be current, "
            f"but {actual}.",
            current.version,
        )
    # Who owns the agent, for its shared file store (filesystems.stores).
    agent_owner = current.owner if current.exists else creator
    # A store the instance owns (``notes``) is open to every agent and made
    # at boot, so it is neither checked nor claimed.
    store = compiled.shared_store
    if store is not None and store not in RESERVED:
        check_attach(store, compiled.agent_id, agent_owner)
    from sources.service import (
        check_applier,
        diff_results,
        get_sources_service,
        lends_of,
        refuse_unconfirmed,
    )

    check_applier(compiled, principal)
    sources = get_sources_service()
    lends = lends_of(compiled, sources.rows(compiled.agent_id))

    if not write:
        outcome = _decide_write(
            db, compiled, bundle, principal, False, creator, current
        )
        return replace(
            outcome,
            sources=diff_results(compiled, current.definition),
            lends=lends,
            owner=agent_owner,
        )
    # Before prepare, which signs on and creates agent-owned connections.
    refuse_unconfirmed(compiled.agent_id, lends, bundle.confirm_lend)
    prepared = sources.prepare(compiled, bundle, principal)
    prepared.fill(compiled)
    try:
        outcome = _decide_write(db, compiled, bundle, principal, True, creator, current)
    except BaseException:
        prepared.discard()
        raise
    return replace(
        outcome,
        sources=sources.store(compiled, prepared, principal),
        lends=lends,
        owner=agent_owner,
    )


def _decide_write(
    db: Any,
    compiled: Compiled,
    bundle: Bundle,
    principal: Principal,
    write: bool,
    creator: str | None,
    current: _Current,
) -> _Outcome:
    """Steps 5-7 (module docs): unchanged, or write the new version."""
    agent_owner = current.owner if current.exists else creator
    # A version stored before learning modes had no marker and runs as
    # ``shared``; the same manifest applied again stores its mode.
    if (
        current.exists
        and current.digest == compiled.digest
        and current.learning == compiled.config["dependencies"].get("learning")
    ):
        return _Outcome(
            "unchanged",
            current.version,
            current.version,
            current.source or SourceInfo(),
            current.source,
            [],
            set(),
        )
    version = (
        _write(
            db,
            compiled.agent_id,
            compiled.config,
            current,
            bundle.source.commit,
            principal.name,
            creator,
        )
        if write
        else None
    )
    store = compiled.shared_store
    if write and store is not None and store not in RESERVED:
        claim(store, compiled.agent_id, agent_owner)
    if not current.exists:
        return _Outcome(
            "created",
            version,
            None,
            bundle.source,
            None,
            [],
            set(compiled.ibmi_sources),
        )
    previous = current.definition or {}
    return _Outcome(
        "updated",
        version,
        current.version,
        bundle.source,
        current.source,
        classify(previous, compiled.definition),
        authority_sources(previous, compiled.definition),
    )


@dataclass(frozen=True)
class _Targets:
    targets: dict[str, ConnectionTarget]
    # The connection behind each target.
    connections: dict[str, Connection]
    notes: list[StaticCheck]


def _note(source: str, message: str) -> StaticCheck:
    return StaticCheck(tool=None, source=source, level="note", message=message)


def _targets(principal: Principal, compiled: Compiled) -> _Targets:
    """The target of each ibmi source the caller may run checks through:
    its connection (a named source's, else the agent-owned one), when the
    caller owns it, it is an instance connection, or the caller is an
    admin."""
    service = get_connections_service()
    owned = service.agent_owned(compiled.agent_id)
    targets: dict[str, ConnectionTarget] = {}
    connections: dict[str, Connection] = {}
    notes: list[StaticCheck] = []
    for name in compiled.ibmi_sources:
        spec = compiled.v3.sources[name]
        connection = spec.connection if spec.connection is not None else owned.get(name)
        if connection is None:
            notes.append(
                _note(name, "checks skipped: the apply creates its connection")
            )
            continue
        if not (
            principal.is_admin
            or connection.owner == principal.name
            or connection.scope == "instance"
        ):
            notes.append(
                _note(
                    name,
                    f"checks skipped: {connection.name} belongs to {connection.owner}",
                )
            )
            continue
        try:
            targets[name] = service.target(connection.id, agent_id=compiled.agent_id)
        except (ConnectionsError, VaultError) as exc:
            notes.append(
                _note(name, f"checks skipped: {connection.name} is unusable: {exc}")
            )
            continue
        connections[name] = connection
    return _Targets(targets, connections, notes)


async def run(
    bundle: Bundle,
    principal: Principal,
    *,
    write: bool,
    scoped_user_id: str | None = None,
    creator: str | None = None,
    state: dict[str, Any] | None = None,
) -> ApplyResult:
    """Apply (``write=True``) or diff a bundle as ``principal``.

    ``scoped_user_id`` is agno's ``get_scoped_user_id`` for the request
    (``None`` for an admin); ``creator`` is who owns an agent this apply
    creates, as agno computes it (the scoped id, else ``request.state.user_id``).
    The checks run in one of ``principal``'s check places
    (:func:`runtime.authority.take_check_place`), kept until the response has
    been read when ``state`` is the request's scope state, else until this
    returns; with none free, the diff or apply goes ahead unchecked.

    Raises :class:`~app.manifest.schema.ManifestError` for an invalid bundle,
    :class:`ApplyConflict` when the agent cannot take this apply, and
    :class:`~runtime.agents.NotAgentOwner` when the caller may not change it.
    """
    compiled = await asyncio.to_thread(compile_bundle, bundle, principal=principal)
    outcome = await asyncio.to_thread(
        _decide, compiled, bundle, principal, write, scoped_user_id, creator
    )
    # A diff checks an unchanged definition too: its suggested requires.
    resolve = outcome.action != "unchanged" or not write
    wiring = (
        await asyncio.to_thread(_targets, principal, compiled)
        if resolve
        else _Targets({}, {}, [])
    )
    checks = list(wiring.notes)
    findings: list[Finding] = []
    result = CheckResult([], [], {})
    # Checks query only through a source's connection: without one, there is
    # no place to take.
    release = take_check_place(principal) if resolve and wiring.targets else None
    try:
        if resolve and wiring.targets and release is None:
            first = next(n for n in compiled.ibmi_sources if n in wiring.targets)
            checks.append(
                _note(first, checks_running("run the diff again for its checks"))
            )
        elif resolve:
            result = await static_checks(compiled.definition, wiring.targets)
            checks += result.checks
            declared = compiled.definition.get("requires") or {}
            requires = {
                source: declared[source]
                for source in compiled.ibmi_sources
                if source in outcome.authority_sources and source in declared
            }
            findings = await check_slots(wiring.targets, requires)
            if (note := too_many_requirements(wiring.targets, requires)) is not None:
                checks.append(_note(next(iter(requires)), note))
            checks += [
                _note(source, note)
                for source in compiled.ibmi_sources
                if any(f.slot == source for f in findings)
                and (note := allobj_note(source, wiring.connections[source]))
                is not None
            ]
    finally:
        if release is not None:
            # Here, not at the top: connections.explore imports app.manifest.
            from connections.explore import give_back_after_response

            give_back_after_response(state, release)
    notice = owner_notice(
        "agent", outcome.owner, creator, scoped_user_id, outcome.action
    )
    return ApplyResult(
        agent_id=compiled.agent_id,
        action=outcome.action,
        version=outcome.version,
        previous_version=outcome.previous_version,
        source=outcome.source,
        previous_source=outcome.previous_source,
        changes=outcome.changes,
        warnings=compiled.warnings + ([notice] if notice else []),
        owner=outcome.owner,
        findings=findings,
        checks=checks,
        suggested_requires=result.suggested,
        references=result.references,
        toolkits=compiled.toolkits,
        skills=compiled.skills,
        sources=outcome.sources,
        lends=outcome.lends,
    )
