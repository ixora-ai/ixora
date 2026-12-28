"""The main database, with secrets masked out of what agno stores.

agno keeps a run's input, messages, tool calls and results, the session
summary, and every trace span (the OpenInference ``input.value``,
``output.value`` and ``tool.parameters`` attributes) verbatim. Every one of
those writes goes through this database object, whatever the run path (agents,
teams, workflows, the job queue, MCP, A2A) and whatever a stored component's
``db`` names (``app._agent_load``), so the masking lives here.

**What a row is masked with.** Never a principal's values: a member reads their
own rows back (and can take over a session that has no owner, or read a Task
run), so a guess that came back masked would confirm another user's IBM i
password, Basic value or toolkit header. Every write is masked with:

- the credential shapes and password syntax of :func:`skills.secret_scan.redact`;
- the instance's own values of :data:`vault.redact.INSTANCE_MIN_LENGTH` or more
  (environment and vault provider keys, instance secrets, instance toolkit
  headers), which cannot be guessed;
- the ``sensitive: true`` tool values of the run being stored, which its
  caller saw while it ran. A run row and its tool-result rows are masked by
  their ``user_id`` and ``run_id`` (a team or workflow row also by the runs it
  embeds or that handed it their values), whatever ends the run, while the
  process still holds them (:mod:`vault.redact`'s bounds: per person, in
  total, 7 days, not across a restart); a run with no user gets none. A span
  is masked by its ``trace_id``, best effort: ``docs/architecture.md`` lists
  the spans that can still hold a value (the model span that first carries a
  call's argument is stored before the tool runs). A session row embeds no
  run (agno writes runs to their own table), so it gets none.

Logs still mask every value the process knows (:mod:`vault.redact`).

**When.** Runs are masked once they end. A pending, running or paused run is
stored as is: the job queue reads its input back to run it, and a paused run's
tool call runs from its stored arguments once the user confirms it. Its final
save masks it; a terminal write that carries only a status (the job queue's
cancel of a paused run) masks the run it stored. Sessions (state, summary,
metadata) and trace spans are masked on every write.

**Offloaded tool results.** The index row's ``preview`` is masked with the
values of the run that stored it; its identifiers (ids, namespace, path, tool
name) are kept as they are, because agno reads the payload and checks the
owner by them. The payload goes through agno's ``FileSystem``, past this
class: :mod:`filesystems.offload` masks it with the run's values known when it
is stored, and :mod:`filesystems.masking` with the instance's. When the run
ends, the run's payloads and previews are masked again with every value the
run passed (:func:`mask_results`), so a value a later tool call passed is
masked there too. **Learnings** are masked with
:func:`skills.secret_scan.redact` alone.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from agno.db.postgres import PostgresDb
from agno.offload.store import ResultStore
from agno.utils.log import log_warning
from sqlalchemy import select, update

from db import listing
from vault import redact

# Runs whose stored copy agno reads back to carry on (see the module docstring).
_LIVE_STATUSES = frozenset({"PENDING", "RUNNING", "PAUSED"})
# Where a team or workflow run embeds the runs it ran.
_EMBEDDED_RUNS = ("member_responses", "step_executor_runs")


def _live(status: Any) -> bool:
    return str(getattr(status, "value", status)).upper() in _LIVE_STATUSES


def run_user(user_id: str | None) -> str | None:
    """Whose run a sensitive value belongs to: the run's ``user_id``. A run with
    none (an eval, an unowned schedule) masks its values in the logs only,
    except under ``IXORA_AUTH=none``, where every run is the local admin's."""
    if user_id is not None:
        return user_id
    # Imported here: ``auth`` imports ``db``.
    from auth.principals import LOCAL_PRINCIPAL
    from config import settings

    return LOCAL_PRINCIPAL.name if settings.auth.mode == "none" else None


def _masker(
    run_ids: Iterable[str] = (),
    trace_id: str | None = None,
    user: str | None = None,
) -> Callable[[str], str]:
    # Imported here: ``skills`` imports its store, which imports ``db``.
    from skills.secret_scan import redact as scan_redact

    values = redact.stored_values(run_ids, trace_id, user)
    return lambda text: scan_redact(redact.mask(text, values))


def _run_ids(run: dict[str, Any]) -> set[str]:
    """The run's id and those of the runs it embeds."""
    ids = {run["run_id"]} if run.get("run_id") else set()
    for key in _EMBEDDED_RUNS:
        for child in run.get(key) or []:
            if isinstance(child, dict):
                ids |= _run_ids(child)
    return ids


