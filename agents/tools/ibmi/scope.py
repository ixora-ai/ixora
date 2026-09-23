"""Per-call tool-scope resolution.

A toolkit instance is shared across every DB-rehydrated agent, so "which
tools may this run touch?" is a *per-call* question. :func:`resolve_scope`
answers it as a :class:`Scope`, applying the precedence:

1. **Stored agents** (manifest or Studio) — the agent's own
   ``dependencies`` carry ``ibmi_toolsets`` / ``ibmi_extra_tools`` /
   ``ibmi_extra_inventory``.
2. **Static agents** — fall back to the construction-time ``toolsets`` /
   ``allowed_tools`` captured at ``__init__``.

Scope is read from the calling agent (or team) object, never from
``run_context.dependencies``: agno merges caller-supplied run dependencies
over the agent's, so a caller could otherwise widen its own scope.

:class:`Scope` is a :class:`~typing.NamedTuple`: callers read named fields
(``scope.toolsets``) while the value still unpacks as the legacy 4-tuple.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, NamedTuple

from agents.utils.tools import get_toolsets

# Dependency keys an agent's stored ``config.dependencies`` may carry. Presence
# of ANY of them means the run is builder-scoped (and therefore fails closed).
_IBMI_DEP_KEYS = ("ibmi_toolsets", "ibmi_extra_tools", "ibmi_extra_inventory")


class Scope(NamedTuple):
    """The resolved tool scope for one call.

    - ``toolsets``: curated toolset names in scope.
    - ``allowed``: the flat set of tool names the gate accepts (toolset
      contents + flat extras).
    - ``inventory``: full per-tool metadata for extras (name, description,
      parameters), used by ``list_tools`` for the extras fallback.
    - ``scoped``: ``True`` when the agent declared an explicit scope (curated
      static toolsets, or builder dependencies present). When ``True`` an empty
      ``allowed`` means deny-all (fail closed); when ``False`` the agent is
      unrestricted (search/allow every tool).
    """

    toolsets: tuple[str, ...]
    allowed: frozenset[str]
    inventory: tuple[dict[str, Any], ...]
    scoped: bool

    def search_space(self, all_toolsets: Iterable[str]) -> tuple[str, ...]:
        """Toolsets to search for discovery / metadata lookups.

        A scoped agent searches only its own toolsets; an unrestricted one
        searches every available toolset, so discovery matches what
        ``run_tool`` will actually accept.
        """
        if self.toolsets or self.scoped:
            return self.toolsets
        return tuple(all_toolsets)


def resolve_scope(
    caller: Any,
    instance_toolsets: tuple[str, ...],
    instance_allowed: frozenset[str],
) -> Scope:
    """Resolve the per-call :class:`Scope` (see module docstring for precedence)."""
    deps = component_dependencies(caller)
    if not any(key in deps for key in _IBMI_DEP_KEYS):
        # Static agent: scoped iff it declared curated toolsets at __init__.
        # ``ixora_tools()`` with no toolsets is unrestricted.
        return Scope(instance_toolsets, instance_allowed, (), bool(instance_toolsets))

    toolsets = tuple(
        str(t) for t in (deps.get("ibmi_toolsets") or []) if isinstance(t, str)
    )
    inventory = tuple(
        dict(e) for e in (deps.get("ibmi_extra_inventory") or []) if isinstance(e, dict)
    )
    extras = [
        str(n) for n in (deps.get("ibmi_extra_tools") or []) if isinstance(n, str)
    ]
    # Inventory entries implicitly extend the flat extras list so the scope
    # gate and the inventory stay in sync.
    for entry in inventory:
        name = entry.get("name")
        if isinstance(name, str) and name not in extras:
            extras.append(name)

    allowed = set(extras)
    if toolsets:
        try:
            allowed.update(get_toolsets(*toolsets))
        except KeyError:
            # Malformed scope — let require_toolset_scope surface it as
            # PREFLIGHT_TOOL_NOT_IN_SCOPE at gate time.
            pass
    # Builder dependencies are present: the agent IS scoped. An empty resolved
    # scope therefore denies all (deny-all), never falls open.
    return Scope(toolsets, frozenset(allowed), inventory, True)


def component_dependencies(caller: Any) -> dict[str, Any]:
    """The calling agent's (or team's) own ``dependencies``, or ``{}``."""
    candidate = getattr(caller, "dependencies", None) if caller is not None else None
    return candidate if isinstance(candidate, dict) else {}
