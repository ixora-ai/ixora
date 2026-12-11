"""Who may change a Company record: its owner, or an admin.

agno filters no Company record by owner: every caller with a resource's write
or delete scope may change every record. Ixora adds the owner check. An admin
changes any record; anyone else only their own:

- creating a Goal, and a Project or Task in any Goal or in none: always;
- updating, archiving or restoring a Goal, writing its wiki, adding,
  editing, archiving or restoring its Sources, creating a Routine in it: the
  Goal's owner (``goal.user_id``). Archiving a Goal or Project archives the
  live Projects and Tasks in it, so a non-admin archives one only when each
  of those is theirs too; restoring one restores what its archive took down,
  so a non-admin restores one only when each of those is theirs (``409
  not_owner`` otherwise). agno also archives a Goal's Routines with it and
  restores them with it, whoever owns them, and Ixora checks only the Goal's
  owner for that: a scheduled Routine comes back paused, so a restore starts
  nothing on its own;
- updating, pausing, resuming, cancelling, triggering, archiving, restoring
  or deleting a Routine: the Routine's owner (its schedule's ``user_id``);
- updating, archiving, restoring or transitioning a Project: its owner;
- updating, archiving, restoring or transitioning a Task, attaching or
  removing its context, starting or cancelling its run, and writing a file in
  its folder (``tasks/<task-id>/``): the Task's owner (``task.user_id``);
- writing the company wiki (no Goal): admins only;
- adding, editing or restoring a Source agno reads from the API server's
  own disk (every markdown Source, and every git Source that is not an
  ``https://`` URL), in any Goal or through ``POST /company/setup``: admins
  only. agno fetches a website and a git ``https://`` URL over the network.
  An edit is checked against the stored Source and against the reference it
  sets, so a non-admin neither edits a disk Source nor moves a Source onto
  the disk;
- adding, editing or restoring a GitHub or Slack Source: admins only. A
  GitHub Source can name any environment variable of the API process as its
  token, and a Slack Source reads any channel an instance's Slack bot is in.

No one binds a Routine to a service account (agno's ``service_account``
field on a Routine create or update, and on a ``POST /company/setup``
Routine): ``422 routine_service_account``. A Routine runs as its owner.

A Routine's run may write its own Goal's wiki whoever owns the Goal
(Mini Agent's status page): creating the Routine there was the owner's or an
admin's consent. A Task's run may write its own folder whoever it acts for:
starting it was the owner's or an admin's. A record whose owner is ``None``
is an admin's (the Default Project is one). Reads are not checked.

**The actor** (:func:`company_actor`), in order:

1. Under ``IXORA_AUTH=none``: ``local``, an admin.
2. The request's principal (:data:`auth.context.current_principal`): their
   name, and ``sa:<name>`` when a service account acts for them (agno stamps
   what a service account creates with ``sa:<name>``, and the account acts for
   its owner). A record a service account created is also its owner's
   (:func:`require_owner`), however that person calls: their own token,
   another of their accounts, or a run acting for them. A revoked account's
   records are left to admins. The scheduler loopback is the schedule's owner with no admin
   reach, except when the automation tick starts a Task it or a person
   accepted: that start is the accepter's, admin by their stored role.
3. agno's run authority (:func:`agno.run.authorization.current_authorization`)
   outside a request: none is platform work (boot, the automation tick's own
   bookkeeping), which passes. A Company Task or Routine run, or a schedule's,
   is its ``principal_id``, never an admin. Any other authority is the person
   who submitted the queued run, or the automation tick acting on a Routine's
   auto-accept grant: the grantor, admin by their stored role
   (:func:`runtime.resolve.submitter`).

**Where it is checked**, installed once by :func:`install_company_access`:

- ``agno.company.manager.CompanyManager``'s write methods (:data:`_CHECKED`),
  which the REST routes, agno's Company tools, Ixora Assistant's decision tools
  and file tools (for ``wiki/`` and ``goals/``), and the automation tick
  all call;
- ``agno.company.files.CompanyFiles.write`` and ``awrite``: a file written
  in a Task's folder, which no manager method writes (``write_company_file``
  of Ixora Assistant and of Task runs);
- ``agno.os.routers.company.runs._TaskStarter.submit``: every Task run start
  (REST, Ixora Assistant's ``start_company_task``, the tick's dispatch);
- ``agno.os.routers.company.runs._TaskStarter.cancel``: the cancel of a
  Task's run (``POST /company/runs/{run_id}/cancel``), whichever of the
  Task's sessions the run is in (a Task has one session per executor);
- the Routine API handlers agno publishes on ``AgentOS`` for callers that do
  not go through HTTP (``_routine_api_update``, ``_routine_api_pause``,
  ``_routine_api_resume``, ``_routine_api_trigger``, ``_routine_api_delete``):
  Ixora Assistant turning a Routine's auto-accept on or off and its
  ``pause_schedule``, ``resume_schedule``, ``run_routine`` and
  ``delete_schedule`` tools. ``_routine_api_read`` and
  ``_routine_api_live_runs`` only read. They are wrapped each
  time agno builds the Routine router
  (``agno.os.routers.company.heartbeat.get_heartbeat_router``), which is when
  it publishes them. The decision log records these calls
  (:mod:`app.assistant_decisions`);
- ``agno.db.sql.company._archive_children`` and ``_restore_children``: the
  Projects and Tasks a Goal's or Project's archive takes down or restore
  brings back, in its own transaction (a Goal's Routines are archived and
  restored outside these, and are not checked);
- ``agno.company.bootstrap.arehydrate_goal``: the Sources of
  ``POST /company/setup``, which it writes outside the manager (the boot's
  own declarations have no actor, and pass);
- :class:`CompanyAccessMiddleware`: the ``/company/routines`` REST writes,
  which change the schedule outside the manager, and ``POST /company/setup``
  (``ixora company apply``), which writes the ``company-setup`` Goal's
  Sources and Routines outside it: once that Goal exists, only its owner
  or an admin applies again. Plain ``/schedules`` routes show a caller only
  their own schedules and change a Company Routine only for an admin.

A Task's question (a run that ended with ``needs_input``) is answered by
moving the Task back to Ready, over REST or with Ixora Assistant's
``message_company_task``. Both go through ``transition_task``, so only the
Task's owner or an admin answers it.

A refusal is :class:`NotOwner`: ``403 not_owner`` over REST, and a
``PermissionError`` agno's tools return to the model as the tool's error. A
restore refused for what it brings back is ``409 not_owner`` (only the REST
routes restore a Goal or Project, and agno answers a ``PermissionError``
there as a bare 403). The
boot stops when Company's database is not a synchronous one (the sync
``CompanyManager`` is the one checked) or a patched agno symbol moved.

**Routine auto-accept** is a second rule installed here
(:func:`leave_auto_accept_off`): a new Routine accepts none of its own
proposals unless the request that creates it says so.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from agno.db.base import AsyncBaseDb, BaseDb
from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID
from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from sqlalchemy import select
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.asgi import buffered, json_object
from app.assistant_decisions import recorded
from app.errors import ApiError
from auth.context import current_principal
from auth.principals import LOCAL_PRINCIPAL, Principal
from config import settings
from runtime.resolve import submitter, unattended

_PATCHED = "_ixora_company_access"


class NotOwner(ApiError, PermissionError):
    """A change to a Company record by someone who is neither its owner nor an
    admin. An ``ApiError`` for REST, a ``PermissionError`` for agno's tools."""

    def __init__(self, kind: str | None, detail: str | None = None) -> None:
        if detail is None:
            detail = (
                f"Only this {kind}'s owner or an admin may change it."
                if kind
                else "Only an admin may write the company wiki."
            )
        ApiError.__init__(self, 403, "not_owner", detail)

    def __str__(self) -> str:
        return str(self.detail)


