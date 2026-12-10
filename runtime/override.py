"""Run a manifest agent's source on another connection, for one run.

A person who runs an agent whose manifest sets ``allow_override: true`` may
name another connection of a source's type for that run: the form field
``connections`` of ``POST /agents/{id}/runs``, a JSON object from source name
to connection name (``ixora agents run <agent> '…' --connection
shop=my_shop``). Each name resolves for the caller as a manifest source's
``connection:`` does for its applier: their personal connection, else the
instance one (:meth:`connections.service.ConnectionsService.resolve`).

**The request.** The run guard (:mod:`runtime.guard`) checks the field before
the run starts (:func:`route_for`) and publishes the result as a
:class:`RunRoute` in :data:`run_route`, next to :data:`runtime.models.
run_model`. The route is never read from the run form's ``dependencies``,
``session_state`` or ``metadata``, which a caller can write. Only a signed-in
person may override (not a service account, a schedule or a chat interface);
a team or workflow run, a continue and a background run take no override; an
agent that uses a personal toolkit takes none, because the caller's data would
reach a host only the toolkit's owner approved. Any source can be overridden: an ``ibmi``
source's calls resolve to the override connection (:mod:`runtime.resolve`),
and a Toolbox source's run on an ``override`` process
(:meth:`sources.service.SourcesService.agent_key`).

**The pin.** Every manifest agent gets :func:`pre_hook` at load
(``app._agent_load``). agno runs pre-hooks at the start of every new run, on
every surface (REST, Slack, background, a run started inside the process),
before it connects the agent's tools. The hook refuses a run whose sources
cannot run (:func:`runtime.guard.connection_refusal`), and when the route is
for this agent it writes the ``ixora.run_overrides`` row and marks the run's
metadata (:data:`OVERRIDE_MARKER`), which agno stores with the run. agno logs
and swallows any other exception a pre-hook raises, so every refusal and every
failure of the hook is an ``InputCheckError``, and the run ends before its
first tool call.

From then on the row is the truth for the run: an IBM i tool call and a
Toolbox call (:func:`toolbox.runtime.pin_refusal`) read it by run id
(:func:`run_overrides`, cached per run), not the context variable, so
a run continued after an approval pause runs on the connections it paused on,
whoever approves it. A call of a run that carries the marker and has no row,
or whose context variable holds overrides while no row exists, is refused
(:class:`OverrideConnectionGone`); it never falls back to the agent's own
connections. A call's access is the narrower of the source's stored access
and the override connection's (:mod:`runtime.resolve`).

A row is deleted with its caller and with the agent (:func:`forget_agent`),
never by age: a paused run can be continued at any later time.
"""

from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.errors import ApiError
from auth.principals import Principal
from db.engine import get_engine
from db.tables import run_overrides as run_overrides_table

logger = logging.getLogger(__name__)

# The key a run's metadata carries when the run overrides a source. agno
# stores the run context's metadata with the run, and a continue restores it
# from the paused run because it is one of agno's reserved run metadata keys
# (:func:`_reserve_marker`).
OVERRIDE_MARKER = "ixora_override"
# How many runs' rows (or their absence) :func:`run_overrides` keeps.
CACHE_SIZE = 4096
# The form field of an agent run.
FIELD = "connections"


@dataclass(frozen=True)
class RunRoute:
    """The connections one run takes in place of its agent's: source name to
    connection id, and the person who asked."""

    agent_id: str
    overrides: Mapping[str, UUID]
    caller: Principal


# The route the run guard checked for this request (None: no override).
run_route: ContextVar[RunRoute | None] = ContextVar("run_route", default=None)


class OverrideConnectionGone(Exception):
    """A run started with an override has no record of the connections it
    runs on, or one of them was removed."""

    def __init__(self, agent_id: str, run_id: str | None) -> None:
        self.agent_id = agent_id
        super().__init__(
            f"Run {run_id} of agent {agent_id} was started on other connections "
            "than the agent's, and one of them is gone or the run has no record "
            "of them (override_connection_gone). Start the run again."
        )


# ---------------------------------------------------------------------------
# The row
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    agent_id: str
    overrides: dict[str, UUID]


