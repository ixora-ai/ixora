"""The Company tools an IBM i agent gets (``IxoraCompanyTools``).

While ``IXORA_COMPANY`` is on, ``app._agent_load`` appends one to every
manifest agent, unless its manifest says ``company: false``, and
``app.factory`` appends one to every pack agent at boot
(:func:`add_company_tools`). A pack team's members are separate copies of the
pack agents and get none, nor do the team leaders and the agents agno builds
(Ixora Assistant, Platform Builder, Mini Agent). It has
six tools: ``list_company_products``, ``get_company_product``,
``list_company_projects``, ``list_company_tasks``, ``propose_company_project``
and ``propose_company_task``. None accepts, approves, transitions, edits or
deletes a Company record; a person does that.

Rules:

- **Authority.** Each tool calls the method of the same name on agno's
  ``CompanyTools`` with the run context agno injects, so agno's checks run
  under the run's authority: the caller's scopes in a chat (a member needs
  ``projects:write`` or ``tasks:write`` to propose), the Routine owner's or
  the Task starter's in an unattended run. The proposer agno records is the
  run's principal, never the agent. A proposed Project is ``proposed``; a
  proposed Task is ``backlog``.
- **Product pin.** In a Routine or Task run (agno's ``_ExecutorAuthorization``
  with a ``product_id``), every tool is limited to that Product: the list
  tools ignore a ``product_id`` argument and use the run's,
  ``list_company_products`` lists only that Product, and
  ``get_company_product`` and both propose tools refuse another one. Outside
  such a run (a chat, a plain schedule), the tools reach every Product.
- **Routines.** agno refuses ``propose_company_task`` under Routine authority
  (it wants ``intake_product_source``, a proposal backed by a Source); the
  refusal reaches the model. A Routine run proposes a Project, which agno
  does not duplicate by name within a Product.

The inner ``CompanyTools`` gets what ``AgentOS._bind_company_tools`` would
give it for these six tools, which that binder never sees on a stored agent:
the OS database (its schedule database too, by default), ``user_isolation``
as ixora sets it on ``AgentOS`` (on in token mode), and whether the OS checks
permissions (token mode), which decides whether a Product or Backlog listing
names the Routines waiting for a person. ``interfaces`` and ``registry`` are
used by none of the six.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from agno.company.execution import _ExecutorAuthorization
from agno.company.routines import _require_routine_product
from agno.run.authorization import current_authorization, requires_permission
from agno.tools import Toolkit
from agno.utils.log import log_warning
from agno.tools.company import (
    CompanyTools,
    _OptionalInt,
    _OptionalString,
    _page,
    _permission,
)

from config import settings
from db import get_postgres_db

TOOL_NAMES: tuple[str, ...] = (
    "list_company_products",
    "get_company_product",
    "list_company_projects",
    "list_company_tasks",
    "propose_company_project",
    "propose_company_task",
)

INSTRUCTIONS = """\
Company tools: read the company's Products, Projects and Tasks, and propose a \
Project or a Task.
- When a person is in the conversation, ask them before you propose a Project \
or a Task, and say which Product it goes in. If they named no Product, list \
the Products and ask which one.
- In an unattended run (a Routine, a Task or a schedule), propose without \
asking, in the run's Product.
- A Task belongs to a Project in the same Product: list the Projects first, \
and propose a Project when none fits.
- In a Routine run, propose a Project; a Project with the same name in the \
Product is not proposed twice. A Task proposal is refused in a Routine run.
- You never accept, approve, edit or delete Company records; a person does.
- In a Task run, your final reply is saved as the Task's result."""


def _token_mode() -> bool:
    return settings.auth.mode == "token"


class _CompanyTools(CompanyTools):
    """agno's ``CompanyTools``, told whether the OS checks permissions."""

    def _authorization_on(self) -> bool:
        return _token_mode()


def _authority(run_context: Any) -> Any:
    return current_authorization() or getattr(run_context, "authorization", None)


def _pinned_product(run_context: Any) -> str | None:
    """The Product a Routine or Task run is limited to; ``None`` outside one."""
    authority = _authority(run_context)
    if isinstance(authority, _ExecutorAuthorization):
        return authority.product_id
    return None