@dataclass(frozen=True)
class Actor:
    """Who changes a Company record: the owner ids they hold, and whether
    they are an admin."""

    names: frozenset[str]
    admin: bool

    def owns(self, owner: str | None) -> bool:
        return self.admin or (owner is not None and owner in self.names)


def _of(principal: Principal) -> Actor:
    names = {principal.name}
    if principal.via and principal.via.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
        names.add(principal.via)
    return Actor(frozenset(names), principal.is_admin)


def _stored(name: str) -> Actor:
    """``name`` with their stored role; an inactive person is no admin."""
    person = submitter(name)
    return Actor(frozenset({name}), False) if person is None else _of(person)


def company_actor() -> Actor | None:
    """Who is changing a Company record now (see the module docs); ``None``
    for platform work, which passes."""
    from agno.company.execution import _automatic_task
    from agno.run.authorization import current_authorization

    if settings.auth.mode == "none":
        return _of(LOCAL_PRINCIPAL)
    principal = current_principal.get()
    if principal is not None:
        if (
            principal.via == INTERNAL_SCHEDULER_USER_ID
            and _automatic_task.get() is not None
        ):
            return _stored(principal.name)
        return _of(principal)
    authority = current_authorization()
    if authority is None:
        return None
    name = authority.context.principal_id
    if unattended(authority):
        return Actor(frozenset({name} if name else ()), False)
    return _stored(name) if name else Actor(frozenset(), False)