def _finished(
    run: dict[str, Any], user: str | None, run_id: str | None = None
) -> dict[str, Any]:
    """``run`` masked with its own sensitive values: those of ``user``'s run
    (the row's ``user_id``)."""
    user = run_user(user)
    ids = _run_ids(run) | ({run_id} if run_id else set())
    if run.get("parent_run_id") and user is not None:
        # A member or step run: its team or workflow carries its reply.
        redact.adopt(user, run["parent_run_id"], ids)
    return redact.redact_value(run, _masker(ids, user=user))


def _run(run: Any, user: str | None) -> Any:
    data = run if isinstance(run, dict) else run.to_dict()
    return data if _live(data.get("status")) else _finished(data, user)


def _session(session: Any) -> Any:
    text = _masker()
    masked: dict[str, Any] = {
        "session_data": redact.redact_value(session.session_data, text),
        "metadata": redact.redact_value(session.metadata, text),
    }
    # A WorkflowSession has no summary.
    summary = getattr(session, "summary", None)
    if summary is not None:
        masked["summary"] = replace(
            summary,
            summary=text(summary.summary),
            topics=redact.redact_value(summary.topics, text),
        )
    return replace(session, **masked)


def _span(span: Any) -> Any:
    text = _masker(trace_id=span.trace_id)
    return replace(
        span,
        attributes=redact.redact_value(span.attributes, text),
        status_message=redact.redact_value(span.status_message, text),
    )


def _end_traces(spans: Iterable[Any]) -> None:
    """A root span is stored last: its run and the runs inside it are saved."""
    for span in spans:
        if span.parent_span_id is None:
            redact.end_trace(span.trace_id)


def _learning(content: Any) -> Any:
    # Imported here: ``skills`` imports its store, which imports ``db``.
    from skills.secret_scan import redact as scan_redact

    return redact.redact_value(content, scan_redact)


def tool_result_row(row: dict[str, Any]) -> dict[str, Any]:
    """An offloaded result's index row with its preview masked. Only the
    preview: agno finds the payload and checks its owner by the row's
    identifiers, so a value that happens to be part of one must not change
    it."""
    text = _masker({row["run_id"]}, user=run_user(row.get("user_id")))
    return {**row, "preview": text(row["preview"])}


def mask_results(
    db: Any, session_id: str, run_ids: set[str], user_id: str | None
) -> None:
    """Mask the offloaded results of the ended runs ``run_ids`` again, with
    every value those runs passed: a payload is stored with the values known
    when it is stored. Best effort: a failure is logged and the run's own
    save stands."""
    user = run_user(user_id)
    if redact.stored_values(run_ids, user=user) == redact.stored_values():
        return  # The runs passed no value of their own.
    text = _masker(run_ids, user=user)
    try:
        rows = [
            row
            for row in db.get_tool_results_for_session(session_id)
            if row["run_id"] in run_ids
        ]
        # agno's own file system for a stored result, with its quotas.
        store = ResultStore(db=db)
        for row in rows:
            fs = store._fs_for_row(row)
            payload = fs.read(str(row["path"]))
            if payload is not None and (masked := text(payload)) != payload:
                fs.write(str(row["path"]), masked)
            if (preview := text(row["preview"])) != row["preview"]:
                db.upsert_tool_result({**row, "preview": preview})
    except Exception as exc:
        log_warning(f"Could not mask the stored tool results again: {exc}")


