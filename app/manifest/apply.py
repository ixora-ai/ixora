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
   agent's owner the store's (:mod:`filesystems.stores`);
7. classify the changes against the current definition;
8. report the unbound slots, static checks of the slots' tools with the
   ``requires`` they suggest, and — for slots whose authority changed, and on
   the first apply — authority findings from the connection's user profile,
   with a note when that profile has ``*ALLOBJ``.

Static checks run for every diff, the definition changed or not, so an agent
applied earlier still gets its suggested ``requires``; an apply runs them only
when it writes.

The applier authors what they apply, so their default connection runs its
unbound slots for them (:func:`runtime.agents.covered`): those slots are
reported as ``defaulted``, and checked through that connection — it is the
applier's own. Other users and schedules still need the bind command. An
unchanged apply writes nothing, so the running version keeps its author; when
that is someone else (or no one), ``covered`` is false and a warning says the
applier's default does not run it.

A binding covers the definition its owner consented to (:mod:`runtime.bindings`).
An apply by a connection's owner extends that owner's bindings to what it
writes; an apply that changes the tool surface under another principal's
binding leaves that slot unbound until its owner binds it again. Checks run
only through connections the caller owns (or any, for an admin): a check runs
as the connection's user profile, and its answer tells what that profile may
do.

Nothing here blocks on authority: ``requires`` is optional guidance (warn only).