class _Cache:
    """A bounded LRU of run id to its row, or ``None`` for a run without one.
    The pre-hook writes a run's row before the run's first tool call, so an
    absence read by a call stays true for that run."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._rows: OrderedDict[str, _Row | None] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, run_id: str) -> tuple[bool, _Row | None]:
        with self._lock:
            if run_id not in self._rows:
                return False, None
            self._rows.move_to_end(run_id)
            return True, self._rows[run_id]

    def put(self, run_id: str, row: _Row | None) -> None:
        with self._lock:
            self._rows[run_id] = row
            self._rows.move_to_end(run_id)
            while len(self._rows) > self._size:
                self._rows.popitem(last=False)

    def drop(self, run_ids: set[str] | None = None) -> None:
        with self._lock:
            if run_ids is None:
                self._rows.clear()
            for run_id in run_ids or ():
                self._rows.pop(run_id, None)

    def __len__(self) -> int:
        return len(self._rows)


_cache = _Cache(CACHE_SIZE)


def _read(run_id: str) -> _Row | None:
    found, row = _cache.get(run_id)
    if found:
        return row
    with get_engine().connect() as db:
        stored = db.execute(
            select(
                run_overrides_table.c.agent_id, run_overrides_table.c.overrides
            ).where(run_overrides_table.c.run_id == run_id)
        ).first()
    row = (
        None
        if stored is None
        else _Row(
            stored.agent_id,
            {str(k): UUID(str(v)) for k, v in (stored.overrides or {}).items()},
        )
    )
    _cache.put(run_id, row)
    return row


def stored_overrides(run_id: str) -> dict[str, UUID] | None:
    """The connections run ``run_id`` overrides, from its row, or None."""
    row = _read(run_id)
    return None if row is None else dict(row.overrides)


def record(run_id: str, route: RunRoute) -> None:
    """Write run ``run_id``'s row (once: a second write of the same run keeps
    the first)."""
    overrides = {name: str(cid) for name, cid in route.overrides.items()}
    with get_engine().begin() as db:
        db.execute(
            insert(run_overrides_table)
            .values(
                run_id=run_id,
                agent_id=route.agent_id,
                overrides=overrides,
                caller_id=route.caller.id,
            )
            .on_conflict_do_nothing(index_elements=["run_id"])
        )
    _cache.drop({run_id})


def run_overrides(
    agent_id: str, run_id: str | None, *, marked: bool
) -> dict[str, UUID] | None:
    """The connections an IBM i call of ``agent_id``'s run ``run_id`` takes
    in place of the agent's, or None for none.

    Raises :class:`OverrideConnectionGone` for a run that carries the
    override marker (``marked``) or whose request route holds overrides for
    this agent, and has no row."""
    row = None if not run_id else _read(run_id)
    if row is not None and row.agent_id == agent_id:
        return dict(row.overrides)
    route = run_route.get()
    if marked or (route is not None and route.agent_id == agent_id and route.overrides):
        raise OverrideConnectionGone(agent_id, run_id)
    return None


def forget_agent(agent_id: str) -> None:
    """Delete a deleted agent's rows."""
    with get_engine().begin() as db:
        gone = db.execute(
            delete(run_overrides_table)
            .where(run_overrides_table.c.agent_id == agent_id)
            .returning(run_overrides_table.c.run_id)
        ).scalars()
        _cache.drop(set(gone))


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


def _people_only() -> ApiError:
    return ApiError(
        403,
        "override_people_only",
        "Only a signed-in person can run an agent on other connections: not a "
        "service account, a schedule or a chat interface.",
    )


def not_supported(what: str) -> ApiError:
    """400 ``override_not_supported``."""
    return ApiError(400, "override_not_supported", what)


def parse(raw: str) -> dict[str, str]:
    """The ``connections`` field: a JSON object from source name to connection
    name. 400 ``invalid_request`` otherwise."""
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and k and v for k, v in value.items()
    ):
        raise ApiError(
            400,
            "invalid_request",
            "connections must be a JSON object from source name to connection "
            'name, for example {"shop": "my_shop"}.',
        )
    return value