def _account_owner(owner: str | None) -> str | None:
    """The person who owns service account ``owner`` (``sa:<name>``), while
    the account is unrevoked; ``None`` for any other owner."""
    if owner is None or not owner.startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX):
        return None
    from auth.principals import get_principal_service

    account = get_principal_service().service_account_owner(
        owner.removeprefix(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
    )
    return None if account is None else account.owner_name


def require_owner(kind: str | None, owner: str | None) -> None:
    """Raise :class:`NotOwner` unless the actor may change a ``kind`` record
    owned by ``owner`` (``kind`` ``None``: the company wiki). A record a
    service account created is also the account owner's."""
    actor = company_actor()
    if actor is None or actor.admin:
        return
    if kind is None or not (actor.owns(owner) or _account_owner(owner) in actor.names):
        raise NotOwner(kind)


# ---------------------------------------------------------------------------
# CompanyManager
# ---------------------------------------------------------------------------

# Each checked write: the record kind and the argument naming it. A Source is
# checked against its Goal's owner.
_CHECKED: dict[str, tuple[str, str]] = {
    "update": ("Goal", "goal_id"),
    "delete": ("Goal", "goal_id"),
    "restore": ("Goal", "goal_id"),
    "create_routine": ("Goal", "goal_id"),
    "write_wiki": ("Goal", "goal_id"),
    "create_source": ("Goal", "goal_id"),
    "add_source": ("Goal", "goal_id"),
    "edit_source": ("Source", "source_id"),
    "delete_source": ("Source", "source_id"),
    "restore_source": ("Source", "source_id"),
    "update_project": ("Project", "project_id"),
    "delete_project": ("Project", "project_id"),
    "restore_project": ("Project", "project_id"),
    "transition_project": ("Project", "project_id"),
    "update_task": ("Task", "task_id"),
    "delete_task": ("Task", "task_id"),
    "restore_task": ("Task", "task_id"),
    "transition_task": ("Task", "task_id"),
    "change_task_context": ("Task", "task_id"),
}

_READERS: dict[str, str] = {
    "Goal": "get_goal",
    "Project": "get_project",
    "Task": "get_task",
    "Source": "get_source",
}


def _record(db: Any, kind: str, record_id: str) -> dict[str, Any] | None:
    found: dict[str, Any] | None = getattr(db, _READERS[kind])(
        record_id, include_deleted=True
    )
    return found


# The Source types only an admin adds, edits or restores (see the module docs).
_ADMIN_SOURCE_TYPES = ("github", "slack")


def _require_remote_source(source_type: Any, reference: Any) -> None:
    """Raise :class:`NotOwner` unless the actor may set a Source of
    ``source_type`` reading ``reference``: a GitHub or Slack Source, and one
    agno reads from the API server's own disk, is an admin's (see the module
    docs)."""
    from agno.company.sources import is_remote_git

    if source_type in _ADMIN_SOURCE_TYPES:
        detail = "Only an admin may add, edit or restore a GitHub or Slack Source."
    elif source_type == "website" or (
        isinstance(reference, str)
        and is_remote_git({"type": source_type, "reference": reference})
    ):
        return
    else:
        detail = (
            "Only an admin may add, edit or restore a Source read from the "
            "server's disk: a markdown Source, or a git Source that is not an "
            "https:// URL."
        )
    actor = company_actor()
    if actor is not None and not actor.admin:
        raise NotOwner("Source", detail)


# The writes that set what a Source reads: the call's own type and reference;
# on a restore, the stored Source's; on an edit, the stored Source's and the
# reference the edit sets (the type does not change).
_SETS_SOURCE = ("create_source", "add_source", "edit_source", "restore_source")


def _check_source(db: Any, method: str, arguments: dict[str, Any]) -> None:
    if method == "create_source" or method == "add_source":
        _require_remote_source(arguments.get("type"), arguments.get("reference"))
        return
    stored = _record(db, "Source", arguments["source_id"])
    if stored is None:  # agno answers that it is not found
        return
    _require_remote_source(stored.get("type"), stored.get("reference"))
    changes = arguments.get("changes") or {}
    if method == "edit_source" and "reference" in changes:
        _require_remote_source(stored.get("type"), changes["reference"])


def _checked_archive_children(function: Callable[..., Any]) -> Callable[..., Any]:
    """agno's archive of a Goal's or Project's live children, in the
    archive's own transaction under the Goal lock that every child create,
    move and restore also takes: a non-admin archives the parent only when
    every child is theirs; the refusal rolls the archive back."""

    @functools.wraps(function)
    def archive_children(
        sess: Any, table: Any, condition: Any, parent: dict[str, str], now: int
    ) -> Any:
        actor = company_actor()
        if actor is not None and not actor.admin:
            kind = parent["type"].capitalize()
            child_kind = "Task" if "project_id" in table.c else "Project"
            rows = sess.execute(
                select(table).where(condition, table.c.deleted_at.is_(None))
            ).mappings()
            for row in rows:
                try:
                    require_owner(child_kind, row["user_id"])
                except NotOwner:
                    raise NotOwner(
                        kind,
                        f"This {kind} holds a {child_kind} someone else owns; only "
                        "an admin may archive it.",
                    ) from None
        return function(sess, table, condition, parent, now)

    return archive_children


def _checked_restore_children(function: Callable[..., Any]) -> Callable[..., Any]:
    """agno's restore of a Goal's or Project's children, in the restore's
    own transaction: a non-admin restores the parent only when every child its
    archive took down is theirs; the refusal, ``409 not_owner``, rolls the
    restore back."""

    @functools.wraps(function)
    def restore_children(
        sess: Any, table: Any, condition: Any, parent: dict[str, str], now: int
    ) -> Any:
        actor = company_actor()
        if actor is not None and not actor.admin:
            kind = parent["type"].capitalize()
            child_kind = "Task" if "project_id" in table.c else "Project"
            rows = sess.execute(
                select(table).where(condition, table.c.deleted_at.is_not(None))
            ).mappings()
            for row in rows:
                # The rows agno restores: the last event is this parent's archive.
                last = (row["transitions"] or [{}])[-1]
                if last.get("action") != "archive" or last.get("archived_by") != parent:
                    continue
                try:
                    require_owner(child_kind, row["user_id"])
                except NotOwner:
                    raise ApiError(
                        409,
                        "not_owner",
                        f"This {kind}'s archive took a {child_kind} someone else "
                        "owns; only an admin may restore it.",
                    ) from None
        return function(sess, table, condition, parent, now)

    return restore_children


def _routine_writes_its_wiki(goal_id: str) -> bool:
    from agno.company.routines import _RoutineAuthorization
    from agno.run.authorization import current_authorization

    authority = current_authorization()
    return isinstance(authority, _RoutineAuthorization) and authority.goal_id == goal_id


def _check_manager_call(db: Any, method: str, record_id: str | None) -> None:
    kind, _ = _CHECKED[method]
    if record_id is None:  # write_wiki without a Goal: the company wiki
        require_owner(None, None)
        return
    if method == "write_wiki" and _routine_writes_its_wiki(record_id):
        return
    if kind == "Source":
        source = _record(db, "Source", record_id)
        if source is None:
            return  # agno answers that it is not found
        kind, record_id = "Goal", source["goal_id"]
    record = _record(db, kind, record_id)
    if record is not None:
        require_owner(kind, record.get("user_id"))


def _checked(method: str, function: Callable[..., Any]) -> Callable[..., Any]:
    signature = inspect.signature(function)
    argument = _CHECKED[method][1]

    @functools.wraps(function)
    def checked(self: Any, *args: Any, **kwargs: Any) -> Any:
        bound = signature.bind(self, *args, **kwargs).arguments
        _check_manager_call(self.db, method, bound.get(argument))
        if method in _SETS_SOURCE:
            _check_source(self.db, method, bound)
        return function(self, *args, **kwargs)

    return checked


def _checked_rehydrate(function: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(function)
    async def rehydrate(db: Any, goal: Any, *rest: Any, **kwargs: Any) -> Any:
        for source in goal.sources:
            await asyncio.to_thread(
                _require_remote_source, source.type, source.reference
            )
        return await function(db, goal, *rest, **kwargs)

    return rehydrate


# ---------------------------------------------------------------------------
# Task runs and Routines
# ---------------------------------------------------------------------------


def _checked_submit(function: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(function)
    async def submit(
        self: Any, task_id: str, caller: Any, attempt: Any, value: Any, *rest: Any
    ) -> Any:
        await asyncio.to_thread(require_owner, "Task", value.get("user_id"))
        return await function(self, task_id, caller, attempt, value, *rest)

    return submit


def _checked_cancel(function: Callable[..., Any]) -> Callable[..., Any]:
    """The cancel of a Task's run. The Task is the one agno resolves for the
    run (``run_task``): by the run's queue ticket, or by any of the Task's
    sessions. A run agno does not find is agno's to answer."""

    @functools.wraps(function)
    async def cancel(self: Any, run_id: str, caller: Any, *rest: Any) -> Any:
        _, task = await self.run_task(run_id, caller.app)
        await asyncio.to_thread(require_owner, "Task", task.get("user_id"))
        return await function(self, run_id, caller, *rest)

    return cancel


def _check_routine(schedule_db: Any, routine_id: str) -> None:
    """The owner check of a Company Routine (its schedule's ``user_id``); any
    other schedule id passes, and agno answers."""
    row = schedule_db.get_schedule(routine_id)
    if row is not None and row.get("managed_by") == "company":
        require_owner("Routine", row.get("user_id"))


# The Routine API handlers agno publishes on AgentOS for callers that do not
# go through HTTP: Ixora Assistant's tools, and agno's own /schedules routes
# when an admin resumes a Routine there. agno also publishes
# _routine_api_read and _routine_api_live_runs, which only read.
_ROUTINE_HANDLERS = (
    "_routine_api_update",
    "_routine_api_pause",
    "_routine_api_resume",
    "_routine_api_trigger",
    "_routine_api_delete",
)


class RoutineServiceAccount(ApiError, ValueError):
    """A request that binds a Routine to a service account, which Ixora
    refuses for everyone. A ``ValueError`` for agno's tools."""

    def __init__(self) -> None:
        ApiError.__init__(
            self,
            422,
            "routine_service_account",
            "Ixora does not run a Routine as a service account: a Routine runs "
            "as its owner. Leave out service_account.",
        )

    def __str__(self) -> str:
        return str(self.detail)


def _checked_routine_handler(agent_os: Any, function: Any) -> Any:
    @functools.wraps(function)
    async def handler(routine_id: str, *rest: Any, **kwargs: Any) -> Any:
        await asyncio.to_thread(_check_routine, agent_os.db, routine_id)
        # _routine_api_update's body (agno's RoutineUpdate).
        for argument in (*rest, *kwargs.values()):
            fields = getattr(argument, "model_fields_set", None)
            if isinstance(fields, set) and "service_account" in fields:
                raise RoutineServiceAccount()
        return await function(routine_id, *rest, **kwargs)

    return handler


def _checked_heartbeat_router(function: Callable[..., Any]) -> Callable[..., Any]:
    """agno's Routine router build, which publishes the handlers of
    :data:`_ROUTINE_HANDLERS` on the ``AgentOS`` (at ``get_app`` and again on
    each re-provision): each is replaced with one that checks the Routine's
    owner first. The routes themselves call the unwrapped handlers, behind
    :class:`CompanyAccessMiddleware`."""

    @functools.wraps(function)
    def get_heartbeat_router(agent_os: Any) -> Any:
        router = function(agent_os)
        for name in _ROUTINE_HANDLERS:
            handler = getattr(agent_os, name, None)
            if not inspect.iscoroutinefunction(handler):
                raise _moved(f"agno's Routine router no longer sets AgentOS.{name}")
            # Recorded outermost, so an owner refusal is in the decision log.
            setattr(
                agent_os, name, recorded(_checked_routine_handler(agent_os, handler))
            )
        return router

    return get_heartbeat_router


# ---------------------------------------------------------------------------
# Routine auto-accept
# ---------------------------------------------------------------------------

# agno 3.3 gives a Routine a person creates the default auto-accept policy
# (its proposals are accepted and run with no person) when the request does
# not set ``auto_accept``. Here a new Routine keeps auto-accept off unless the
# request sets it: over REST the missing field is sent to agno as ``false``,
# and the chat tools (``create_goal_routine``, ``create_company_goal``) leave
# it off. A person turns it on with ``PATCH /company/routines/{id}`` or Ixora
# Assistant's ``turn_on_routine_auto_accept``.


def leave_auto_accept_off(routine: Any) -> bool:
    """Set ``auto_accept`` to ``False`` on a Routine a request declares
    without it; whether it was set."""
    if isinstance(routine, dict) and "auto_accept" not in routine:
        routine["auto_accept"] = False
        return True
    return False


def _without_default_auto_accept(
    scope: Scope, body: bytes, replay: Receive, *, setup: bool
) -> tuple[Scope, Receive]:
    """The request with :func:`leave_auto_accept_off` applied to the Routine
    its JSON ``body`` creates (``POST /company/routines``) or to each of its
    ``routines`` (``setup``: ``POST /company/setup``). ``replay`` is
    :func:`app.asgi.buffered`'s. A body that is not a JSON object is sent as
    it is, and agno answers."""
    sent = json_object(body)
    if sent is None:
        return scope, replay
    routines = sent.get("routines") if setup else [sent]
    if not isinstance(routines, list):
        return scope, replay
    # Every routine, not the first one that lacks the field.
    if not [routine for routine in routines if leave_auto_accept_off(routine)]:
        return scope, replay
    body = json.dumps(sent).encode()
    headers = [
        (key, str(len(body)).encode() if key == b"content-length" else value)
        for key, value in scope["headers"]
    ]
    delivered = False

    async def receive() -> Message:
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        while (message := await replay())["type"] == "http.request":
            pass  # the original body
        return message

    return {**scope, "headers": headers}, receive


def _auto_accept_left_off(function: Callable[..., Any]) -> Callable[..., Any]:
    """agno's default for a Routine created in chat
    (``agno.tools.company._adefault_auto_accept``), told the person asked for
    auto-accept off: it changes nothing and returns the note that says how to
    turn it on."""

    @functools.wraps(function)
    async def default_auto_accept(
        agent_os: Any, row: Any, asked_off: Any, run_context: Any
    ) -> Any:
        return await function(agent_os, row, True, run_context)

    return default_auto_accept


_ROUTINES = re.compile(
    r"/company/routines(?:/(?P<id>[^/]+)(?:/(?P<action>[^/]+))?)?/?$"
)
_ROUTINE_ACTIONS = {"pause", "resume", "cancel", "trigger", "archive", "restore"}
_SETUP = re.compile(r"/company/setup/?$")
# The one Goal ``POST /company/setup`` creates and applies into.
_SETUP_GOAL = "company-setup"


def _refuse_service_account(routine: Any) -> None:
    """Raise :class:`RoutineServiceAccount` when the JSON Routine ``routine``
    (a create, an update, or a ``POST /company/setup`` Routine) names a
    service account."""
    if isinstance(routine, dict) and "service_account" in routine:
        raise RoutineServiceAccount()


class CompanyAccessMiddleware:
    """The owner check for the ``/company/routines`` writes: creating one
    (the body's Goal), and updating, deleting, pausing, resuming,
    cancelling, triggering, archiving or restoring one; and for
    ``POST /company/setup`` into an existing ``company-setup`` Goal. A
    Routine or Goal not found passes, and agno answers. A Routine either
    request creates keeps auto-accept off unless the request sets it
    (:func:`leave_auto_accept_off`), and a Routine that a create, update or
    setup binds to a service account is refused
    (:class:`RoutineServiceAccount`)."""

    def __init__(self, app: ASGIApp, schedule_db: Any, company_db: Any) -> None:
        self.app = app
        self.schedule_db = schedule_db
        self.company_db = company_db

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refusal: ApiError | None = None
        http = scope["type"] == "http"
        match = _ROUTINES.search(scope["path"]) if http else None
        if http and scope["method"] == "POST" and _SETUP.search(scope["path"]):
            try:
                await asyncio.to_thread(
                    _check_manager_call,
                    self.company_db,
                    "create_routine",
                    _SETUP_GOAL,
                )
                body, receive = await buffered(receive)
                routines = (json_object(body) or {}).get("routines")
                if isinstance(routines, list):
                    for routine in routines:
                        _refuse_service_account(routine)
                scope, receive = _without_default_auto_accept(
                    scope, body, receive, setup=True
                )
            except ApiError as exc:
                refusal = exc
        if match is not None:
            method, routine_id, action = scope["method"], match["id"], match["action"]
            try:
                if method == "POST" and routine_id is None:
                    body, receive = await buffered(receive)
                    sent = json_object(body) or {}
                    goal_id = sent.get("goal_id")
                    if isinstance(goal_id, str):
                        await asyncio.to_thread(
                            _check_manager_call,
                            self.company_db,
                            "create_routine",
                            goal_id,
                        )
                    _refuse_service_account(sent)
                    scope, receive = _without_default_auto_accept(
                        scope, body, receive, setup=False
                    )
                elif routine_id is not None and (
                    (method in ("PATCH", "DELETE") and action is None)
                    or (method == "POST" and action in _ROUTINE_ACTIONS)
                ):
                    await asyncio.to_thread(
                        _check_routine, self.schedule_db, routine_id
                    )
                    if method == "PATCH":
                        body, receive = await buffered(receive)
                        _refuse_service_account(json_object(body))
            except ApiError as exc:
                refusal = exc
        if refusal is not None:
            scope.setdefault("state", {})["error_id"] = refusal.error_id
            await refusal.response()(scope, receive, send)
            return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# Task folders
# ---------------------------------------------------------------------------


def _check_task_write(db: Any, path: str) -> None:
    """The owner check of a file written at ``path`` when it is in a Task's
    folder (``tasks/<task-id>/``): that Task's own run passes. Any other path,
    or a Task not found, passes, and agno answers."""
    from agno.company.execution import _ExecutorAuthorization
    from agno.company.files import _locate
    from agno.run.authorization import current_authorization

    location = _locate(path)
    if location.area != "tasks" or location.record_id is None or db is None:
        return
    authority = current_authorization()
    if (
        isinstance(authority, _ExecutorAuthorization)
        and authority.task_id == location.record_id
    ):
        return
    task = _record(db, "Task", location.record_id)
    if task is not None:
        require_owner("Task", task.get("user_id"))


def _checked_write(function: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(function)
    def write(self: Any, path: str, *rest: Any, **kwargs: Any) -> Any:
        _check_task_write(self.db, path)
        return function(self, path, *rest, **kwargs)

    return write


def _checked_awrite(function: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(function)
    async def awrite(self: Any, path: str, *rest: Any, **kwargs: Any) -> Any:
        await asyncio.to_thread(_check_task_write, self.db, path)
        return await function(self, path, *rest, **kwargs)

    return awrite


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------


def _moved(what: str) -> RuntimeError:
    return RuntimeError(
        f"Company records could not be held to their owners ({what}). Set "
        "IXORA_COMPANY=false to boot without Company and Ixora Assistant."
    )


def _patch_agno() -> None:
    """Wrap agno's Company write paths, once per process."""
    from agno.company import bootstrap, files, sources
    from agno.company.manager import CompanyManager
    from agno.db.sql import company as sql_company
    from agno.os.routers.company import heartbeat, runs
    from agno.tools import company as company_tools

    if getattr(CompanyManager, _PATCHED, False):
        return

    def lacks(owner: Any, name: str, *arguments: str) -> bool:
        parameters = inspect.signature(getattr(owner, name, lambda: None)).parameters
        return any(argument not in parameters for argument in arguments)

    missing = [
        f"CompanyManager.{name}"
        for name in _CHECKED
        if lacks(CompanyManager, name, _CHECKED[name][1])
        or (
            name in ("create_source", "add_source")
            and lacks(CompanyManager, name, "type", "reference")
        )
    ]
    missing.extend(
        f"CompanyFiles.{name}"
        for name in ("write", "awrite")
        if lacks(files.CompanyFiles, name, "path")
    )
    missing.extend(
        f"agno.db.sql.company.{name}"
        for name in ("_archive_children", "_restore_children")
        if lacks(sql_company, name, "sess", "table", "condition", "parent")
    )
    for module, name in (
        (sources, "is_remote_git"),
        (files, "_locate"),
        (heartbeat, "get_heartbeat_router"),
    ):
        if not callable(getattr(module, name, None)):
            missing.append(f"{module.__name__}.{name}")
    for owner, name, arguments in (
        (runs._TaskStarter, "submit", ("task_id", "caller", "attempt", "value")),
        (runs._TaskStarter, "cancel", ("run_id", "caller")),
        (runs._TaskStarter, "run_task", ("run_id", "app")),
        (bootstrap, "arehydrate_goal", ("db", "goal")),
        (
            company_tools,
            "_adefault_auto_accept",
            ("agent_os", "row", "asked_off", "run_context"),
        ),
    ):
        if not inspect.iscoroutinefunction(getattr(owner, name, None)) or lacks(
            owner, name, *arguments
        ):
            missing.append(f"{getattr(owner, '__name__', owner)}.{name}")
    if missing:
        raise _moved(f"agno no longer has {', '.join(missing)} as expected")
    for name in _CHECKED:
        setattr(CompanyManager, name, _checked(name, getattr(CompanyManager, name)))
    runs._TaskStarter.submit = _checked_submit(runs._TaskStarter.submit)  # type: ignore[method-assign]
    runs._TaskStarter.cancel = _checked_cancel(runs._TaskStarter.cancel)  # type: ignore[method-assign]
    heartbeat.get_heartbeat_router = _checked_heartbeat_router(
        heartbeat.get_heartbeat_router
    )
    bootstrap.arehydrate_goal = _checked_rehydrate(bootstrap.arehydrate_goal)
    company_tools._adefault_auto_accept = _auto_accept_left_off(
        company_tools._adefault_auto_accept
    )
    sql_company._archive_children = _checked_archive_children(
        sql_company._archive_children
    )
    sql_company._restore_children = _checked_restore_children(
        sql_company._restore_children
    )
    files.CompanyFiles.write = _checked_write(files.CompanyFiles.write)  # type: ignore[method-assign]
    files.CompanyFiles.awrite = _checked_awrite(files.CompanyFiles.awrite)  # type: ignore[method-assign]
    setattr(CompanyManager, _PATCHED, True)


def install_company_access(agent_os: Any) -> None:
    """Hold ``agent_os``'s Company records to their owners (see the module
    docs). Stops the boot when that cannot be done."""
    db = getattr(agent_os, "_company_db", None)
    base_app = getattr(agent_os, "base_app", None)
    if not isinstance(db, BaseDb) or isinstance(db, AsyncBaseDb):
        raise _moved("Company's database is not a synchronous agno database")
    if base_app is None:
        raise _moved("AgentOS has no base app to carry the Routine owner check")
    _patch_agno()
    if not any(m.cls is CompanyAccessMiddleware for m in base_app.user_middleware):
        # Innermost: the caller middleware has resolved the principal.
        base_app.user_middleware.append(
            Middleware(CompanyAccessMiddleware, schedule_db=agent_os.db, company_db=db)
        )