An ixora/v3 manifest also declares its sources (:mod:`sources.service`). An
apply resolves their secrets, checks them against Toolbox and signs on to its
IBM i sources after step 4 and before anything is written, and stores them
after step 6, also when the definition is unchanged (a rotated password).
When the write fails, the managed connections this apply created are removed;
a managed connection it changed keeps the change. A diff sends no secrets: it
reports each source as new, changed, unchanged or removed from the
definitions alone. Its slots are bound to their managed connections, so the
applier's default connection never runs them and there is no bind command.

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
from app.manifest.diff import authority_slots, classify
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
from filesystems.stores import check_attach, claim
from runtime.agents import (
    code_components,
    definition_surface,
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
from runtime.bindings import bind_command, get_bindings_service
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
    # The surface of the version that runs now, and who applied it.
    surface: str | None = None
    applied_by: str | None = None
    # agno's ``components.user_id``.
    owner: str | None = None


@dataclass(frozen=True)
class _Outcome:
    action: Action
    version: int | None
    previous_version: int | None
    source: SourceInfo
    previous_source: SourceInfo | None
    changes: list[Change]
    authority_slots: set[str]
    # The surface of the version current after the apply (or a diff's would-be),
    # and who applied that version.
    surface: str
    applied_by: str | None
    # An ixora/v3 agent's sources (:mod:`sources.service`), and the personal
    # connections the apply lends (a diff's would-be lends).
    sources: list[SourceResult] = field(default_factory=list)
    lends: list[Lend] = field(default_factory=list)


def _load_current(db: Any, agent_id: str, scoped_user_id: str | None) -> _Current:
    if code_components(agent_id):
        # AgentOS serves the code-defined agent; a stored one would never run.
        raise ApplyConflict(
            f"'{agent_id}' is a code-defined agent on this instance; choose "
            "another id.",
            None,
            error_id="agent_id_taken",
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
                error_id="agent_id_taken",
            )
        return _Current(exists=False)
    if component.get("deleted_at") is not None:
        raise ApplyConflict(
            f"'{agent_id}' is archived; restore it (POST /components/{agent_id}"
            "/restore) or choose another id.",
            None,
            error_id="agent_archived",
        )
    version = component.get("current_version")
    if component.get("component_type") != ComponentType.AGENT.value or not (
        is_manifest_managed(component.get("metadata"))
    ):
        raise ApplyConflict(
            f"'{agent_id}' exists and was not defined by a manifest; choose another id.",
            version,
            error_id="agent_id_taken",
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
        surface=definition_surface(config),
        applied_by=stamp.get("applied_by"),
        owner=component.get("user_id"),
    )


def _write(
    db: Any,
    compiled: Compiled,
    current: _Current,
    notes: str | None,
    applied_by: str,
    creator: str | None,
) -> int:
    metadata = compiled.config["metadata"]
    stamp = {**metadata["ixora"], "applied_by": applied_by}
    config = {**compiled.config, "metadata": {**metadata, "ixora": stamp}}
    try:
        if not current.exists:
            _, row = db.create_component_with_config(
                component_id=compiled.agent_id,
                component_type=ComponentType.AGENT,
                name=config["name"],
                config=config,
                description=config.get("description"),
                metadata=config["metadata"],
                stage="published",
                notes=notes,
                user_id=creator,
            )
        else:
            row = db.upsert_config(
                compiled.agent_id,
                config=config,
                stage="published",
                notes=notes,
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
    if compiled.shared_store is not None:
        check_attach(compiled.shared_store, compiled.agent_id, agent_owner)
    if compiled.v3 is None:
        outcome = _decide_write(
            db, compiled, bundle, principal, write, creator, current
        )
        if write:
            # An ixora/v2 manifest replaced an ixora/v3 one: its sources,
            # secrets, managed connections and Toolbox child go with it. The
            # rows decide, not the previous definition, so a re-apply retries
            # a cleanup that failed after the v2 version was written.
            from sources.service import get_sources_service

            sources = get_sources_service()
            if sources.rows(compiled.agent_id):
                sources.forget(compiled.agent_id, principal)
        return outcome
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
        sources=sources.store(compiled, prepared, principal, outcome.surface),
        lends=lends,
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
    if current.exists and current.digest == compiled.digest:
        return _Outcome(
            "unchanged",
            current.version,
            current.version,
            current.source or SourceInfo(),
            current.source,
            [],
            set(),
            current.surface or definition_surface(compiled.config),
            current.applied_by,
        )
    version = (
        _write(db, compiled, current, bundle.source.commit, principal.name, creator)
        if write
        else None
    )
    if write and compiled.shared_store is not None:
        claim(compiled.shared_store, compiled.agent_id, agent_owner)
    surface = definition_surface(compiled.config)
    if not current.exists:
        return _Outcome(
            "created",
            version,
            None,
            bundle.source,
            None,
            [],
            set(compiled.slots),
            surface,
            principal.name,
        )
    previous = current.definition or {}
    return _Outcome(
        "updated",
        version,
        current.version,
        bundle.source,
        current.source,
        classify(previous, compiled.definition),
        authority_slots(previous, compiled.definition),
        surface,
        principal.name,
    )


@dataclass(frozen=True)
class _Wiring:
    unbound: list[str]
    # The applier's default connection, and the unbound slots it runs for them.
    default: Connection | None
    defaulted: list[str]
    # The applier authors the version that runs: a default of theirs runs it.
    covered: bool
    targets: dict[str, ConnectionTarget]
    # The connection behind each target: its binding's, or the default.
    connections: dict[str, Connection]
    notes: list[StaticCheck]
    warnings: list[str]


def _note(slot: str, message: str) -> StaticCheck:
    return StaticCheck(tool=None, slot=slot, level="note", message=message)


def _wiring(
    principal: Principal, compiled: Compiled, outcome: _Outcome, *, resolve: bool
) -> _Wiring:
    """Which slots stay bound once ``principal`` applies ``compiled``, which
    unbound ones their default connection runs, and, when ``resolve``, the
    targets of the slots the caller may run checks through."""
    surface = outcome.surface
    service = get_bindings_service()
    rows = service.rows(compiled.agent_id)
    connections = get_connections_service()
    # An ixora/v3 agent's slots run only on its managed connections.
    default = connections.default(principal) if compiled.v3 is None else None
    unbound: list[str] = []
    checkable: dict[str, Connection] = {}
    notes: list[StaticCheck] = []
    warnings: list[str] = []
    for slot in compiled.slots:
        row = rows.get(slot)
        if row is None:
            unbound.append(slot)
            continue
        connection = connections.by_id(row.connection_id)
        mine = connection.owner == principal.name
        if row.surface != surface and not mine:
            unbound.append(slot)
            warnings.append(
                f"profile '{slot}': {connection.owner}'s connection "
                f"{connection.name} was bound to other tools; {connection.owner} "
                "must bind it again"
            )
        elif mine or principal.is_admin:
            checkable[slot] = connection
        elif resolve:
            notes.append(
                _note(
                    slot,
                    f"checks skipped: {connection.name} belongs to {connection.owner}",
                )
            )
    # An unchanged apply writes nothing: the running version keeps its author.
    authored = outcome.applied_by == principal.name
    defaulted = list(unbound) if default is not None and authored else []
    if unbound and not authored:
        author = (
            f"was applied by {outcome.applied_by}"
            if outcome.applied_by
            else "records no author"
        )
        warnings.append(
            f"the running version {author}, so your default connection does "
            "not run its unbound profiles"
        )
    targets: dict[str, ConnectionTarget] = {}
    if resolve and checkable:
        targets, unusable = service.targets(compiled.agent_id, list(checkable))
        notes += [
            _note(slot, f"checks skipped: the bound connection is unusable: {reason}")
            for slot, reason in unusable.items()
        ]
    if resolve and default is not None and defaulted:
        try:
            target = connections.target(default.id, agent_id=compiled.agent_id)
        except (ConnectionsError, VaultError) as exc:
            notes += [
                _note(
                    slot,
                    f"checks skipped: your default connection {default.name} "
                    f"is unusable: {exc}",
                )
                for slot in defaulted
            ]
        else:
            targets |= dict.fromkeys(defaulted, target)
            checkable |= dict.fromkeys(defaulted, default)
            notes += [
                _note(
                    slot,
                    f"profile '{slot}' is not bound: checked through your "
                    f"default connection {default.name}",
                )
                for slot in defaulted
            ]
    return _Wiring(
        unbound,
        default,
        defaulted,
        authored,
        targets,
        {slot: checkable[slot] for slot in targets},
        notes,
        warnings,
    )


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
    A non-admin's apply or diff of a catalog id is 403 ``agent_id_reserved``
    before anything else (:mod:`app.catalog`).
    """
    from app.catalog import refuse_reserved

    refuse_reserved(bundle.manifest.id, principal.is_admin)
    compiled = await asyncio.to_thread(compile_bundle, bundle, principal=principal)
    outcome = await asyncio.to_thread(
        _decide, compiled, bundle, principal, write, scoped_user_id, creator
    )
    # A diff checks an unchanged definition too: its suggested requires.
    resolve = outcome.action != "unchanged" or not write
    wiring = await asyncio.to_thread(
        _wiring, principal, compiled, outcome, resolve=resolve
    )
    if write:
        await asyncio.to_thread(
            get_bindings_service().reconfirm,
            principal,
            compiled.agent_id,
            outcome.surface,
        )
    checks = list(wiring.notes)
    findings: list[Finding] = []
    result = CheckResult([], [], {})
    # Checks query only through a slot's connection: without one, there is no
    # place to take.
    release = take_check_place(principal) if resolve and wiring.targets else None
    try:
        if resolve and wiring.targets and release is None:
            first = next(slot for slot in compiled.slots if slot in wiring.targets)
            checks.append(
                _note(first, checks_running("run the diff again for its checks"))
            )
        elif resolve:
            result = await static_checks(
                compiled.definition,
                wiring.targets,
                [slot for slot in wiring.unbound if slot not in wiring.defaulted],
            )
            checks += result.checks
            profiles = compiled.definition["profiles"]
            requires = {
                slot: profiles[slot]["requires"]
                for slot in compiled.slots
                if slot in outcome.authority_slots
            }
            findings = await check_slots(wiring.targets, requires)
            if (note := too_many_requirements(wiring.targets, requires)) is not None:
                checks.append(_note(next(iter(requires)), note))
            checks += [
                _note(slot, note)
                for slot in compiled.slots
                if any(f.slot == slot for f in findings)
                and (note := allobj_note(slot, wiring.connections[slot])) is not None
            ]
    finally:
        if release is not None:
            # Here, not at the top: connections.explore imports app.manifest.
            from connections.explore import give_back_after_response

            give_back_after_response(state, release)
    return ApplyResult(
        agent_id=compiled.agent_id,
        action=outcome.action,
        version=outcome.version,
        previous_version=outcome.previous_version,
        source=outcome.source,
        previous_source=outcome.previous_source,
        changes=outcome.changes,
        warnings=[*compiled.warnings, *wiring.warnings],
        unbound=wiring.unbound,
        default_connection=None if wiring.default is None else wiring.default.name,
        defaulted=wiring.defaulted,
        covered=wiring.covered,
        bind_command=(
            bind_command(compiled.agent_id, compiled.slots, wiring.unbound)
            if wiring.unbound and compiled.v3 is None
            else None
        ),
        findings=findings,
        checks=checks,
        suggested_requires=result.suggested,
        references=result.references,
        toolkits=compiled.toolkits,
        skills=compiled.skills,
        sources=outcome.sources,
        lends=outcome.lends,
    )
