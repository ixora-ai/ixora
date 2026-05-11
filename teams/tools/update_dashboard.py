"""Tool: replace the dashboard in session state."""

from __future__ import annotations

from agno.run import RunContext
from agno.tools import tool

from app.dashboard import Chart, Dashboard


@tool
def update_dashboard(
    run_context: RunContext,
    title: str | None,
    charts: list[Chart],
    subtitle: str | None = None,
) -> str:
    """Replace the dashboard rendered on the right panel.

    Pass the FULL new dashboard each time — this is a replacement, not a diff.
    Keep stable `id`s across calls so the frontend can cache data per chart.

    Each chart object has:
      - id (str, required, kebab-case): stable identifier across edits.
      - title (str, optional): chart title.
      - kind (str, required): "line" | "bar" | "area" | "pie" | "scatter"
        | "stat" | "table" | "markdown".
      - sql (str, required for non-markdown): Db2 for i SQL the frontend runs.
      - content (str, required for markdown): markdown text to render.
      - encoding (object, optional): {x, y, series, value, label} —
        line/bar/area/scatter need x and y; stat needs value; pie needs label
        and value.
      - format (object, optional): {x, y, value, y_decimals, value_decimals};
        format kinds: "currency" | "percent" | "number" | "date".
      - layout (object): {w (1-12), h (1-12)}.

    Args:
        title: Dashboard title (top of the right panel).
        charts: Ordered list of chart specs. Order = render order.
        subtitle: Optional subtitle under the title.

    Example call:
        update_dashboard(
            title="QIWS Customer Overview",
            charts=[
                {
                    "id": "customer-count",
                    "title": "Customers",
                    "kind": "stat",
                    "sql": "SELECT COUNT(*) AS n FROM QIWS.QCUSTCDT",
                    "encoding": {"value": "n"},
                    "format": {"value": "number"},
                    "layout": {"w": 4, "h": 2},
                },
                {
                    "id": "balance-by-state",
                    "title": "Balance by state",
                    "kind": "bar",
                    "sql": (
                        "SELECT STATE, SUM(BALDUE) AS bal FROM QIWS.QCUSTCDT "
                        "GROUP BY STATE ORDER BY bal DESC FETCH FIRST 10 ROWS ONLY"
                    ),
                    "encoding": {"x": "STATE", "y": "bal"},
                    "format": {"y": "currency"},
                    "layout": {"w": 12, "h": 4},
                },
            ],
        )
    """
    # Per-kind sanity checks. Pydantic already validated structure.
    for ch in charts:
        if ch.kind == "markdown" and not ch.content:
            return f"Error: chart {ch.id!r} is markdown but has no content."
        if ch.kind != "markdown" and not ch.sql:
            return f"Error: chart {ch.id!r} kind={ch.kind!r} requires sql."

    if run_context.session_state is None:
        run_context.session_state = {}

    prev = run_context.session_state.get("dashboard") or {}
    prev_version = int(prev.get("version", 0)) if isinstance(prev, dict) else 0

    new = Dashboard(
        title=title,
        subtitle=subtitle,
        charts=charts,
        version=prev_version + 1,
    )

    run_context.session_state["dashboard"] = new.model_dump(mode="json")
    return f"Dashboard updated (version {new.version}, {len(new.charts)} charts)."