class RedactingPostgresDb(PostgresDb):
    """A :class:`PostgresDb` whose writes of run content are masked, and that
    answers a listing's component reads from what it read ahead
    (:mod:`db.listing`)."""

    def get_component(
        self,
        component_id: str,
        component_type: Any = None,
        user_id: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        def read() -> dict[str, Any] | None:
            return super(RedactingPostgresDb, self).get_component(
                component_id, component_type, user_id, include_deleted
            )

        ahead = listing.current()
        if (
            ahead is None
            or component_id not in ahead.ids
            or component_type is not None
            or include_deleted
        ):
            return read()
        if user_id is None:
            return ahead.component(component_id)
        # Who may see it is agno's rule, so agno's query decides it.
        return ahead.once(("visible", component_id, user_id), read)

    def get_config(
        self,
        component_id: str,
        version: int | None = None,
        label: str | None = None,
        include_deleted: bool = False,
    ) -> dict[str, Any] | None:
        ahead = listing.current()
        if (
            ahead is not None
            and component_id in ahead.ids
            and label is None
            and not include_deleted
        ):
            row = ahead.configs.get(component_id)
            if version is None or (row is not None and row["version"] == version):
                return ahead.config(component_id)
        return super().get_config(component_id, version, label, include_deleted)

    def upsert_session(self, session: Any, *args: Any, **kwargs: Any) -> Any:
        return super().upsert_session(_session(session), *args, **kwargs)

    def upsert_sessions(self, sessions: Any, *args: Any, **kwargs: Any) -> Any:
        return super().upsert_sessions([_session(s) for s in sessions], *args, **kwargs)

    def insert_session_if_absent(self, session: Any) -> Any:
        return super().insert_session_if_absent(_session(session))

    def upsert_run(
        self,
        run: Any,
        session_id: str,
        user_id: str | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        data = _run(run, user_id)
        self._refuse_another_owner(data["run_id"], user_id)
        super().upsert_run(data, session_id, user_id, *args, **kwargs)
        if not _live(data.get("status")):
            mask_results(self, session_id, _run_ids(data), user_id)

    def _refuse_another_owner(self, run_id: str, user_id: str | None) -> None:
        """agno stores a run on its ``run_id`` alone, replacing the row's
        ``user_id`` and content: refuse a save onto another user's row."""
        table = self._get_table(table_type="runs")
        if table is None:
            return
        with self.Session() as sess:
            stored = sess.execute(
                select(table.c.user_id).where(table.c.run_id == run_id)
            ).first()
        if stored is not None and stored.user_id != user_id:
            raise PermissionError(f"Run {run_id} belongs to another user: not saved")

    def append_run_to_session_if_absent(
        self,
        session_id: str,
        run_dict: dict[str, Any],
        user_id: str | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        data = _run(run_dict, user_id)
        outcome = super().append_run_to_session_if_absent(
            session_id, data, user_id, *args, **kwargs
        )
        if not _live(data.get("status")):
            mask_results(self, session_id, _run_ids(data), user_id)
        return outcome

    def update_run_in_session(
        self,
        session_id: str,
        run_id: str,
        fields: dict[str, Any],
        expected_attempt: int | None = None,
        user_id: str | None = None,
        content_if_absent: str | None = None,
        session_data: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        if not _live(fields.get("status")):
            fields = _finished(fields, user_id, run_id)
        if content_if_absent is not None:
            content_if_absent = _masker({run_id}, user=run_user(user_id))(
                content_if_absent
            )
        outcome = super().update_run_in_session(
            session_id,
            run_id,
            fields,
            expected_attempt=expected_attempt,
            user_id=user_id,
            content_if_absent=content_if_absent,
            session_data=redact.redact_value(session_data, _masker()),
            **kwargs,
        )
        if fields.get("status") is not None and not _live(fields["status"]):
            stored_user, stored_ids = self._mask_stored_run(run_id)
            # The patch may name no user and none of the runs it embeds: the
            # stored run does.
            mask_results(
                self,
                session_id,
                _run_ids(fields) | stored_ids | {run_id},
                user_id if user_id is not None else stored_user,
            )
        return outcome

    def _mask_stored_run(self, run_id: str) -> tuple[str | None, set[str]]:
        """A terminal patch can carry only its status (the job queue's cancel
        of a paused run, a cancel or error transition): mask what the run
        stored while it was live, with its own values. Returns the stored
        run's ``user_id`` and the ids of the runs it embeds."""
        table = self._get_table(table_type="runs")
        if table is None:
            return None, set()
        with self.Session() as sess, sess.begin():
            stored = sess.execute(
                select(table.c.run_data, table.c.user_id)
                .where(table.c.run_id == run_id)
                .with_for_update()
            ).first()
            if stored is None or stored.run_data is None:
                return None, set()
            found = stored.user_id, _run_ids(stored.run_data)
            if _live(stored.run_data.get("status")):
                return found
            masked = _finished(dict(stored.run_data), stored.user_id)
            if masked != stored.run_data:
                sess.execute(
                    update(table)
                    .where(table.c.run_id == run_id)
                    .values(run_data=masked)
                )
        return found

    def upsert_tool_result(self, row: dict[str, Any]) -> None:
        super().upsert_tool_result(tool_result_row(row))

    def create_span(self, span: Any) -> None:
        super().create_span(_span(span))
        _end_traces([span])

    def create_spans(self, spans: Any) -> None:
        super().create_spans([_span(s) for s in spans])
        _end_traces(spans)

    def upsert_learning(
        self,
        id: str,
        learning_type: str,
        content: dict[str, Any],
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().upsert_learning(id, learning_type, _learning(content), *args, **kwargs)

    def update_learning(
        self, id: str, content: dict[str, Any], *args: Any, **kwargs: Any
    ) -> bool:
        return super().update_learning(id, _learning(content), *args, **kwargs)
