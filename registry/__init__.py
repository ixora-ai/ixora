"""Agno Registry populated with the builder toolkit, models, and databases.

Reads project configuration to build a :class:`~agno.registry.Registry` so that
AgentOS Studio's ``/registry`` endpoint exposes the configured models and
database connections, and so that DB-backed components rehydrate onto live
tools: agno resolves each stored tool dict by ``(toolkit, name)`` against the
registry's toolkits and rebinds its entrypoint and hooks. agno keeps a stored
dict's confirmation and approval settings; ``app._agent_load`` makes them come
from the live tool too, so a stored config cannot turn a confirmation off.
The shared learning machine is declared here too, so a stored
``learning: {"name": "ixora"}`` reference resolves to the live instance.

Usage::

    from registry import create_registry

    registry = create_registry()
    agent_os = AgentOS(..., registry=registry)
"""

from __future__ import annotations

import logging

from agno.registry import Registry
from agno.tools.toolkit import Toolkit

from config import settings
from learning import get_learning
from registry.databases import (
    create_db_entries,
    create_knowledge_entries,
    create_vector_db_entries,
)
from registry.models import create_model_entries

logger = logging.getLogger(__name__)


def create_registry() -> Registry:
    """Build the Agno :class:`Registry` with tools, models, and databases."""
    toolkits: list[Toolkit] = []

    # The shared IBM i toolkit every DB-backed (builder-created) agent binds
    # its stored tools to. It carries no scope — per-component scope is applied
    # at runtime from the calling agent's own ``dependencies``; see
    # :func:`agents.tools.ibmi.scope.resolve_scope`. AgentOS also discovers the
    # static agents' instances under the same ``ibmi`` name. Every instance
    # registers the same function set, so agno's registry dedupes them against
    # this declared one, which stays the only ``ibmi`` entry: Platform
    # Builder's StudioTools refuses a name that matches two entries.
    from agents.tools.ibmi import IBMiToolkit
    from agents.tools.ibmi_studio_shared import IBMI_TOOLKIT_NAME

    toolkits.append(IBMiToolkit(name=IBMI_TOOLKIT_NAME))

    if settings.tools.slack_token:
        from agents.utils.toolsets import slack_tools

        slack = slack_tools()
        if slack is not None:
            toolkits.append(slack)

    models = create_model_entries()
    dbs = create_db_entries()
    vector_dbs = create_vector_db_entries()
    knowledge = create_knowledge_entries()
    # The one named machine every core agent/team shares. AgentOS also walks
    # code-defined components into the registry, but the Studio agent builds
    # its own registry that is never walked — declaring it here keeps both
    # registries resolving the same instance (a distinct same-named machine
    # would make strict rehydration refuse the name as ambiguous).
    learning = [get_learning()]

    logger.info(
        "Registry created: %d toolkits (%d tools), %d models, %d dbs, "
        "%d vector_dbs, %d knowledge, learning=%s",
        len(toolkits),
        sum(len(tk.functions) for tk in toolkits),
        len(models),
        len(dbs),
        len(vector_dbs),
        len(knowledge),
        [m.name for m in learning],
    )
    return Registry(
        name="ixora",
        description="IBM i multi-agent platform",
        tools=toolkits,
        models=models,
        dbs=dbs,
        vector_dbs=vector_dbs,
        knowledge=knowledge,
        learning=learning,
    )
