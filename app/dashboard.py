"""
Dashboard Contract
==================

Pydantic models for the dashboard the agent writes into ``session_state``.

The agent writes a typed ``Dashboard`` via the ``update_dashboard`` tool.
The frontend reads ``session_state["dashboard"]``, fetches data per chart
(via ``POST /dashboard/query``), and renders the charts.

Data is **not** in the dashboard — only SQL is. Charts run their own SQL
on the frontend, which keeps the agent's context small and lets dashboards
re-render cheaply.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ChartKind = Literal[
    "line",
    "bar",
    "area",
    "pie",
    "scatter",
    "stat",
    "table",
    "markdown",
]

FormatKind = Literal["currency", "percent", "number", "date"]


class Encoding(BaseModel):
    """How SQL columns map to visual channels."""

    x: str | None = Field(
        default=None, description="Column for x axis (line/bar/area/scatter)."
    )
    y: str | None = Field(
        default=None, description="Column for y axis (line/bar/area/scatter)."
    )
    series: str | None = Field(
        default=None,
        description="Optional grouping column for multi-series charts.",
    )
    value: str | None = Field(
        default=None, description="Column for the value (stat, pie)."
    )
    label: str | None = Field(default=None, description="Column for the label (pie).")


class Format(BaseModel):
    """Display formatting hints for the frontend."""

    x: FormatKind | None = None
    y: FormatKind | None = None
    value: FormatKind | None = None
    y_decimals: int | None = None
    value_decimals: int | None = None


class Layout(BaseModel):
    """12-column grid placement. Row inferred by chart order."""

    w: int = Field(ge=1, le=12, description="Width in 12-col grid units.")
    h: int = Field(ge=1, le=12, description="Height in row units (~64px each).")


class Chart(BaseModel):
    """A single chart, table, stat card, or markdown block.

    `id` is stable across edits — keep it the same when rewriting the same
    chart so the frontend doesn't re-mount or lose its data cache.
    """

    id: str = Field(description="Stable identifier across edits (kebab-case).")
    title: str | None = None
    kind: ChartKind
    sql: str | None = Field(
        default=None, description="SQL query for kinds other than markdown."
    )
    content: str | None = Field(
        default=None, description="Markdown content (for kind='markdown')."
    )
    encoding: Encoding | None = None
    format: Format | None = None
    layout: Layout = Field(default_factory=lambda: Layout(w=12, h=4))


class Dashboard(BaseModel):
    """The dashboard rendered on the right panel."""

    title: str | None = None
    subtitle: str | None = None
    charts: list[Chart] = Field(default_factory=list)
    version: int = Field(
        default=1, description="Bumped on every update; lets the frontend diff."
    )
