"""Company OS and Ixora Assistant, as ``app.main`` turns them on (``IXORA_COMPANY``).

:func:`company_options` gives ``AgentOS`` its ``company=`` and ``manager=``:
Company with the instance's display name (``IXORA_SYSTEM_NAME``, else
``Ixora``) and no declared Goals, and Ixora Assistant (agno's OS Manager,
team ``superagent``) without the agno documentation server. Both models come
from the platform default (:func:`agents.base.get_model`), which always
resolves to a model, so the instance boots with no provider configured; the
first Ixora Assistant or Mini Agent run then fails at the provider. Ixora
Assistant also gets the tools that approve or reject, from its chat, a run it
started that paused (:mod:`app.assistant_approvals`). It also knows the platform around it: its
instructions say that the ``ixora`` CLI and the web UI exist, and a tool
searches the Ixora documentation site for the command to give
(:mod:`app.assistant_platform`).

Ixora Assistant keeps notes for each person apart (:func:`assistant_notes`): an
agno ``FileSystem`` on the OS database in the namespace
:data:`NOTES_NAMESPACE`, with ``user_scoped=True``, so a run reads and writes
only the notebook of its own user (a Slack member, a service account, a
schedule's owner) and a run with no user has none. The namespace lies outside
every store a manifest can attach (``agent/...``, ``shared/...``,
:func:`filesystems.attach.namespace`) and outside agno's Company namespace,
and agno's ``filesystem`` config key stays refused on stored agents, so no
other agent opens it. The store is also declared on ``AgentOS`` so a person
browses their own notebook through agno's ``/filesystem`` routes, as agno's
prompt tells Ixora Assistant to say. An admin's listing and search there
show every person's notes, and an admin reads one person's note with
``GET /filesystem/content`` and that person's ``user_id``.

:func:`wire_company` runs on the constructed ``AgentOS``:

- **Model.** Ixora Assistant, Platform Builder, Mini Agent and the Company config
  follow a change of the platform default (:func:`runtime.models.follow_default`).
- **Platform Builder.** Its ``StudioTools`` writes agents and teams outside
  ``POST /manifests:apply``, so it is held to the definition guard's rules
  (``app.manifest.guard``): a ``metadata`` argument may not carry the
  ``ixora`` key, which says who applied a version and so whose default
  connection and personal toolkits the agent may use, and a component a
  manifest defines is not edited. The same ``metadata`` rule holds for
  ``create_workflow`` and ``edit_workflow``, which set it directly. The boot
  stops when agno's ``AgentOS`` no longer exposes Platform Builder's
  ``StudioTools`` or its workflow tools where this module looks for them,
  rather than serve Platform Builder without the guard.
- **Paused runs.** agno's runner toolkit tells Ixora Assistant to relay a
  ``PAUSED`` run and leave it to the platform; that rule is replaced with the
  one :mod:`app.assistant_approvals` gives, and the boot stops when the rule is
  no longer where this module looks for it.
- **Rejections.** Ixora Assistant's team becomes
  :class:`app.assistant_approvals.AssistantTeam`, so a rejected
  ``continue_paused_run`` rejects the paused run it names on the server. The
  boot stops when agno's manager team is not a plain ``Team`` or agno's
  per-request copy of it would not keep that class.
- **Owners.** A Company record changes only by its owner or an admin
  (:mod:`app.company_access`). The boot stops when Company's database is not
  synchronous or a write path it checks moved.
"""

from __future__ import annotations

import functools
from typing import Any

from agno.fs import FileSystem
from agno.os import CompanyConfig, OSManager
from agno.team import Team
from agno.tools.studio import StudioTools
from agno.tools.studio_schema import error_result

from agno.tools.studio_runner import StudioRunnerTools

