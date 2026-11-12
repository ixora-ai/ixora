"""Company OS and Super Agent, as ``app.main`` turns them on (``IXORA_COMPANY``).

:func:`company_options` gives ``AgentOS`` its ``company=`` and ``manager=``:
Company with the instance's display name (``IXORA_SYSTEM_NAME``, else
``Ixora``) and no declared Products, and Super Agent without the agno
documentation server. Both models come from the platform default
(:func:`agents.base.get_model`), which always resolves to a model, so the
instance boots with no provider configured; the first Super Agent or Mini
Agent run then fails at the provider.

:func:`wire_company` runs on the constructed ``AgentOS``:

- **Model.** Super Agent, Platform Builder, Mini Agent and the Company config
  follow a change of the platform default (:func:`runtime.models.follow_default`).
- **Platform Builder.** Its ``StudioTools`` writes agents and teams outside
  ``POST /manifests:apply``, so it is held to the definition guard's rules
  (``app.manifest.guard``): a ``metadata`` argument may not carry the
  ``ixora`` key, which says who applied a version and so whose default
  connection and personal toolkits the agent may use, and a component a
  manifest defines is not edited. The boot stops when agno's ``AgentOS`` no
  longer exposes Platform Builder's ``StudioTools`` where this module looks
  for it, rather than serve Platform Builder without the guard.
"""

from __future__ import annotations

from typing import Any

from agno.os import CompanyConfig, OSManager
from agno.tools.studio import StudioTools
from agno.tools.studio_schema import error_result

from config import settings
from runtime.agents import is_manifest_managed
from runtime.models import follow_default


def company_options() -> dict[str, Any]:
    """``AgentOS`` keyword arguments that turn on Company and Super Agent."""
    from agents.base import get_model

    # One model each: get_model() tags its result as built from the default,
    # which the model swap checks per holder.
    return {
        "company": CompanyConfig(
            name=settings.system.system_name or "Ixora", model=get_model()
        ),
        "manager": OSManager(model=get_model(), access_docs=False),
    }


class _BuilderStudioTools(StudioTools):
    """Platform Builder's ``StudioTools`` under the definition guard's rules."""

    def _apply_component_fields(  # type: ignore[override]
        self, component: Any, *args: Any, **fields: Any
    ) -> str | None:
        if is_manifest_managed(getattr(component, "metadata", None)):
            return error_result(
                "invalid_request",
                f"{getattr(component, 'id', 'This component')} is defined by a "
                "manifest; it changes only through `ixora agents apply`.",
            )
        metadata = fields.get("metadata")
        if isinstance(metadata, dict) and "ixora" in metadata:
            return error_result(
                "invalid_request",
                "metadata.ixora is reserved: only `ixora agents apply` writes it.",
            )
        return super()._apply_component_fields(component, *args, **fields)


def wire_company(agent_os: Any) -> None:
    """Have the built-in agents follow the default model, and hold Platform
    Builder to the definition guard (see the module docs)."""
    manager = getattr(agent_os, "_manager", None)
    mini_agent = getattr(agent_os, "_mini_agent", None)
    holders: list[Any] = [
        holder
        for holder in (
            agent_os.company,
            getattr(manager, "config", None),
            getattr(manager, "team", None),
            getattr(manager, "builder", None),
            mini_agent,
        )
        if holder is not None
    ]
    follow_default(*holders)
    builder = getattr(manager, "builder", None)
    guarded = False
    for tool in getattr(builder, "tools", None) or []:
        # The registered tool functions call _apply_component_fields through
        # self, so the subclass applies to them and to each per-run copy.
        if type(tool) is StudioTools:
            tool.__class__ = _BuilderStudioTools
            guarded = True
    if not guarded or not callable(
        getattr(StudioTools, "_apply_component_fields", None)
    ):
        raise RuntimeError(
            "Platform Builder's StudioTools could not be held to the definition "
            "guard (agno's AgentOS._manager.builder or "
            "StudioTools._apply_component_fields changed). Set "
            "IXORA_COMPANY=false to boot without Company and Super Agent."
        )
