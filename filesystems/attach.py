"""The file tools a manifest agent gets from ``filesystem`` in its manifest.

The compiler stores the setting as ``dependencies.filesystem`` (only when it
turns something on)::

    {"company": "read" | "read_write",
     "store": {"scope": "agent" | "user" | "shared", "name": <shared only>,
               "access": "read" | "read_write"}}

``app._agent_load`` calls :func:`file_tools` on every load of a manifest agent
and appends what it returns to the agent's tools:

- **Company.** agno's ``CompanyFileTools`` on the Company database, as agno's
  Mini Agent holds it. ``read_write`` keeps agno's tools and rules
  (``write_company_file`` where the run may write, ``save_company_page`` for
  ``wiki/``, which pauses for a person); ``read`` registers the read tools
  only. Off while ``IXORA_COMPANY`` is off.
- **Store.** agno's ``FileSystem`` on the OS database, its tools from
  ``FileSystem.tools()``: the default surface plus ``check_lines`` for
  ``read_write``, the read tools for ``read``. The namespace comes from the
  scope (:func:`namespace`); a derived one is never written in a manifest, so
  an ``agent`` or ``user`` store stays its agent's. ``user_scoped`` is set
  (to ``False``), so AgentOS's ``user_isolation`` does not partition a store:
  a ``user`` store is isolated by its namespace, and a run with no user is
  refused by agno when it fills ``{user_id}``.

A shared store private to another owner is left off (:mod:`filesystems.stores`).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Literal

logger = logging.getLogger(__name__)

# The instance's shared store: what a manifest agent attaches when its
# ``filesystem.store`` is left out. The instance owns it (filesystems.stores).
NOTES_STORE = "notes"

Access = Literal["read", "read_write"]
StoreScope = Literal["agent", "user", "shared"]

# The Company file tools an agent with ``company: read`` gets
# (agno.tools.company_files.READ_TOOLS).
COMPANY_READ_TOOLS = ("list_company_files", "read_company_file", "search_company_files")

COMPANY_INSTRUCTIONS = """\
Company files: one tree shared by everyone on this instance. wiki/ is agreed \
direction, and wiki/rules.md holds the company's standing rules; \
goals/<goal-id>/ holds a Goal's status.md and what agents found; \
tasks/<task-id>/ holds what a Task was given and produced. Read it with \
list_company_files, search_company_files and read_company_file.{write}"""

COMPANY_WRITE = """
- Write a report or finding with write_company_file, under the Goal or Task it \
belongs to. In a Task run you write only under the Task's own Goal and folder; \
a Routine run writes nothing here.
- wiki/ changes only through save_company_page, which a person confirms in \
their own chat. Save a page only when a person asks for it."""

STORE_DESCRIPTIONS: dict[str, str] = {
    "agent": "This agent's own store: notes and working state that last across runs.",
    "user": (
        "This agent's store for the user of this run: notes and working state "
        "that last across that user's runs."
    ),
    "shared": "The shared store {name}: other agents attach it by name.",
}


def namespace(scope: str, agent_id: str, name: str | None) -> str:
    """The agno namespace of a store (before agno normalizes it)."""
    if scope == "shared":
        return f"shared/{name}"
    if scope == "user":
        return f"agent/{agent_id}/{{user_id}}"
    return f"agent/{agent_id}"


def _company_tools(access: str) -> list[Any]:
    from app.company_tools import _token_mode
    from config import settings
    from db import get_postgres_db

    if not settings.features.company:
        return []
    return [_company_toolkit(get_postgres_db(), access == "read", _token_mode())]


# The two toolkits below are shared by every agent that attaches them (see
# "Listings" in ``app._agent_load``): agno resolves the caller on each call.
@lru_cache(maxsize=8)
def _company_toolkit(db: Any, read_only: bool, user_isolation: bool) -> Any:
    from agno.tools.company_files import CompanyFileTools

    toolkit = CompanyFileTools(
        db,
        user_isolation=user_isolation,
        include_tools=list(COMPANY_READ_TOOLS) if read_only else None,
    )
    toolkit.instructions = COMPANY_INSTRUCTIONS.format(
        write="" if read_only else COMPANY_WRITE
    )
    toolkit.add_instructions = True
    return toolkit


@lru_cache(maxsize=512)
def _store_toolkit(
    db: Any, scope: str, name: str | None, access: str | None, agent_id: str
) -> Any:
    from agno.fs.toolkit import FileSystemTools

    fs = store_filesystem({"scope": scope, "name": name, "access": access}, agent_id)
    if fs.read_only:
        return fs.tools(add_instructions=True)
    return fs.tools(
        add_instructions=True,
        include_tools=[*FileSystemTools.DEFAULT_TOOLS, "check_lines"],
    )


def store_filesystem(store: Mapping[str, Any], agent_id: str) -> Any:
    """The agno ``FileSystem`` behind a manifest's ``store``."""
    from agno.fs import FileSystem

    from db import get_postgres_db

    scope, name = store["scope"], store.get("name")
    return FileSystem(
        db=get_postgres_db(),
        namespace=namespace(scope, agent_id, name),
        user_scoped=False,
        read_only=store.get("access") == "read",
        description=STORE_DESCRIPTIONS[scope].format(name=name),
    )


def _store_tools(store: Mapping[str, Any], agent_id: str, owner: Any) -> list[Any]:
    from db import get_postgres_db
    from filesystems.stores import RESERVED, StorePrivate, check_attach

    # The instance's own stores are open to every agent, always.
    if store.get("scope") == "shared" and store.get("name") not in RESERVED:
        try:
            check_attach(str(store.get("name")), agent_id, owner())
        except StorePrivate as exc:
            logger.warning("Agent %r gets no file store: %s", agent_id, exc)
            return []
    scope = str(store["scope"])
    return [
        _store_toolkit(
            get_postgres_db(),
            scope,
            store.get("name"),
            store.get("access"),
            "" if scope == "shared" else agent_id,
        )
    ]


def file_tools(marker: Mapping[str, Any], agent_id: str, owner: Any) -> list[Any]:
    """The toolkits ``marker`` (``dependencies.filesystem``) gives ``agent_id``:
    the Company file tools, then the store's. ``owner`` returns the agent's
    owner, and is called only for a shared store."""
    tools: list[Any] = []
    if company := marker.get("company"):
        tools += _company_tools(str(company))
    if isinstance(store := marker.get("store"), Mapping):
        tools += _store_tools(store, agent_id, owner)
    return tools
