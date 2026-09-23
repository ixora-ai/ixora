"""Apply or diff a manifest bundle against this instance.

Both run one pipeline; diff stops before the write:

1. compile the bundle;
2. load the agent's current published version (409 when the id belongs to an
   archived component or to one no manifest defined);
3. ``expected_version`` given and not current → 409;
4. same digest as the current version → ``unchanged``;
5. apply writes a new published version through agno's component store, with
   the git ref as its label (unless another version holds it) and the commit
   as its notes;
6. classify the changes against the current definition;
7. report the unbound slots, static checks of the bound slots' tools, and —
   for bound slots whose authority changed, and on the first apply —
   authority findings from the connection's user profile.

Nothing here blocks on authority: ``requires`` is guidance (warn only).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from agno.db.base import ComponentType

from app.manifest.checks import static_checks
from app.manifest.compile import (
    DEFINITION_KEY,
    Compiled,
    compile_bundle,
    is_manifest_managed,
)
from app.manifest.diff import authority_slots, classify
from app.manifest.schema import ApplyResult, Bundle, Change, StaticCheck
from connections.service import (
    ConnectionsError,
    ConnectionTarget,
    get_connections_service,
)
from db import get_postgres_db
from runtime.authority import Finding, check_requires
from runtime.bindings import bind_command, get_bindings_service
from vault import VaultError

Action = Literal["created", "updated", "unchanged"]


class ApplyConflict(Exception):
    """The apply cannot land on the agent as it is now (HTTP 409)."""

    def __init__(self, detail: str, current_version: int | None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.current_version = current_version


@dataclass(frozen=True)
class _Current:
    exists: bool
    version: int | None = None
    label: str | None = None
    digest: str | None = None
    definition: dict[str, Any] | None = None
    labels: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Outcome:
    action: Action
    version: int | None
    previous_version: int | None
    label: str | None
    previous_label: str | None
    changes: list[Change]
    authority_slots: set[str]


def _load_current(db: Any, agent_id: str) -> _Current:
    component = db.get_component(agent_id, include_deleted=True)
    if component is None:
        return _Current(exists=False)
    if component.get("deleted_at") is not None:
        raise ApplyConflict(
            f"'{agent_id}' is archived; restore it (POST /components/{agent_id}"
            "/restore) or choose another id.",
            None,
        )
    version = component.get("current_version")
    if component.get("component_type") != ComponentType.AGENT.value or not (
        is_manifest_managed(component.get("metadata"))
    ):
        raise ApplyConflict(
            f"'{agent_id}' exists and was not defined by a manifest; choose another id.",
            version,
        )
    row = db.get_config(agent_id, version=version) if version is not None else None
    config: dict[str, Any] = (row or {}).get("config") or {}
    stamp = (config.get("metadata") or {}).get("ixora") or {}
    labels = frozenset(c["label"] for c in db.list_configs(agent_id) if c.get("label"))
    return _Current(
        exists=True,
        version=version,
        label=(row or {}).get("label"),
        digest=stamp.get("digest"),
        definition=config.get(DEFINITION_KEY),
        labels=labels,
    )


def _write(
    db: Any, compiled: Compiled, current: _Current, label: str | None, notes: str | None
) -> int:
    config = compiled.config
    try:
        if not current.exists:
            _, row = db.create_component_with_config(
                component_id=compiled.agent_id,
                component_type=ComponentType.AGENT,
                name=config["name"],
                config=config,
                description=config.get("description"),
                metadata=config["metadata"],
                label=label,
                stage="published",
                notes=notes,
            )
        else:
            row = db.upsert_config(
                compiled.agent_id,
                config=config,
                label=label,
                stage="published",
                notes=notes,
                expected_current_version=current.version,
            )
    except ValueError as exc:
        # agno's conflicts (id taken, label taken, version moved, archived) are
        # ValueErrors; each means another write landed since the read.
        raise ApplyConflict(str(exc), current.version) from exc
    return int(row["version"])


def _decide(compiled: Compiled, bundle: Bundle, write: bool) -> _Outcome:
    db = get_postgres_db()
    current = _load_current(db, compiled.agent_id)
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
    if current.exists and current.digest == compiled.digest:
        return _Outcome(
            "unchanged",
            current.version,
            current.version,
            current.label,
            current.label,
            [],
            set(),
        )
    ref = bundle.source.ref
    label = ref if ref and ref not in current.labels else None
    version = (
        _write(db, compiled, current, label, bundle.source.commit) if write else None
    )
    if not current.exists:
        return _Outcome("created", version, None, label, None, [], set(compiled.slots))
    previous = current.definition or {}
    return _Outcome(
        "updated",
        version,
        current.version,
        label,
        current.label,
        classify(previous, compiled.definition),
        authority_slots(previous, compiled.definition),
    )


@dataclass(frozen=True)
class _Wiring:
    unbound: list[str]
    targets: dict[str, ConnectionTarget]
    notes: list[StaticCheck]


def _wiring(agent_id: str, slots: list[str], *, resolve: bool) -> _Wiring:
    """Which slots are bound and, when ``resolve``, their connection targets."""
    bindings = get_bindings_service()
    unbound: list[str] = []
    bound: dict[str, Any] = {}
    for slot in slots:
        connection_id = bindings.connection_id(agent_id, slot)
        if connection_id is None:
            unbound.append(slot)
        else:
            bound[slot] = connection_id
    targets: dict[str, ConnectionTarget] = {}
    notes: list[StaticCheck] = []
    if resolve and bound:
        connections = get_connections_service()
        for slot, connection_id in bound.items():
            try:
                targets[slot] = connections.target(connection_id, agent_id=agent_id)
            except (ConnectionsError, VaultError) as exc:
                notes.append(
                    StaticCheck(
                        tool=None,
                        slot=slot,
                        level="note",
                        message=f"checks skipped: the bound connection is unusable: {exc}",
                    )
                )
    return _Wiring(unbound, targets, notes)


async def _findings(
    definition: Mapping[str, Any],
    targets: Mapping[str, ConnectionTarget],
    slots: set[str],
) -> tuple[list[Finding], list[str]]:
    checked = sorted(slots & targets.keys())
    results = await asyncio.gather(
        *(
            check_requires(
                targets[slot], slot, definition["profiles"][slot]["requires"]
            )
            for slot in checked
        ),
        return_exceptions=True,
    )
    findings: list[Finding] = []
    warnings: list[str] = []
    for slot, result in zip(checked, results, strict=True):
        if isinstance(result, BaseException):
            warnings.append(f"authority check for profile '{slot}' failed: {result}")
        else:
            findings.extend(result)
    return findings, warnings


async def run(
    bundle: Bundle, *, write: bool, scoped_user_id: str | None = None
) -> ApplyResult:
    """Apply (``write=True``) or diff a bundle.

    Raises :class:`~app.manifest.schema.ManifestError` for an invalid bundle
    and :class:`ApplyConflict` when the agent cannot take this apply.
    """
    compiled = await asyncio.to_thread(
        compile_bundle, bundle, scoped_user_id=scoped_user_id
    )
    outcome = await asyncio.to_thread(_decide, compiled, bundle, write)
    changed = outcome.action != "unchanged"
    wiring = await asyncio.to_thread(
        _wiring, compiled.agent_id, compiled.slots, resolve=changed
    )
    checks = list(wiring.notes)
    findings: list[Finding] = []
    warnings = list(compiled.warnings)
    if changed:
        checks += await static_checks(
            compiled.definition, wiring.targets, wiring.unbound
        )
        found, failed = await _findings(
            compiled.definition, wiring.targets, outcome.authority_slots
        )
        findings += found
        warnings += failed
    return ApplyResult(
        agent_id=compiled.agent_id,
        action=outcome.action,
        version=outcome.version,
        previous_version=outcome.previous_version,
        label=outcome.label,
        previous_label=outcome.previous_label,
        changes=outcome.changes,
        warnings=warnings,
        unbound=wiring.unbound,
        bind_command=(
            bind_command(compiled.agent_id, compiled.slots, wiring.unbound)
            if wiring.unbound
            else None
        ),
        findings=findings,
        checks=checks,
    )