from app.assistant_approvals import (
    APPROVAL_INSTRUCTIONS,
    APPROVAL_TOOLS,
    AssistantTeam,
)
from app.assistant_platform import DOCS_TOOLS, PLATFORM_INSTRUCTIONS
from app.assistant_decisions import install_assistant_decisions
from app.company_access import install_company_access
from config import settings
from runtime.agents import is_manifest_managed
from runtime.models import follow_default


MANAGER_NAME = "Ixora Assistant"

# Where Ixora Assistant keeps each person's notes (agno namespace).
NOTES_NAMESPACE = "assistant/notes"

# Ixora Assistant's background runs (``start_background_run``) run on the
# connections of the agent's sources, as every run does.


def assistant_notes() -> FileSystem:
    """Ixora Assistant's notebook: one per person (see the module docs)."""
    from db import get_postgres_db

    return FileSystem(
        db=get_postgres_db(),
        namespace=NOTES_NAMESPACE,
        user_scoped=True,
        description="Ixora Assistant's notes for the person in this chat.",
    )


def company_options() -> dict[str, Any]:
    """``AgentOS`` keyword arguments that turn on Company and Ixora Assistant."""
    from agents.base import get_model

    notes = assistant_notes()
    # One model each: get_model() tags its result as built from the default,
    # which the model swap checks per holder.
    return {
        "company": CompanyConfig(
            name=settings.system.system_name or "Ixora", model=get_model()
        ),
        "manager": OSManager(
            name=MANAGER_NAME,
            model=get_model(),
            access_docs=False,
            tools=[*APPROVAL_TOOLS, *DOCS_TOOLS],
            notes=notes,
            # agno's manager prompt names itself "Super Agent"; extra
            # instructions are appended after it.
            instructions=(
                f"Your name is {MANAGER_NAME}, not Super Agent. Use that name "
                "whenever you introduce or refer to yourself.\n\n"
                + APPROVAL_INSTRUCTIONS
                + "\n\n"
                + PLATFORM_INSTRUCTIONS
            ),
        ),
        # Served on agno's /filesystem routes, each person's own partition.
        "filesystem": [notes],
    }


def _reserved_metadata(metadata: Any) -> str | None:
    if isinstance(metadata, dict) and "ixora" in metadata:
        return error_result(
            "invalid_request",
            "metadata.ixora is reserved: only `ixora agents apply` writes it.",
        )
    return None


def _refuse_reserved_metadata(method: Any) -> Any:
    """``method`` with a ``metadata`` argument carrying ``ixora`` refused.
    ``functools.wraps`` keeps the signature agno reads to inject arguments."""

    @functools.wraps(method)
    def guarded(self: Any, *args: Any, **kwargs: Any) -> str:
        refused = _reserved_metadata(kwargs.get("metadata"))
        if refused is not None:
            return refused
        result: str = method(self, *args, **kwargs)
        return result

    return guarded


# agno sets a workflow's metadata in these tools directly, not through
# _apply_component_fields.
_WORKFLOW_WRITERS = ("create_workflow", "edit_workflow")


class _BuilderStudioTools(StudioTools):
    """Platform Builder's ``StudioTools`` under the definition guard's rules."""

    create_workflow = _refuse_reserved_metadata(StudioTools.create_workflow)
    edit_workflow = _refuse_reserved_metadata(StudioTools.edit_workflow)

    def _apply_component_fields(  # type: ignore[override]
        self, component: Any, *args: Any, **fields: Any
    ) -> str | None:
        if is_manifest_managed(getattr(component, "metadata", None)):
            from agno.team import Team

            command = (
                "ixora teams apply"
                if isinstance(component, Team)
                else "ixora agents apply"
            )
            return error_result(
                "invalid_request",
                f"{getattr(component, 'id', 'This component')} is defined by a "
                f"manifest; it changes only through `{command}`.",
            )
        refused = _reserved_metadata(fields.get("metadata"))
        if refused is not None:
            return refused
        return super()._apply_component_fields(component, *args, **fields)


