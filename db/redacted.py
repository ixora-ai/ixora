"""The main database, with secrets masked out of what agno stores.

agno keeps a run's input, messages, tool calls and results, the session
summary, and every trace span (the OpenInference ``input.value``,
``output.value`` and ``tool.parameters`` attributes) verbatim. Every one of
those writes goes through this database object, whatever the run path (agents,
teams, workflows, the job queue, MCP, A2A) and whatever a stored component's
``db`` names (``app._agent_load``), so the masking lives here: the write
methods run :func:`vault.redact.redact_value` over what they store.

- **Runs** are masked once they end. A pending, running or paused run is stored
  as is: the job queue reads its input back to run it, and a paused run's tool
  call runs from its stored arguments once the user confirms it. Its final save
  masks it.
- **Sessions** (state, summary, metadata) and **trace spans** are masked on
  every write, and so is the index row of an offloaded **tool result** (its
  preview). The offloaded payload itself, like every agno filesystem write,
  goes through the database engine directly and is never masked: Ixora
  refuses ``offload_tool_results`` and ``filesystem`` on stored agents and
  teams (:data:`runtime.agents.REFUSED_CONFIG_KEYS`).
- **Learnings** (entity memory, user memory and profile, decision logs, and
  ``POST /learnings``) are shared across users, so they are masked with
  :func:`skills.secret_scan.redact` (credential shapes and password syntax)
  instead: masking the vault's values there would tell a member which of their
  guesses is another user's secret.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from agno.db.postgres import PostgresDb

from vault.redact import redact, redact_value

# Runs whose stored copy agno reads back to carry on (see the module docstring).
_LIVE_STATUSES = frozenset({"PENDING", "RUNNING", "PAUSED"})


def _live(status: Any) -> bool:
    return str(getattr(status, "value", status)).upper() in _LIVE_STATUSES


def _run(run: Any) -> Any:
    data = run if isinstance(run, dict) else run.to_dict()
    return data if _live(data.get("status")) else redact_value(data)


def _session(session: Any) -> Any:
    masked: dict[str, Any] = {
        "session_data": redact_value(session.session_data),
        "metadata": redact_value(session.metadata),
    }
    # A WorkflowSession has no summary.
    summary = getattr(session, "summary", None)
    if summary is not None:
        masked["summary"] = replace(
            summary,
            summary=redact(summary.summary),
            topics=redact_value(summary.topics),
        )
    return replace(session, **masked)


def _span(span: Any) -> Any:
    return replace(
        span,
        attributes=redact_value(span.attributes),
        status_message=redact_value(span.status_message),
    )


def _learning(content: Any) -> Any:
    # Imported here: ``skills`` imports its store, which imports ``db``.
    from skills.secret_scan import redact as scan_redact

    return redact_value(content, scan_redact)


class RedactingPostgresDb(PostgresDb):
    """A :class:`PostgresDb` whose writes of run content are masked."""

    def upsert_session(self, session: Any, *args: Any, **kwargs: Any) -> Any:
        return super().upsert_session(_session(session), *args, **kwargs)

    def upsert_sessions(self, sessions: Any, *args: Any, **kwargs: Any) -> Any:
        return super().upsert_sessions([_session(s) for s in sessions], *args, **kwargs)

    def insert_session_if_absent(self, session: Any) -> Any:
        return super().insert_session_if_absent(_session(session))

    def upsert_run(self, run: Any, *args: Any, **kwargs: Any) -> None:
        super().upsert_run(_run(run), *args, **kwargs)

    def append_run_to_session_if_absent(
        self, session_id: str, run_dict: dict[str, Any], *args: Any, **kwargs: Any
    ) -> Any:
        return super().append_run_to_session_if_absent(
            session_id, _run(run_dict), *args, **kwargs
        )

    def update_run_in_session(
        self,
        session_id: str,
        run_id: str,
        fields: dict[str, Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        if not _live(fields.get("status")):
            fields = redact_value(fields)
        return super().update_run_in_session(
            session_id, run_id, fields, *args, **kwargs
        )

    def upsert_tool_result(self, row: dict[str, Any]) -> None:
        super().upsert_tool_result(redact_value(row))

    def create_span(self, span: Any) -> None:
        super().create_span(_span(span))

    def create_spans(self, spans: Any) -> None:
        super().create_spans([_span(s) for s in spans])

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
