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

from learning._storage import (
    delete_all_knowledge,
    delete_knowledge_by_id,
    delete_structured_by_id,
    knowledge_stats,
    list_knowledge,
    list_structured,
    search_knowledge,
    structured_stats,
)

load_dotenv()

console = Console()
err = Console(stderr=True)

# ---------------------------------------------------------------------------
# Known learning types (for help text only — not enforced)
# ---------------------------------------------------------------------------

LEARNING_TYPES = [
    "user_profile",
    "user_memory",
    "session_context",
    "entity_memory",
    "decision_log",
]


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
        docs = search_knowledge(args.search, limit=args.limit)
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
        rows = list_knowledge(limit=args.limit)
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
    rows = list_structured(learning_type=args.type, limit=args.limit)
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
    elif args.all_knowledge:
        _confirm("[bold]ALL[/bold] LearnedKnowledge entries", args.yes)
        ok = delete_all_knowledge()
    else:
        err.print("[red]Specify a delete target. See: learning delete --help[/red]")
        sys.exit(1)
        return  # unreachable, keeps mypy happy

    if ok:
        console.print("[green]Deleted.[/green]")
    else:
        err.print("[red]Delete failed (not found or already deleted).[/red]")
        sys.exit(1)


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

    console.print(
        Panel(
            "Active namespace: [cyan]ibmi[/cyan] (resolve_namespace())\n"
            "Rows under other namespaces are pre-rebuild residue — harmless.",
            border_style="dim",
        )
    )


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="learning",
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
    k.add_argument("-s", "--search", help="Semantic search query")
    k.add_argument(
        "-l", "--limit", type=int, default=20, help="Max results (default: 20)"
    )
    k.add_argument("-v", "--verbose", action="store_true", help="Show full content")

    # structured
    s = sub.add_parser("structured", aliases=["s"], help="List structured learnings")
    s.add_argument(
        "-t",
        "--type",
        help=f"Filter by type ({', '.join(LEARNING_TYPES)})",
    )
    s.add_argument(
        "-l", "--limit", type=int, default=20, help="Max results (default: 20)"
    )
    s.add_argument(
        "-v", "--verbose", action="store_true", help="Show full content JSON"
    )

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
    target.add_argument(
        "--all-knowledge", action="store_true", help="Delete ALL learned knowledge"
    )
    d.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")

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
        "export": cmd_export,
        "delete": cmd_delete,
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