def route_for(
    principal: Principal | None,
    agent_id: str,
    config: Mapping[str, Any] | None,
    requested: Mapping[str, str],
) -> RunRoute:
    """Check an agent run's ``connections`` for ``principal`` against
    ``config``, the stored version the run loads (None: not a stored agent),
    and return its route. Raises the refusal as an :class:`ApiError`."""
    from connections.service import get_connections_service
    from runtime.agents import is_manifest_managed, personal_toolkits

    if principal is None or principal.via is not None:
        raise _people_only()
    manifest = isinstance(config, Mapping) and is_manifest_managed(
        config.get("metadata")
    )
    dependencies = (config or {}).get("dependencies") if manifest else None
    deps = dependencies if isinstance(dependencies, Mapping) else {}
    if deps.get("allow_override") is not True:
        raise ApiError(
            403,
            "override_not_allowed",
            f"Agent {agent_id} does not allow its connections to be overridden "
            "(its manifest does not set allow_override: true).",
            agent=agent_id,
        )
    toolkits = personal_toolkits(deps)
    if toolkits:
        raise ApiError(
            409,
            "override_personal_toolkit",
            f"Agent {agent_id} uses the personal toolkit {toolkits[0]}, so its "
            "connections cannot be overridden: your data would reach a host only "
            "the toolkit's owner approved.",
            agent=agent_id,
        )
    sources = deps.get("sources")
    sources = sources if isinstance(sources, Mapping) else {}
    service = get_connections_service()
    chosen: dict[str, UUID] = {}
    for source, name in requested.items():
        entry = sources.get(source)
        if not isinstance(entry, Mapping):
            raise ApiError(
                400,
                "override_unknown_source",
                f"Agent {agent_id} has no source {source!r}. Its sources: "
                f"{', '.join(sorted(sources)) or 'none'}.",
                agent=agent_id,
            )
        try:
            connection = service.resolve(principal, name)
        except ApiError as exc:
            if exc.error_id != "source_connection_not_found":
                raise
            raise ApiError(
                404,
                "connection_not_found",
                f"No connection named {name!r} that you may name: neither a "
                "personal connection of yours nor an instance connection.",
            ) from None
        source_type = str(entry.get("type") or "")
        if connection.type != source_type:
            raise ApiError(
                400,
                "override_type_mismatch",
                f"Source {source} of agent {agent_id} is a {source_type} source "
                f"and connection {name} is a {connection.type} connection.",
                agent=agent_id,
            )
        if connection.scope != "instance" and connection.owner_disabled:
            raise ApiError(
                409,
                "connection_owner_disabled",
                f"Connection {name} belongs to {connection.owner}, who is disabled.",
                agent=agent_id,
            )
        chosen[source] = connection.id
    return RunRoute(agent_id, chosen, principal)


def continue_refusal(
    agent_id: str, run_id: str, run_metadata: Any, principal: Principal | None
) -> tuple[ApiError | None, RunRoute | None]:
    """A continue of run ``run_id``: refused with 409
    ``override_connection_gone`` when the run carries the marker and has no
    row, or a connection its row names was removed, and with 409
    ``connection_owner_disabled`` when one's owner is disabled. Otherwise the
    route the run paused on (None for a run that overrides nothing)."""
    from connections.service import get_connections_service

    marked = isinstance(run_metadata, Mapping) and bool(
        run_metadata.get(OVERRIDE_MARKER)
    )
    row = _read(run_id)
    if row is None or row.agent_id != agent_id:
        if marked:
            gone = OverrideConnectionGone(agent_id, run_id)
            return _gone(gone, agent_id), None
        return None, None
    found = get_connections_service().by_ids(row.overrides.values())
    for connection_id in row.overrides.values():
        connection = found.get(connection_id)
        if connection is None:
            return _gone(OverrideConnectionGone(agent_id, run_id), agent_id), None
        if connection.scope != "instance" and connection.owner_disabled:
            return (
                ApiError(
                    409,
                    "connection_owner_disabled",
                    f"Run {run_id} of agent {agent_id} runs on connection "
                    f"{connection.name}, which belongs to {connection.owner}, "
                    "who is disabled.",
                    agent=agent_id,
                ),
                None,
            )
    if principal is None:
        return None, None
    return None, RunRoute(agent_id, dict(row.overrides), principal)


