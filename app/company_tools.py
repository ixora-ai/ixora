"""The Company tools an IBM i agent gets (``IxoraCompanyTools``).

While ``IXORA_COMPANY`` is on, ``app._agent_load`` appends one to every
manifest agent, unless its manifest says ``company: false``, and
``app.factory`` appends one to every pack agent at boot
(:func:`add_company_tools`). A pack team's members are separate copies of the
pack agents and get none, nor do the team leaders and the agents agno builds
(Ixora Assistant, Platform Builder, Mini Agent). It has
six tools: ``list_company_goals``, ``get_company_goal``,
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
- **Goal pin.** A Routine run is limited to its Goal and a Task run to its
  Task's Goal (agno's ``_ExecutorAuthorization``, :func:`_pin`): the list
  tools ignore a ``goal_id`` argument and use the run's,
  ``list_company_goals`` lists only that Goal, and ``get_company_goal`` and
  both propose tools refuse another one. A Task with no Goal limits its run
  to the records with no Goal: the list tools return only those,
  ``list_company_goals`` returns none, and ``get_company_goal`` and both
  propose tools, which name a Goal, refuse. Outside such a run (a chat, a
  plain schedule), the tools reach every Goal.
- **Evidence.** In a Routine run, ``report_finding`` and
  ``propose_company_task`` cite the agent's own tool results in the run
  (``evidence_tools``), which :mod:`app.company_evidence` turns into evidence.
  agno would accept only documents read from a Goal's Sources.
- **Routines.** A Routine run proposes a Task with a ``proposal_key``: the
  same key in the same Goal returns the Task proposed before, even a finished
  one, so a key names one problem. The Task is a Routine proposal
  (``origin: routine``), which the Routine's auto-accept policy may accept. A
  Routine run also proposes Projects, which agno does not duplicate by name
  within a Goal. A Routine reports Findings only when it has the
  ``report-finding`` skill (agno's rule).

The inner ``CompanyTools`` gets what ``AgentOS._bind_company_tools`` would
give it for these six tools, which that binder never sees on a stored agent:
the OS database (its schedule database too, by default), ``user_isolation``
as ixora sets it on ``AgentOS`` (on in token mode), and whether the OS checks
permissions (token mode), which decides whether a Goal or Backlog listing
names the Routines waiting for a person. ``interfaces`` and ``registry`` are
used by none of the six.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
from typing import Any

import json
import time
from uuid import uuid4

from agno.company.execution import _ExecutorAuthorization
from agno.company.routines import _RoutineAuthorization, _require_routine_goal
from agno.run.authorization import current_authorization, requires_permission
from agno.tools import Toolkit
from agno.utils.log import log_warning
from agno.tools.company import (
    CompanyTools,
    _OptionalInt,
    _OptionalString,
    _page,
    _permission,
    _task_status,
)

from app.company_evidence import agent_evidence
from config import settings
from db import get_postgres_db

TOOL_NAMES: tuple[str, ...] = (
    "list_company_goals",
    "get_company_goal",
    "list_company_projects",
    "list_company_tasks",
    "propose_company_project",
    "propose_company_task",
    "list_goal_findings",
    "report_finding",
)

INSTRUCTIONS = """\
Company tools: read the company's Goals, Projects and Tasks, and propose a \
Project or a Task.
- When a person is in the conversation, ask them before you propose a Project \
or a Task, and say which Goal it goes in. If they named no Goal, list \
the Goals and ask which one.
- In an unattended run (a Routine, a Task or a schedule), propose without \
asking, in the run's Goal.
- A Task belongs to a Project in the same Goal: list the Projects first, \
and propose a Project when none fits.
- In a Routine run, follow the Routine's instructions. Check what the Goal \
already knows first: list_goal_findings and list_company_tasks.
- report_finding shares what you learned: a conclusion someone would act \
on differently. propose_company_task asks for a concrete piece of work. \
Never both for the same discovery. At most three Findings per run; if \
nothing qualifies, report nothing.
- In a Routine run, both cite evidence_tools: the names of the tools you \
called in this run whose results support it. Call the tools first.
- A Routine's Task needs a proposal_key that names the problem, such as \
stale-placed-orders-2026-12-14. The same key returns the Task proposed \
before.
- In a Routine run, put each Task in a Project for its problem: propose the \
Project first, then the Task with its project_id. A Task in the Default \
Project always waits for a person.
- You never accept, approve, edit or delete Company records; a person does.
- In a Task run, your final reply is saved as the Task's result."""


def _token_mode() -> bool:
    return settings.auth.mode == "token"


class _CompanyTools(CompanyTools):
    """agno's ``CompanyTools``, told whether the OS checks permissions."""

    def _authorization_on(self) -> bool:
        return _token_mode()


def shared_company_tools() -> IxoraCompanyTools:
    """The one toolkit every stored agent attaches: it holds nothing of an
    agent or a run."""
    return _company_toolkit(get_postgres_db(), _token_mode())


