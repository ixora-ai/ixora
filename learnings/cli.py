"""Inspect, search, export, and delete agent learnings from Agno LearningMachines."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

load_dotenv()

console = Console()
err = Console(stderr=True)

# ---------------------------------------------------------------------------
# Known learning types (for help text only — not enforced)
# ---------------------------------------------------------------------------

LEARNING_TYPES = [
    "entity_memory",
    "decision_log",
    "session_context",
    "user_memory",
    "ibmi_system_profile",
]


# ---------------------------------------------------------------------------
# Data access — fresh objects per call so --db-url override works.
# We intentionally avoid the module-level ibmi_knowledge singleton
# because its PgVector bakes in db_url at construction time.
# ---------------------------------------------------------------------------


def _db():  # type: ignore[no-untyped-def]
    from agno.db.postgres import PostgresDb

    from db.url import db_url

    return PostgresDb(id="agentos-db", db_url=db_url)


def _vector_db():  # type: ignore[no-untyped-def]
    from agno.vectordb.pgvector import PgVector, SearchType

    from agents.base import get_embedder
    from db.url import db_url

    return PgVector(
        db_url=db_url,
        table_name="ibmi_learned_knowledge",
        search_type=SearchType.hybrid,
        embedder=get_embedder(),
    )


def _knowledge():  # type: ignore[no-untyped-def]
    from agno.knowledge import Knowledge

    return Knowledge(
        name="IBM i Learned Knowledge",
        vector_db=_vector_db(),
        max_results=10,
        contents_db=_db(),
    )


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


def list_knowledge(
    namespace: str | None = None, limit: int = 20
) -> list[dict[str, Any]]:
    """List knowledge entries via raw SQL (no embedding needed)."""
    from sqlalchemy import select

    vdb = _vector_db()
    with vdb.Session() as sess:
        stmt = select(
            vdb.table.c.id,
            vdb.table.c.name,
            vdb.table.c.meta_data,
            vdb.table.c.content,
            vdb.table.c.created_at,
            vdb.table.c.updated_at,
        ).order_by(vdb.table.c.created_at.desc())
        if namespace:
            stmt = stmt.where(vdb.table.c.meta_data.contains({"namespace": namespace}))
        stmt = stmt.limit(limit)
        return [dict(r._mapping) for r in sess.execute(stmt).fetchall()]


def search_knowledge(query: str, limit: int = 10, namespace: str | None = None):  # type: ignore[no-untyped-def]
    """Semantic/hybrid search via Knowledge.search()."""
    filters = {"namespace": namespace} if namespace else None
    return _knowledge().search(query=query, max_results=limit, filters=filters)


def list_structured(
    learning_type: str | None = None,
    namespace: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """List structured learnings via PostgresDb."""
    return _db().get_learnings(
        learning_type=learning_type, namespace=namespace, limit=limit
    )


def get_system_profile() -> dict[str, Any] | None:
    """Load the IBM i system profile."""
    return _db().get_learning(learning_type="ibmi_system_profile")


def knowledge_stats() -> dict[str, int]:
    """Count knowledge rows per namespace."""
    from sqlalchemy import func as F
    from sqlalchemy import select

    vdb = _vector_db()
    with vdb.Session() as sess:
        ns_col = vdb.table.c.meta_data["namespace"].astext.label("ns")
        stmt = (
            select(ns_col, F.count().label("n"))
            .group_by(ns_col)
            .order_by(F.count().desc())
        )
        return {r.ns or "(none)": r.n for r in sess.execute(stmt).fetchall()}


def structured_stats() -> dict[str, int]:
    """Count structured learnings per type."""
    rows = _db().get_learnings()
    counts: dict[str, int] = {}
    for r in rows:
        t = r.get("learning_type", "(unknown)")
        counts[t] = counts.get(t, 0) + 1
    return counts


# ---------------------------------------------------------------------------
# Delete operations
# ---------------------------------------------------------------------------


def delete_knowledge_by_id(row_id: str) -> bool:
    return _vector_db().delete_by_id(row_id)


def delete_knowledge_by_namespace(namespace: str) -> bool:
    return _vector_db().delete_by_metadata({"namespace": namespace})


def delete_all_knowledge() -> bool:
    return _vector_db().delete()


def delete_structured_by_id(learning_id: str) -> bool:
    return _db().delete_learning(learning_id)


# ---------------------------------------------------------------------------
# Formatters
# ---------------------------------------------------------------------------


def _trunc(s: str, n: int = 80) -> str:
    return s[:n] + "\u2026" if len(s) > n else s


def _ts(val: Any) -> str:
    """Format a timestamp (epoch seconds, epoch millis, or datetime)."""
    if val is None:
        return "-"
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M")
    if isinstance(val, (int, float)):
        epoch = val / 1000 if val > 1e12 else val
        return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
    return str(val)


def _content_preview(content: Any) -> str:
    """Extract a readable preview from JSONB content."""
    if isinstance(content, str):
        try:
            data = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            return _trunc(content)
    elif isinstance(content, dict):
        data = content
    else:
        return _trunc(str(content))

    for key in ("title", "learning", "summary", "content", "description"):
        if key in data and isinstance(data[key], str):
            return _trunc(data[key])
    for v in data.values():
        if isinstance(v, str) and len(v) > 10:
            return _trunc(v)
    return _trunc(json.dumps(data, default=str))


def _confirm(description: str, skip: bool) -> None:
    if skip:
        return
    from rich.prompt import Confirm

    if not Confirm.ask(f"[red]Delete {description}?[/red]"):
        console.print("[dim]Cancelled.[/dim]")
        sys.exit(0)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_knowledge(args: argparse.Namespace) -> None:
    if args.search:
        docs = search_knowledge(args.search, limit=args.limit, namespace=args.namespace)
        if not docs:
            console.print("[dim]No knowledge found matching query.[/dim]")
            return
        t = Table(title="Knowledge Search Results", show_lines=args.verbose)
        t.add_column("#", style="dim", width=3)
        t.add_column("Name", style="cyan", max_width=30)
        t.add_column("Namespace", style="green", max_width=12)
        t.add_column("Content", ratio=1)
        for i, doc in enumerate(docs, 1):
            ns = (doc.meta_data or {}).get("namespace", "-")
            body = doc.content or ""
            t.add_row(
                str(i), doc.name or "-", ns, body if args.verbose else _trunc(body, 100)
            )
        console.print(t)
    else:
        rows = list_knowledge(namespace=args.namespace, limit=args.limit)
        if not rows:
            console.print("[dim]No knowledge entries found.[/dim]")
            return
        t = Table(title="Learned Knowledge", show_lines=args.verbose)
        t.add_column("ID", style="dim", max_width=10)
        t.add_column("Name", style="cyan", max_width=30)
        t.add_column("Namespace", style="green", max_width=12)
        t.add_column("Content", ratio=1)
        t.add_column("Created", style="dim", max_width=16)
        for r in rows:
            rid = str(r.get("id") or "-")[:8]
            name = _trunc(r.get("name") or "-", 28)
            ns = (r.get("meta_data") or {}).get("namespace", "-")
            body = r.get("content") or ""
            preview = body if args.verbose else _trunc(_content_preview(body), 100)
            t.add_row(rid, name, ns, preview, _ts(r.get("created_at")))
        console.print(t)
        console.print(f"[dim]{len(rows)} entries[/dim]")


def cmd_structured(args: argparse.Namespace) -> None:
    rows = list_structured(
        learning_type=args.type, namespace=args.namespace, limit=args.limit
    )
    if not rows:
        console.print("[dim]No structured learnings found.[/dim]")
        return
    t = Table(title="Structured Learnings", show_lines=args.verbose)
    t.add_column("ID", style="dim", max_width=10)
    t.add_column("Type", style="green", max_width=22)
    t.add_column("Namespace", style="cyan", max_width=15)
    t.add_column("Content", ratio=1)
    t.add_column("Updated", style="dim", max_width=16)
    for r in rows:
        rid = str(r.get("learning_id") or "-")[:8]
        lt = r.get("learning_type") or "-"
        ns = r.get("namespace") or "-"
        content = r.get("content") or {}
        preview = (
            json.dumps(content, default=str, indent=2)
            if args.verbose
            else _content_preview(content)
        )
        t.add_row(rid, lt, ns, preview, _ts(r.get("updated_at")))
    console.print(t)
    console.print(f"[dim]{len(rows)} entries[/dim]")


def cmd_profile(_args: argparse.Namespace) -> None:
    from agents.learn.system_profile_store import IBMiSystemProfile

    result = get_system_profile()
    if not result or not result.get("content"):
        console.print("[dim]No system profile recorded yet.[/dim]")
        return

    p = IBMiSystemProfile.from_dict(result["content"])
    lines: list[str] = []

    # Identity
    for label, val in [
        ("System Name", p.system_name),
        ("OS Version", p.os_version),
        ("Partition ID", p.partition_id),
        ("Serial Number", p.serial_number),
        ("Security Level", p.security_level),
    ]:
        if val is not None:
            lines.append(f"[bold]{label}:[/bold] {val}")

    # Dictionaries
    for label, d in [
        ("Libraries", p.libraries),
        ("Subsystems", p.subsystems),
        ("System Values", p.system_values),
    ]:
        if d:
            lines.append(f"\n[bold]{label}:[/bold]")
            for k, v in d.items():
                lines.append(f"  {k}: {v}")

    # Notes
    if p.notes:
        lines.append(f"\n[bold]Recent Notes ({len(p.notes)}):[/bold]")
        for note in p.notes[-10:]:
            lines.append(
                f"  [dim]{note.get('timestamp', '?')}[/dim] "
                f"[cyan]{note.get('category', '?')}:[/cyan] {note.get('content', '')}"
            )

    if p.updated_at:
        lines.append(f"\n[dim]Last updated: {p.updated_at}[/dim]")

    console.print(
        Panel("\n".join(lines), title="IBM i System Profile", border_style="blue")
    )


def cmd_export(args: argparse.Namespace) -> None:
    data: dict[str, Any] = {}

    if args.type in ("knowledge", "all"):
        rows = list_knowledge(limit=99999)
        for r in rows:
            r.pop("embedding", None)
            for k in ("created_at", "updated_at"):
                if k in r and r[k] is not None:
                    r[k] = str(r[k])
        data["knowledge"] = rows

    if args.type in ("structured", "all"):
        rows = list_structured(limit=99999)
        for r in rows:
            for k in ("created_at", "updated_at"):
                if k in r and r[k] is not None:
                    r[k] = str(r[k])
        data["structured"] = rows

    output = json.dumps(data, indent=2, default=str)
    if args.output:
        with open(args.output, "w") as f:
            f.write(output)
        console.print(f"[green]Exported to {args.output}[/green]")
    else:
        print(output)


def cmd_delete(args: argparse.Namespace) -> None:
    if args.id:
        _confirm(f"structured learning [bold]{args.id}[/bold]", args.yes)
        ok = delete_structured_by_id(args.id)
    elif args.knowledge_id:
        _confirm(f"knowledge entry [bold]{args.knowledge_id}[/bold]", args.yes)
        ok = delete_knowledge_by_id(args.knowledge_id)
    elif args.namespace:
        _confirm(f"all knowledge in namespace [bold]{args.namespace}[/bold]", args.yes)
        ok = delete_knowledge_by_namespace(args.namespace)
    elif args.all_knowledge:
        _confirm("[bold]ALL[/bold] LearnedKnowledge entries", args.yes)
        ok = delete_all_knowledge()
    else:
        err.print("[red]Specify a delete target. See: learnings delete --help[/red]")
        sys.exit(1)
        return  # unreachable, keeps mypy happy

    if ok:
        console.print("[green]Deleted.[/green]")
    else:
        err.print("[red]Delete failed (not found or already deleted).[/red]")
        sys.exit(1)


def cmd_namespaces(_args: argparse.Namespace) -> None:
    from agents.learn.namespaces import Namespace

    t = Table(title="Learning Namespaces")
    t.add_column("Namespace", style="cyan")
    t.add_column("Agent(s)", ratio=1)
    for ns in Namespace.all():
        agents = Namespace.AGENTS.get(ns, [])
        t.add_row(ns, ", ".join(agents) if agents else "-")
    console.print(t)


def cmd_stats(_args: argparse.Namespace) -> None:
    k = knowledge_stats()
    s = structured_stats()

    if k:
        t = Table(title="Learned Knowledge by Namespace")
        t.add_column("Namespace", style="cyan")
        t.add_column("Count", justify="right", style="bold")
        total = 0
        for ns, count in sorted(k.items()):
            t.add_row(ns, str(count))
            total += count
        t.add_section()
        t.add_row("[bold]Total[/bold]", f"[bold]{total}[/bold]")
        console.print(t)
    else:
        console.print("[dim]No LearnedKnowledge entries.[/dim]")

    console.print()

    if s:
        t = Table(title="Structured Learnings by Type")
        t.add_column("Type", style="green")
        t.add_column("Count", justify="right", style="bold")
        total = 0
        for lt, count in sorted(s.items()):
            t.add_row(lt, str(count))
            total += count
        t.add_section()
        t.add_row("[bold]Total[/bold]", f"[bold]{total}[/bold]")
        console.print(t)
    else:
        console.print("[dim]No structured learnings.[/dim]")


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="learnings",
        description="Inspect agent learnings from Agno LearningMachines.",
    )
    p.add_argument(
        "--db-url",
        metavar="URL",
        help="Database connection URL (overrides DATABASE_URL / DB_* env vars)",
    )
    sub = p.add_subparsers(dest="command")

    # knowledge
    k = sub.add_parser(
        "knowledge", aliases=["k"], help="List or search learned knowledge (PgVector)"
    )
    k.add_argument(
        "-n",
        "--namespace",
        help="Filter by namespace (perf, sql, security, jobs, health, global, ...)",
    )
    k.add_argument("-s", "--search", help="Semantic search query")
    k.add_argument(
        "-l", "--limit", type=int, default=20, help="Max results (default: 20)"
    )
    k.add_argument("-v", "--verbose", action="store_true", help="Show full content")

    # structured
    s = sub.add_parser("structured", aliases=["s"], help="List structured learnings")
    s.add_argument(
        "-t", "--type", help=f"Filter by type ({', '.join(LEARNING_TYPES[:3])}, ...)"
    )
    s.add_argument("-n", "--namespace", help="Filter by namespace")
    s.add_argument(
        "-l", "--limit", type=int, default=20, help="Max results (default: 20)"
    )
    s.add_argument(
        "-v", "--verbose", action="store_true", help="Show full content JSON"
    )

    # profile
    sub.add_parser("profile", aliases=["p"], help="Show IBM i system profile")

    # export
    e = sub.add_parser("export", help="Export learnings to JSON")
    e.add_argument("-o", "--output", help="Output file (default: stdout)")
    e.add_argument(
        "-t", "--type", choices=["knowledge", "structured", "all"], default="all"
    )

    # delete
    d = sub.add_parser("delete", help="Delete learnings")
    target = d.add_mutually_exclusive_group(required=True)
    target.add_argument("--id", help="Delete structured learning by ID")
    target.add_argument("--knowledge-id", help="Delete knowledge entry by row ID")
    target.add_argument("--namespace", help="Delete all knowledge in a namespace")
    target.add_argument(
        "--all-knowledge", action="store_true", help="Delete ALL learned knowledge"
    )
    d.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")

    # namespaces
    sub.add_parser(
        "namespaces",
        aliases=["ns"],
        help="List all learning namespaces and their agents",
    )

    # stats
    sub.add_parser("stats", help="Show learning statistics")

    return p


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def _apply_db_url(url: str | None) -> None:
    """Override DATABASE_URL and force db.url to rebuild before any DB access."""
    if not url:
        return
    import os

    os.environ["DATABASE_URL"] = url

    # Force db.url module to rebuild from the new env var.
    import db.url as _db_url_mod

    _db_url_mod.db_url = _db_url_mod.build_db_url()


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    _apply_db_url(args.db_url)

    if not args.command:
        parser.print_help()
        return

    dispatch: dict[str, Any] = {
        "knowledge": cmd_knowledge,
        "k": cmd_knowledge,
        "structured": cmd_structured,
        "s": cmd_structured,
        "profile": cmd_profile,
        "p": cmd_profile,
        "export": cmd_export,
        "delete": cmd_delete,
        "namespaces": cmd_namespaces,
        "ns": cmd_namespaces,
        "stats": cmd_stats,
    }

    try:
        dispatch[args.command](args)
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        err.print(f"[red]Error: {exc}[/red]")
        sys.exit(1)


if __name__ == "__main__":
    main()
