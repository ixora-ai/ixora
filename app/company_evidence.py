"""An agent's own tool results count as Company evidence.

agno accepts evidence for a Finding or a Routine's Task proposal only from
documents read from a Goal's Sources (``read_goal_source``), and its Source
readers cover Slack, GitHub, git, markdown and websites. An Ixora agent learns
what it reports from its database: the SQL tools it called in the run. This
module turns those tool results into evidence, and patches agno so that a
Finding citing them is stored.

Evidence item: ``{"source_id": "agent:<agent_id>/<tool>", "link":
"ixora://runs/<run_id>/tools/<tool_call_id>", "content_hash": <sha256>}``.

Rules, the same as agno's for Source reads:

- Only tool results of the current run count: never one from history and
  never a failed call. The server hashes the result; the model only names the
  tools.
- An agent cites only its own results: the patched insert refuses an
  ``agent:`` item whose agent is not the Finding's ``agent_id``.
- One Finding cites either agent results or Source documents, never both.

The patch replaces ``agno.db.sql.findings.insert_finding`` (both database
classes import it at call time). For evidence with no ``agent:`` item it
calls agno's own function unchanged. Remove it once agno accepts evidence
that is not a Source document.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

AGENT_PREFIX = "agent:"

# Company tools never count as evidence: they report on the company, not the database.
_COMPANY_TOOLS = frozenset(
    {
        "list_company_goals",
        "get_company_goal",
        "list_company_projects",
        "list_company_tasks",
        "propose_company_project",
        "propose_company_task",
        "list_goal_findings",
        "report_finding",
    }
)


def _text(content: Any) -> str:
    # An empty result is evidence too: "no stuck orders" is a finding.
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return json.dumps(content, sort_keys=True, default=str)


def agent_evidence(
    run_context: Any, agent_id: str | None, tool_names: list[str] | None
) -> list[dict[str, Any]]:
    """Evidence for the latest successful call of each named tool in this run.

    A named tool with no successful result in this run, or a Company tool, is
    left out: a refused tool call fails the whole Routine run in agno, so one
    wrong name must not undo a run whose other evidence is real. Raises
    ``ValueError`` when no named tool has a result.
    """
    if not agent_id:
        raise ValueError("Only an agent's run can cite its tool results")
    names = list(dict.fromkeys(tool_names or []))
    if not names:
        raise ValueError("Name the tools whose results support this, in evidence_tools")
    run_id = getattr(run_context, "run_id", None)
    latest: dict[str, Any] = {}
    for message in getattr(run_context, "messages", None) or []:
        if (
            message.role == "tool"
            and not message.from_history
            and not message.tool_call_error
            and message.tool_name in names
            and message.tool_name not in _COMPANY_TOOLS
        ):
            latest[message.tool_name] = message
    names = [name for name in names if name in latest]
    if not names:
        raise ValueError(
            "None of evidence_tools has a successful result in this run. "
            "Call your own tools first, then cite them"
        )
    return [
        {
            "source_id": f"{AGENT_PREFIX}{agent_id}/{name}",
            "link": f"ixora://runs/{run_id}/tools/{latest[name].tool_call_id}",
            "content_hash": hashlib.sha256(
                _text(latest[name].content).encode()
            ).hexdigest(),
        }
        for name in names
    ]


def is_agent_evidence(item: Any) -> bool:
    return isinstance(item, dict) and str(item.get("source_id", "")).startswith(
        AGENT_PREFIX
    )


def _install() -> None:
    import agno.db.sql.findings as findings

    original = findings.insert_finding
    if getattr(original, "_ixora_agent_evidence", False):
        return

    def insert_finding(
        session: Any, goals: Any, table: Any, sources: Any, data: Any
    ) -> Any:
        evidence = data.get("evidence") or []
        cited = [item for item in evidence if is_agent_evidence(item)]
        if not cited:
            return original(session, goals, table, sources, data)
        if len(cited) != len(evidence):
            raise ValueError(
                "A Finding cites either agent tool results or Source documents, not both"
            )
        owner = data.get("agent_id")
        if not owner or any(
            not item["source_id"].startswith(f"{AGENT_PREFIX}{owner}/")
            for item in cited
        ):
            raise ValueError("An agent cites only its own tool results")
        # agno's insert checks each source_id against the Goal's Source rows,
        # which agent results have none of.
        return _insert_with_agent_evidence(session, goals, table, data)

    insert_finding._ixora_agent_evidence = True  # type: ignore[attr-defined]
    findings.insert_finding = insert_finding


def _insert_with_agent_evidence(session: Any, goals: Any, table: Any, data: Any) -> Any:
    """agno's insert, minus its Source-row check, for agent evidence.

    agno's ``insert_finding`` locks the Goal, returns an existing Finding with
    the same key, enforces three new Findings per Routine run or agent run,
    then checks evidence against Source rows and inserts. Everything but the
    Source check is reproduced here from agno 3.3.4.
    """
    from sqlalchemy import func, select

    from agno.db.schemas.goals import GoalUnavailable
    from agno.db.sql.company import lock_goal

    goal_id, key = data.get("goal_id"), data.get("key")
    postgres = session.get_bind().dialect.name == "postgresql"
    if goal_id is not None:
        if goals is None:
            raise GoalUnavailable("Goal is missing or archived")
        lock_goal(session, goals, goal_id)
    elif postgres and key is not None:
        session.execute(
            select(func.pg_advisory_xact_lock(func.hashtext("company-finding:" + key)))
        )
    elif not postgres:
        session.execute(table.update().where(False).values(id=table.c.id))

    if key is not None:
        query = select(table).where(table.c.goal_id == goal_id, table.c.key == key)
        existing = session.execute(query).mappings().first()
        if existing:
            return dict(existing), False

    schedule_run_id, run_id = data.get("schedule_run_id"), data.get("run_id")
    if schedule_run_id is not None:
        scope = (table.c.goal_id == goal_id) & (
            table.c.schedule_run_id == schedule_run_id
        )
    elif run_id is not None:
        if postgres:
            session.execute(
                select(func.pg_advisory_xact_lock(func.hashtext("finding:" + run_id)))
            )
        scope = table.c.schedule_run_id.is_(None) & (table.c.run_id == run_id)
    else:
        scope = None
    if (
        scope is not None
        and session.scalar(select(func.count()).select_from(table).where(scope)) >= 3
    ):
        return None, False

    data = {
        k: v
        for k, v in data.items()
        if k not in ("delivery", "acknowledged_at", "acknowledged_by")
    }
    row = (
        session.execute(table.insert().values(**data).returning(table)).mappings().one()
    )
    return dict(row), True


_install()