@lru_cache(maxsize=4)
def _company_toolkit(db: Any, token_mode: bool) -> IxoraCompanyTools:
    # Keyed by what IxoraCompanyTools reads when it is built.
    return IxoraCompanyTools()


def _authority(run_context: Any) -> Any:
    return current_authorization() or getattr(run_context, "authorization", None)


def _pin(run_context: Any) -> tuple[bool, str | None]:
    """Whether the run is limited to one Goal's records, and that Goal: a
    Routine run to its Goal, a Task run to its Task's Goal, which is ``None``
    for a Task with no Goal (the records with no Goal). agno's own rule
    (``agno.company.routines._require_routine_goal``)."""
    authority = _authority(run_context)
    if not isinstance(authority, _ExecutorAuthorization):
        return False, None
    bound = authority.goal_id is not None or authority.task_id is not None
    return bound, authority.goal_id


class IxoraCompanyTools(Toolkit):
    """Read Goals, Projects and Tasks; propose a Project or a Task."""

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
    def list_company_goals(
        self,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List the company's Goals. In a Routine or Task run, only its Goal.

        Args:
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        pinned, goal_id = _pin(_agno_run_context)
        if not pinned:
            return self._company.list_company_goals(
                limit=limit, page=page, _agno_run_context=_agno_run_context
            )
        limit = 20 if limit is None else limit
        page = 1 if page is None else page
        _permission("goals", "read", _agno_run_context)
        goal = None if goal_id is None else self._company._sync().get(goal_id)
        rows = [] if goal is None else [goal]
        return _page((rows if page == 1 else [], len(rows)), limit, page)

    @requires_permission()
    def get_company_goal(
        self, goal_id: str, _agno_run_context: Any | None = None
    ) -> str:
        """Read a Goal's objective, configuration and status."""
        _require_routine_goal(goal_id, _authority(_agno_run_context))
        return self._company.get_company_goal(
            goal_id, _agno_run_context=_agno_run_context
        )

    @requires_permission()
    def list_company_projects(
        self,
        goal_id: _OptionalString = None,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List proposed and active Projects. In a Routine or Task run, only its Goal's.

        Args:
            goal_id: Goal ID; null includes all Goals.
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        pinned, pinned_goal = _pin(_agno_run_context)
        if pinned and pinned_goal is None:
            limit = 20 if limit is None else limit
            page = 1 if page is None else page
            _permission("projects", "read", _agno_run_context)
            return _page(
                self._company._sync().list_projects(
                    has_goal=False, limit=limit, page=page
                ),
                limit,
                page,
            )
        return self._company.list_company_projects(
            goal_id=pinned_goal if pinned else goal_id,
            limit=limit,
            page=page,
            _agno_run_context=_agno_run_context,
        )

    @requires_permission()
    def list_company_tasks(
        self,
        goal_id: _OptionalString = None,
        status: _OptionalString = None,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """List Tasks, optionally by status. In a Routine or Task run, only its Goal's.

        Args:
            goal_id: Goal ID; null includes all Goals.
            status: backlog, ready, in_progress, in_review, done or cancelled; null includes all.
            limit: Maximum results per page; null uses 20.
            page: One-based page number; null uses 1.
        """
        pinned, pinned_goal = _pin(_agno_run_context)
        if pinned and pinned_goal is None:
            limit = 20 if limit is None else limit
            page = 1 if page is None else page
            _permission("tasks", "read", _agno_run_context)
            return _page(
                self._company._sync().list_tasks(
                    has_goal=False,
                    status=_task_status(status),
                    limit=limit,
                    page=page,
                ),
                limit,
                page,
            )
        return self._company.list_company_tasks(
            goal_id=pinned_goal if pinned else goal_id,
            status=status,
            limit=limit,
            page=page,
            _agno_run_context=_agno_run_context,
        )

    @requires_permission()
    def propose_company_project(
        self,
        goal_id: str,
        name: str,
        outcome: _OptionalString = None,
        _agno_run_context: Any | None = None,
    ) -> str:
        """Propose a Project in a Goal for a person to approve.

        Args:
            goal_id: The Goal the Project belongs to.
            name: Project name.
            outcome: Expected outcome; null leaves it unspecified.
        """
        _require_routine_goal(goal_id, _authority(_agno_run_context))
        return self._company.propose_company_project(
            goal_id, name, outcome=outcome, _agno_run_context=_agno_run_context
        )

    @requires_permission()
    def propose_company_task(
        self,
        goal_id: str,
        project_id: str,
        title: str,
        brief: _OptionalString = None,
        proposal_key: _OptionalString = None,
        evidence_tools: list[str] | None = None,
        executor_id: _OptionalString = None,
        _agno_run_context: Any | None = None,
        _agno_agent: Any | None = None,
    ) -> str:
        """Propose a Task in a Project's Backlog for a person, or the Routine's auto-accept policy, to accept.

        Args:
            goal_id: The Goal the Task belongs to.
            project_id: A Project in that Goal; propose one first when none fits.
            title: Task title.
            brief: What the Task delivers and how it is checked; null leaves it unspecified.
            proposal_key: Routine runs only: a stable name for the problem. The same key returns the earlier Task.
            evidence_tools: Routine runs only: tools called in this run whose results support the proposal.
            executor_id: The agent that should do the Task; null leaves it to whoever accepts.
        """
        authority = _authority(_agno_run_context)
        _require_routine_goal(goal_id, authority)
        executor_type = "agent" if executor_id else None
        if not isinstance(authority, _RoutineAuthorization):
            return self._company.propose_company_task(
                goal_id,
                title,
                brief=brief,
                project_id=project_id,
                executor_type=executor_type,
                executor_id=executor_id,
                _agno_run_context=_agno_run_context,
            )
        from agno.company.manager import _proposal_history, _task_goal
        from agno.tools.company import _identity, _public_json
        from agno.utils.string import hash_string_sha256

        _permission("tasks", "write", _agno_run_context)
        if not proposal_key:
            raise ValueError(
                "A Routine proposes a Task with a proposal_key that names the problem"
            )
        agent_id = getattr(_agno_agent, "id", None)
        evidence = agent_evidence(_agno_run_context, agent_id, evidence_tools)
        manager = self._company._sync()
        project = manager._task_project(project_id, None)
        goal_id = _task_goal(goal_id, project) or goal_id
        identity = ["agent", agent_id, proposal_key]
        task = {
            "title": title,
            "brief": brief,
            "evidence": evidence,
            "dedupe_key": hash_string_sha256(json.dumps(identity)),
            "id": str(uuid4()),
            "goal_id": goal_id,
            "project_id": project["id"],
            "status": "backlog",
            "executor_type": executor_type,
            "executor_id": executor_id,
            "origin": "routine",
            "routine_id": authority.routine_id,
            "session_id": str(uuid4()),
            "user_id": _identity(_agno_run_context),
            "transitions": _proposal_history("backlog"),
            "created_at": int(time.time()),
            "updated_at": None,
            "deleted_at": None,
        }
        return _public_json(manager.db.create_task(task))

    @requires_permission()
    def list_goal_findings(
        self,
        goal_id: _OptionalString = None,
        acknowledged: bool | None = None,
        limit: _OptionalInt = 20,
        page: _OptionalInt = 1,
        _agno_run_context: Any | None = None,
    ) -> str:
        """Read a Goal's Findings, newest first. In a Routine run, its Goal's.

        Args:
            goal_id: Goal to read; null reads company-wide Findings, or the Routine's Goal.
            acknowledged: True for acknowledged, false for unacknowledged, null for all.
            limit: Findings per page from 1 to 100; null uses 20.
            page: One-based page number; null uses 1.
        """
        return self._company.list_goal_findings(
            goal_id=goal_id,
            acknowledged=acknowledged,
            limit=limit,
            page=page,
            _agno_run_context=_agno_run_context,
        )

    @requires_permission()
    def report_finding(
        self,
        key: str,
        title: str,
        finding: str,
        why_it_matters: str,
        evidence_tools: list[str],
        uncertainty: _OptionalString = None,
        recommendation: _OptionalString = None,
        goal_id: _OptionalString = None,
        _agno_run_context: Any | None = None,
        _agno_agent: Any | None = None,
    ) -> str:
        """Share a discovery about a Goal, backed by tool results from this run.

        Reuse a stable key for the same discovery. Report at most three new Findings per run.

        Args:
            key: Short stable name for the discovery, reused when it is reported again.
            title: The conclusion, in one line.
            finding: What you found, with the numbers.
            why_it_matters: Why it matters to the Goal.
            evidence_tools: Tools called in this run whose results support it.
            uncertainty: What the evidence leaves open; null if nothing.
            recommendation: A suggested next step; null if none.
            goal_id: The Goal; null uses the Routine's Goal.
        """
        from agno.company.findings import Finding, _finding_goal, _report_result
        from agno.tools.company import _public_json

        _permission("findings", "write", _agno_run_context)
        authority = _authority(_agno_run_context)
        routine = authority if isinstance(authority, _RoutineAuthorization) else None
        if routine is not None and (
            not routine.finding_run_id or not routine.routine_id
        ):
            raise PermissionError(
                "This Routine requires the report-finding skill to report Findings"
            )
        goal_id = _finding_goal(goal_id or None, authority)
        run_id = getattr(_agno_run_context, "run_id", None)
        if not run_id:
            raise ValueError("Reporting a Finding requires a run context")
        agent_id = getattr(_agno_agent, "id", None)
        data = Finding(
            id=str(uuid4()),
            goal_id=goal_id,
            routine_id=routine.routine_id if routine else None,
            schedule_run_id=routine.finding_run_id if routine else None,
            agent_id=agent_id,
            team_id=None,
            run_id=run_id,
            created_at=int(time.time()),
            evidence=agent_evidence(_agno_run_context, agent_id, evidence_tools),
            key=key,
            title=title,
            finding=finding,
            why_it_matters=why_it_matters,
            uncertainty=uncertainty,
            recommendation=recommendation,
        ).model_dump()
        return _public_json(_report_result(self._company.db.create_finding(data)))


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
