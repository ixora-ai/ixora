"""Pack-based component registry for AgentOS deployments.

A :class:`Pack` is a first-class, shippable bundle of Ixora components
(agents, teams, workflows, knowledge). Packs replace the old hand-maintained
``app.registry`` tables + ``app.deployment`` resolver: shipping a bundle is now
one pack module plus one line in :data:`app.packs.catalog.ALL_PACKS`.

Two properties drive the design:

- **Lazy components.** A :class:`Component` holds a ``"module:attr"`` loader
  string, never a live object. Importing a pack (to build the catalog or the
  manifest) therefore never constructs an ``Agent`` — which matters because
  constructing one opens Postgres/MCP, and manifest generation runs in CI with
  no infra. Only the components of *selected* packs are ever built.
- **Selection by pack.** :func:`compile_packs` expands pack ``depends_on``,
  applies feature-flag gates, de-dupes, and builds the selected packs'
  components into the flat lists ``AgentOS(...)`` consumes. Agno stays the sink.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

import yaml

from config import settings

ComponentKind = Literal["agents", "teams", "workflows", "knowledge"]
KINDS: tuple[ComponentKind, ...] = ("agents", "teams", "workflows", "knowledge")


class PackConfigError(ValueError):
    """Raised when a pack, component, or selection is invalid."""


# Zero-arg factory returning the live agno object (Agent/Team/Workflow/
# Knowledge). Called at most once per component, only for selected packs.
Loader = Callable[[], Any]


@dataclass(frozen=True)
class Component:
    """One deployable component declared inside a pack.

    ``id``/``label``/``description``/``needs``/``gated_by`` are declared here on
    the pack — nothing is extracted from the target module's source. ``load``
    is invoked only when the owning pack is selected, so holding a Component
    never builds the underlying object.
    """

    kind: ComponentKind
    id: str
    load: Loader
    label: str = ""
    description: str = ""
    # Cross-pack component ids this one requires. Validated as a satisfied-set
    # assertion (never a second dependency walk); pack ``depends_on`` is primary.
    needs: tuple[str, ...] = ()
    # FeatureFlags attribute name gating THIS component. None => always on.
    gated_by: str | None = None


@dataclass(frozen=True)
class Pack:
    """A first-class, shippable bundle of deployable components."""

    id: str
    name: str
    agents: tuple[Component, ...] = ()
    teams: tuple[Component, ...] = ()
    workflows: tuple[Component, ...] = ()
    knowledge: tuple[Component, ...] = ()
    # Other pack ids this pack pulls in wholesale.
    depends_on: tuple[str, ...] = ()
    description: str = ""
    # FeatureFlags attribute name gating the WHOLE pack. None => always on.
    gated_by: str | None = None

    def components(self) -> tuple[Component, ...]:
        return self.agents + self.teams + self.workflows + self.knowledge


# ---------------------------------------------------------------------------
# Component constructors — attach the kind and build the lazy loader so a pack
# author never sets ``kind=`` by hand or writes a lambda.
# ---------------------------------------------------------------------------


def _loader(target: str) -> Loader:
    """Turn a ``"module.path:attribute"`` string into a deferred import."""
    module_path, sep, attr = target.partition(":")
    if not sep or not module_path or not attr:
        raise PackConfigError(
            f"Component target {target!r} must be 'module.path:attribute'."
        )

    def load() -> Any:
        module = importlib.import_module(module_path)
        try:
            return getattr(module, attr)
        except AttributeError as exc:
            raise PackConfigError(
                f"Component target {target!r}: module {module_path!r} has no "
                f"attribute {attr!r}."
            ) from exc

    return load


def agent(
    id: str,
    target: str,
    *,
    label: str = "",
    description: str = "",
    needs: Iterable[str] = (),
    gated_by: str | None = None,
) -> Component:
    return Component(
        "agents", id, _loader(target), label, description, tuple(needs), gated_by
    )


def team(
    id: str,
    target: str,
    *,
    label: str = "",
    description: str = "",
    needs: Iterable[str] = (),
    gated_by: str | None = None,
) -> Component:
    return Component(
        "teams", id, _loader(target), label, description, tuple(needs), gated_by
    )


def workflow(
    id: str,
    target: str,
    *,
    label: str = "",
    description: str = "",
    needs: Iterable[str] = (),
    gated_by: str | None = None,
) -> Component:
    return Component(
        "workflows", id, _loader(target), label, description, tuple(needs), gated_by
    )


def knowledge(
    id: str,
    target: str,
    *,
    label: str = "",
    description: str = "",
    gated_by: str | None = None,
) -> Component:
    return Component("knowledge", id, _loader(target), label, description, (), gated_by)


# ---------------------------------------------------------------------------
# Discovery — an explicit import list (built-ins) unioned with a runtime slot.
# ---------------------------------------------------------------------------

_RUNTIME_PACKS: list[Pack] = []


def register_pack(pack: Pack) -> None:
    """Register a pack at runtime.

    Seam for future runtime-installable packs (a downloaded pack module would
    call this, then hot-add its components via AgentOS's Components API). Unused
    by the built-in, image-baked path today.
    """
    _RUNTIME_PACKS.append(pack)


def discover_packs() -> tuple[Pack, ...]:
    """All available packs: the built-in catalog plus any runtime-registered."""
    from app.packs.catalog import ALL_PACKS

    return (*ALL_PACKS, *_RUNTIME_PACKS)


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


def _flag_enabled(gated_by: str | None) -> bool:
    if gated_by is None:
        return True
    return bool(getattr(settings.features, gated_by))


def _pack_index(packs: Sequence[Pack]) -> dict[str, Pack]:
    index: dict[str, Pack] = {}
    for pack in packs:
        if pack.id in index:
            raise PackConfigError(f"Duplicate pack id: {pack.id!r}")
        index[pack.id] = pack
    return index


def _resolve_packs(roots: Sequence[str], index: dict[str, Pack]) -> dict[str, Pack]:
    """BFS over ``depends_on``. Insertion order is a deterministic build order."""
    resolved: dict[str, Pack] = {}
    queue = list(roots)
    while queue:
        pid = queue.pop(0)
        if pid in resolved:
            continue
        pack = index.get(pid)
        if pack is None:
            raise PackConfigError(
                f"Unknown pack {pid!r}. Available: {', '.join(sorted(index))}."
            )
        resolved[pid] = pack
        queue.extend(pack.depends_on)
    return resolved


def _assert_component_deps(
    by_kind: dict[ComponentKind, dict[str, Component]],
) -> None:
    present = {cid for comps in by_kind.values() for cid in comps}
    for comps in by_kind.values():
        for comp in comps.values():
            missing = [n for n in comp.needs if n not in present]
            if missing:
                raise PackConfigError(
                    f"Component {comp.id!r} needs {missing} which no selected "
                    "pack provides. Add the pack that ships them."
                )


def _collect(
    selected: Sequence[str], catalog: Sequence[Pack]
) -> tuple[list[str], dict[ComponentKind, dict[str, Component]]]:
    """Resolve selected pack ids into (active pack ids, components by kind)."""
    index = _pack_index(catalog)
    for pid in selected:
        if pid not in index:
            raise PackConfigError(
                f"Unknown pack {pid!r}. Available: {', '.join(sorted(index))}."
            )
    roots = [pid for pid in selected if _flag_enabled(index[pid].gated_by)]
    resolved = _resolve_packs(roots, index)

    active: list[str] = []
    by_kind: dict[ComponentKind, dict[str, Component]] = {k: {} for k in KINDS}
    for pid, pack in resolved.items():
        if not _flag_enabled(pack.gated_by):
            continue
        active.append(pid)
        for comp in pack.components():
            if not _flag_enabled(comp.gated_by):
                continue
            by_kind[comp.kind].setdefault(comp.id, comp)  # first pack wins

    _assert_component_deps(by_kind)
    return active, by_kind


@dataclass(frozen=True)
class Plan:
    """Resolved selection (ids only) — no components are built."""

    selected_packs: list[str]
    selected_keys: dict[ComponentKind, list[str]]


def resolve_selection(
    selected: Sequence[str], *, packs: Sequence[Pack] | None = None
) -> Plan:
    """Resolve pack ids to component ids without importing or building them."""
    catalog = discover_packs() if packs is None else tuple(packs)
    active, by_kind = _collect(list(selected), catalog)
    return Plan(
        selected_packs=active,
        selected_keys={kind: list(by_kind[kind]) for kind in KINDS},
    )


@dataclass(frozen=True)
class Deployment:
    """Built component objects ready for ``AgentOS(...)``."""

    agents: list[Any]
    teams: list[Any]
    workflows: list[Any]
    knowledge: list[Any]
    selected_keys: dict[ComponentKind, list[str]]
    selected_packs: list[str]
    source_path: Path | None = None


def compile_packs(
    selected: Sequence[str], *, packs: Sequence[Pack] | None = None
) -> Deployment:
    """Build the flat agents/teams/workflows/knowledge lists AgentOS consumes.

    Lazy across packs (unselected packs are never imported); eager within the
    selected set (each component is loaded exactly once, at call time).
    """
    catalog = discover_packs() if packs is None else tuple(packs)
    active, by_kind = _collect(list(selected), catalog)
    built: dict[ComponentKind, list[Any]] = {
        kind: [comp.load() for comp in by_kind[kind].values()] for kind in KINDS
    }
    return Deployment(
        agents=built["agents"],
        teams=built["teams"],
        workflows=built["workflows"],
        knowledge=built["knowledge"],
        selected_keys={kind: list(by_kind[kind]) for kind in KINDS},
        selected_packs=active,
    )


# ---------------------------------------------------------------------------
# Selection config + factory entry point
# ---------------------------------------------------------------------------


def read_selection(config_path: str | Path | None) -> tuple[list[str], Path | None]:
    """Read a ``packs:`` selection from YAML.

    Returns ``(pack_ids, source_path)``. A missing/absent config selects every
    available pack (the local default). ``packs: all`` and a missing ``packs``
    key also mean "everything"; a list selects those ids in order.
    """
    all_ids = [pack.id for pack in discover_packs()]
    if config_path is None:
        return all_ids, None
    path = Path(config_path)
    if not path.exists():
        return all_ids, None

    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise PackConfigError("Deployment config must be a YAML mapping.")

    value = raw.get("packs")
    if value is None or (isinstance(value, str) and value.lower() == "all"):
        return all_ids, path
    if isinstance(value, str):
        raise PackConfigError(
            f"Invalid 'packs' value {value!r}. Use a list of pack ids or 'all'."
        )
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise PackConfigError("'packs' must be a list of pack ids or 'all'.")

    ids: list[str] = []
    for item in value:
        if item not in ids:
            ids.append(item)
    return ids, path


def load_deployment(config_path: str | Path | None) -> Deployment:
    """Resolve a ``packs:`` config and build its components for AgentOS."""
    selected, source_path = read_selection(config_path)
    return replace(compile_packs(selected), source_path=source_path)


# ---------------------------------------------------------------------------
# Manifest — the CLI reads this out of the image to build its install picker.
# Emitted from declared metadata only: no component is imported or built, so it
# stays infra-free and deterministic regardless of build-time env.
# ---------------------------------------------------------------------------

# Default manifest schema version. Override via ``emit_manifest(version=...)``,
# ``python -m app.packs --version N``, or ``make manifest MANIFEST_VERSION=N``.
MANIFEST_VERSION = 2


def _pack_fingerprint(
    components: list[dict[str, Any]],
    depends_on: list[str],
    gated_by: str | None,
) -> str:
    """Content fingerprint of a pack's roster — the pack's manifest ``version``.

    A short, deterministic digest over each component's load-identity
    (``kind``/``id``/``needs``/``gated_by``) plus the pack's ``depends_on`` and
    gate. Cosmetic ``label``/``description`` are deliberately excluded so
    doc-only edits don't churn the version; it changes iff the set of shipped
    components (or their gating/deps) changes. ``sort_keys`` + sorted lists keep
    it stable so ``manifest-check``'s ``git diff`` doesn't flap on reorderings.
    """
    payload = {
        "components": sorted(
            (
                {
                    "kind": c["kind"],
                    "id": c["id"],
                    "needs": sorted(c["needs"]),
                    "gated_by": c["gated_by"],
                }
                for c in components
            ),
            key=lambda c: (c["kind"], c["id"]),
        ),
        "depends_on": sorted(depends_on),
        "gated_by": gated_by,
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def emit_manifest(
    packs: Sequence[Pack] | None = None, *, version: int = MANIFEST_VERSION
) -> dict[str, Any]:
    """Build a JSON-serialisable snapshot of every pack and its components."""
    catalog = discover_packs() if packs is None else tuple(packs)
    fields = type(settings.features).model_fields

    def gate(flag: str | None) -> str | None:
        # Resolve a gate to the env-var name shown to users (e.g.
        # IXORA_ENABLE_BUILDER). Default-true flags are opt-out, not a hard
        # gate, so they emit null and the CLI must not render "(requires X)".
        if flag is None:
            return None
        info = fields.get(flag)
        if info is None or info.default is True:
            return None
        return info.alias or flag

    def as_component(comp: Component) -> dict[str, Any]:
        return {
            "id": comp.id,
            "kind": comp.kind,
            "label": comp.label or comp.id,
            "description": comp.description,
            "needs": list(comp.needs),
            "gated_by": gate(comp.gated_by),
        }

    def build_pack(pack: Pack) -> dict[str, Any]:
        components = [as_component(comp) for comp in pack.components()]
        depends_on = list(pack.depends_on)
        pack_gate = gate(pack.gated_by)
        return {
            "id": pack.id,
            "name": pack.name,
            "version": _pack_fingerprint(components, depends_on, pack_gate),
            "description": pack.description,
            "depends_on": depends_on,
            "gated_by": pack_gate,
            "components": components,
        }

    return {
        "version": version,
        "packs": [build_pack(pack) for pack in catalog],
    }


def write_manifest(path: str | Path, *, version: int = MANIFEST_VERSION) -> Path:
    """Write the manifest JSON to ``path`` and return it."""
    out = Path(path)
    out.write_text(
        json.dumps(emit_manifest(version=version), indent=2) + "\n", encoding="utf-8"
    )
    return out