class IxoraCompanyTools(Toolkit):
    """Read Products, Projects and Tasks; propose a Project or a Task."""

    def __init__(self) -> None:
        self._company = _CompanyTools(
            get_postgres_db(),
            user_isolation=_token_mode(),
            include_tools=list(TOOL_NAMES),
        )
        super().__init__(
            name="company",
            tools=[getattr(self, name) for name in TOOL_NAMES],
            instructions=INSTRUCTIONS,
            add_instructions=True,
        )

    @requires_permission()
    def list_company_products(
        self,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List the company's Products. In a Routine or Task run, only its Product.

        Args:
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        pinned = _pinned_product(_agno_run_context)
        if pinned is None:
            return self._company.list_company_products(
                limit=limit, page=page, _agno_run_context=_agno_run_context
            )
        limit = 20 if limit is None else limit
        page = 1 if page is None else page
        _permission("products", "read", _agno_run_context)
        product = self._company._sync().get(pinned)
        rows = [] if product is None else [product]
        return _page((rows if page == 1 else [], len(rows)), limit, page)

    @requires_permission()
    def get_company_product(
        self, product_id: str, _agno_run_context: Any | None = None
    ) -> str:
        """Read a Product's purpose, configuration and status."""
        _require_routine_product(product_id, _authority(_agno_run_context))
        return self._company.get_company_product(
            product_id, _agno_run_context=_agno_run_context
        )

    @requires_permission()
    def list_company_projects(
        self,
        product_id: _OptionalString = None,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List proposed and active Projects. In a Routine or Task run, only its Product's.

        Args:
            product_id: Product ID; null includes all Products.
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        return self._company.list_company_projects(
            product_id=_pinned_product(_agno_run_context) or product_id,
            limit=limit,
            page=page,
            _agno_run_context=_agno_run_context,
        )

    @requires_permission()
    def list_company_tasks(
        self,
        product_id: _OptionalString = None,
        status: _OptionalString = None,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List Tasks, optionally by status. In a Routine or Task run, only its Product's.

        Args:
            product_id: Product ID; null includes all Products.
            status: backlog, ready, in_progress, in_review, done or cancelled; null includes all.
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        return self._company.list_company_tasks(
            product_id=_pinned_product(_agno_run_context) or product_id,
            status=status,
            limit=limit,
            page=page,
            _agno_run_context=_agno_run_context,
        )

    @requires_permission()
    def propose_company_project(
        self,
        product_id: str,
        name: str,
        outcome: _OptionalString = None,
        _agno_run_context: Any | None = None,
    ) -> str:
        """Propose a Project in a Product for a person to approve.

        Args:
            product_id: The Product the Project belongs to.
            name: Project name.
            outcome: Expected outcome; null leaves it unspecified.
        """
        _require_routine_product(product_id, _authority(_agno_run_context))
        return self._company.propose_company_project(
            product_id, name, outcome=outcome, _agno_run_context=_agno_run_context
        )

    @requires_permission()
    def propose_company_task(
        self,
        product_id: str,
        project_id: str,
        title: str,
        brief: _OptionalString = None,
        _agno_run_context: Any | None = None,
    ) -> str:
        """Propose a Task in a Project's Backlog for a person to accept.

        Args:
            product_id: The Product the Task belongs to.
            project_id: A Project in that Product; propose one first when none fits.
            title: Task title.
            brief: What the Task delivers and how it is checked; null leaves it unspecified.
        """
        _require_routine_product(product_id, _authority(_agno_run_context))
        return self._company.propose_company_task(
            product_id,
            title,
            brief=brief,
            project_id=project_id,
            _agno_run_context=_agno_run_context,
        )


def add_company_tools(agents: Iterable[Any]) -> None:
    """Append one :class:`IxoraCompanyTools` to each agent that has none.

    ``app.factory`` calls it on the pack agents while Company is on. They are
    module-level objects, so a second boot in the same process finds the
    toolkit and adds no other. An agent whose ``tools`` is not a list (a
    callable factory) is left as it is, with a warning.
    """
    for agent in agents:
        tools = [] if agent.tools is None else agent.tools
        if not isinstance(tools, list):
            log_warning(
                f"Agent {agent.id!r} gets no Company tools: its tools are not a list."
            )
            continue
        if not any(isinstance(tool, IxoraCompanyTools) for tool in tools):
            agent.tools = [*tools, IxoraCompanyTools()]