# agno's runner toolkit tells Ixora Assistant to relay a PAUSED run and leave
# it to the platform, which contradicts APPROVAL_INSTRUCTIONS: with both in the
# prompt it sometimes asks in prose and never raises the approval prompt.
_RUNNER_PAUSED = (
    "A PAUSED status means the run awaits human approval: relay the requirements "
    "to the user and include the run_id and session_id -- the run is resumed "
    "through the platform, never by running it again."
)
_RUNNER_PAUSED_HERE = (
    "A PAUSED status means the run awaits human approval: follow the approval "
    "rules in your instructions (continue_paused_run), and never run it again."
)


def _pass_paused_runs_through(team: Any) -> None:
    """Replace the runner toolkit's PAUSED rule on Ixora Assistant with the
    pass-through one. Stops the boot when the rule is no longer found."""
    for toolkit in getattr(team, "tools", None) or []:
        if isinstance(toolkit, StudioRunnerTools):
            text = toolkit.instructions or ""
            if _RUNNER_PAUSED in text:
                toolkit.instructions = text.replace(_RUNNER_PAUSED, _RUNNER_PAUSED_HERE)
                return
            if _RUNNER_PAUSED_HERE in text:
                return
    raise RuntimeError(
        "Ixora Assistant's runner tools no longer carry agno's PAUSED rule "
        "(agno's AgentOS._manager.team StudioRunnerTools.instructions changed), "
        "so its approval rules would contradict them. Set IXORA_COMPANY=false "
        "to boot without Company and Ixora Assistant."
    )


def _reject_on_the_server(team: Any) -> None:
    """Give Ixora Assistant's team :class:`AssistantTeam`. agno serves each
    request and queued continue from a copy (``Team.deep_copy``), which
    builds it from ``type(team)``. Stops the boot when the team is not a plain
    ``Team`` or a copy would not keep the class."""
    if type(team) is Team:
        team.__class__ = AssistantTeam
    if type(team) is not AssistantTeam or type(team.deep_copy()) is not AssistantTeam:
        raise RuntimeError(
            "Ixora Assistant's team could not be made to reject a paused run "
            "on the server when the person rejects continue_paused_run "
            "(agno's AgentOS._manager.team is no longer a plain Team, or "
            "Team.deep_copy no longer keeps its class). Set IXORA_COMPANY=false "
            "to boot without Company and Ixora Assistant."
        )


def wire_company(agent_os: Any) -> None:
    """Have the built-in agents follow the default model, hold Platform
    Builder to the definition guard, pass paused runs through Ixora
    Assistant's chat, and hold Company records to their owners (see the
    module docs)."""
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
        # self, so the subclass applies to them and to each per-run copy. The
        # workflow writers were registered as bound methods of the original
        # class, so their entrypoints are pointed at the guarded ones (the
        # async variants call them through self).
        if type(tool) is StudioTools:
            tool.__class__ = _BuilderStudioTools
            for name in _WORKFLOW_WRITERS:
                function = tool.functions.get(name)
                if function is not None:
                    function.entrypoint = getattr(tool, name)
            guarded = all(
                getattr(
                    getattr(tool.functions.get(name), "entrypoint", None),
                    "__func__",
                    None,
                )
                is getattr(_BuilderStudioTools, name)
                for name in _WORKFLOW_WRITERS
                if tool.enable_workflows
            )
    if not guarded or not callable(
        getattr(StudioTools, "_apply_component_fields", None)
    ):
        raise RuntimeError(
            "Platform Builder's StudioTools could not be held to the definition "
            "guard (agno's AgentOS._manager.builder, "
            "StudioTools._apply_component_fields or the registered "
            "create_workflow/edit_workflow tools changed). Set "
            "IXORA_COMPANY=false to boot without Company and Ixora Assistant."
        )
    _pass_paused_runs_through(getattr(manager, "team", None))
    _reject_on_the_server(getattr(manager, "team", None))
    install_company_access(agent_os)
    install_assistant_decisions()
