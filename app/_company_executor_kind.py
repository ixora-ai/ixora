"""A stored component is found only under its own kind.

agno's Company code finds an executor with ``_registered_component(registry,
kind, id)``: a code-defined component, else ``get_agent_by_id``,
``get_team_by_id`` or ``get_workflow_by_id`` on the component database. Those
loaders read the row by id without checking its ``component_type``, so a
manifest agent also resolves as a team and as a workflow. A Routine
auto-accept policy that names an agent in ``executors`` is then refused with
"Executor ID '<id>' is shared by agent and team and workflow"
(``agno.company.routines._executor_kind``).

This patch returns ``None`` when the stored row is of another kind. It
replaces the function in ``agno.company.execution`` and in
``agno.company.routines``, which imports it by name. Remove it once agno's
loaders check the component type.
"""

from __future__ import annotations

from typing import Any


def _install() -> None:
    import agno.company.execution as execution
    import agno.company.routines as routines

    original = execution._registered_component
    if getattr(original, "_ixora_kind_checked", False):
        return

    def registered_component(
        registry: Any, executor_type: str, executor_id: str | None
    ) -> Any:
        db = getattr(registry, "component_db", None) if registry is not None else None
        if (
            db is not None
            and executor_id
            and getattr(registry, "get_" + executor_type)(executor_id) is None
        ):
            row = db.get_component(component_id=executor_id)
            stored = row.get("component_type") if isinstance(row, dict) else None
            stored = getattr(stored, "value", stored)
            if stored is not None and stored != executor_type:
                return None
        return original(registry, executor_type, executor_id)

    registered_component._ixora_kind_checked = True  # type: ignore[attr-defined]
    execution._registered_component = registered_component
    routines._registered_component = registered_component


_install()