def _gone(exc: OverrideConnectionGone, agent_id: str) -> ApiError:
    return ApiError(409, "override_connection_gone", str(exc), agent=agent_id)


# ---------------------------------------------------------------------------
# The pre-hook
# ---------------------------------------------------------------------------


def pre_hook(agent_id: str, config: Mapping[str, Any]) -> Callable[..., None]:
    """The hook a manifest agent ``agent_id`` loaded from ``config`` runs at
    the start of every new run (module docs). A plain function: agno's sync
    ``run()`` skips a coroutine hook."""
    stored = {
        "metadata": config.get("metadata"),
        "dependencies": config.get("dependencies"),
    }

    def ixora_run_check(run_context: Any = None, agent: Any = None) -> None:
        from agno.exceptions import InputCheckError

        from runtime.guard import connection_refusal
        from toolbox.runtime import lease_for_run

        try:
            refusal = connection_refusal(agent_id, stored)
        except Exception as exc:  # noqa: BLE001 — agno swallows anything else
            logger.exception("override: the connection check of %s failed", agent_id)
            raise InputCheckError(
                f"Agent {agent_id} could not check its connections: {exc}"
            ) from exc
        if refusal is not None:
            raise InputCheckError(refusal.detail)
        route = run_route.get()
        if route is not None and route.agent_id == agent_id and route.overrides:
            _record_route(agent_id, route, run_context)
        # Last: a refusal above leaves no lease to release.
        lease_for_run(agent, agent_id, stored, run_context)

    return ixora_run_check


def _record_route(agent_id: str, route: RunRoute, run_context: Any) -> None:
    """Write run ``run_context``'s override row and mark the run (module
    docs); raises ``InputCheckError`` when it cannot."""
    from agno.exceptions import InputCheckError

    run_id = getattr(run_context, "run_id", None)
    if not run_id:
        raise InputCheckError(
            f"Agent {agent_id}: this run has no id, so its connections "
            "could not be recorded."
        )
    try:
        record(str(run_id), route)
        metadata = getattr(run_context, "metadata", None)
        if isinstance(metadata, dict):
            metadata[OVERRIDE_MARKER] = True
        else:
            run_context.metadata = {OVERRIDE_MARKER: True}
    except Exception as exc:  # noqa: BLE001 — agno swallows anything else
        logger.exception("override: could not record run %s", run_id)
        raise InputCheckError(
            f"Agent {agent_id}: the connections of this run could not be "
            "recorded, so it does not start."
        ) from exc


def _reserve_marker() -> None:
    """Make :data:`OVERRIDE_MARKER` one of agno's reserved run metadata keys:
    agno then restores it from the paused run when the run is continued
    (a continue rebuilds the run's metadata from the agent's, and keeps only
    the reserved keys of the stored run), and strips it from a stored
    component's metadata. Stops the boot if agno no longer restores it."""
    import agno.db.schemas.scheduler as scheduler

    keys = getattr(scheduler, "RESERVED_RUN_METADATA_KEYS", None)
    if not isinstance(keys, frozenset):
        raise RuntimeError(
            "agno.db.schemas.scheduler.RESERVED_RUN_METADATA_KEYS is gone: a "
            "continued run would lose its override marker (runtime.override)"
        )
    scheduler.RESERVED_RUN_METADATA_KEYS = keys | {OVERRIDE_MARKER}
    restored = scheduler.restore_reserved_run_metadata({}, {OVERRIDE_MARKER: True})
    if not isinstance(restored, dict) or restored.get(OVERRIDE_MARKER) is not True:
        raise RuntimeError(
            "agno no longer restores reserved run metadata on a continue: a "
            "continued run would lose its override marker (runtime.override)"
        )


_reserve_marker()


def check_hooks_blocking(agent_os: Any) -> None:
    """Stop the boot when AgentOS runs hooks in the background: agno would
    then run the pre-hook after the run, and an override or a refusal would
    come too late."""
    if getattr(agent_os, "run_hooks_in_background", False):
        raise RuntimeError(
            "AgentOS run_hooks_in_background is on: the pre-hook that pins a "
            "run's connections must run before the run (runtime.override)."
        )
