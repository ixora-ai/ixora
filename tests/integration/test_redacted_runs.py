"""A ``sensitive: true`` value never stays in its own run's stored rows (F7).

Each case runs ``redacted_runs_probe.py`` in a fresh process: real agno 3.2.1
runs with a scripted model and agno's real tracing, writing through the
redacting main database. Run rows are always masked, whatever ends the run.
Spans are best effort: a tool span is masked when its trace is known, while the
model span that first carries the argument is stored before the tool runs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.engine import Engine

PROBE = Path(__file__).with_name("redacted_runs_probe.py")
ROOT = Path(__file__).resolve().parents[2]


def _probe(name: str, variant: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, str(PROBE), name, variant],
        cwd=ROOT,
        env={**os.environ, "RUNTIME_ENV": "dev"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    # No save was refused or lost on the way (agno logs and swallows those).
    for refused in ("belongs to another user", "Error upserting run"):
        assert refused not in done.stderr + done.stdout
    return json.loads(done.stdout.strip().splitlines()[-1])


def _masked(found: dict[str, Any], status: str) -> None:
    """Every stored row of the run is final, one has ``status``, the value
    reached a row (it is masked there), and no row holds it."""
    statuses = [row_status for row_status, _ in found["stored"]]
    assert status in statuses, found
    assert not {"PENDING", "RUNNING", "PAUSED"} & set(statuses), found
    assert any(masked for _, masked in found["stored"]), found
    assert found["runs"] == [], found


@pytest.mark.parametrize("how", ["run", "arun-stream", "arun:special"])
def test_a_plain_runs_rows_and_tool_span_are_masked(
    test_engine: Engine, how: str
) -> None:
    """``special``: a value with a quote, a backslash and a non-ASCII letter."""
    found = _probe("plain", how)
    _masked(found, "COMPLETED")
    assert found["tool_spans"] == []
    assert found["masked_tool_spans"] >= 1


@pytest.mark.parametrize(
    "name", ["confirmed", "before-pause"], ids=["confirmed-tool", "before-a-pause"]
)
@pytest.mark.parametrize("how", ["run", "arun"])
def test_a_run_continued_after_an_approval_is_masked(
    test_engine: Engine, name: str, how: str
) -> None:
    """The pause ends the first request's trace; the continue starts another."""
    _masked(_probe(name, how), "COMPLETED")


@pytest.mark.parametrize("variant", ["patch", "transition"])
def test_a_paused_run_ended_by_a_status_patch_is_masked(
    test_engine: Engine, variant: str
) -> None:
    """A paused row is stored as is; a terminal write that carries only a
    status (the job queue's cancel, agno's status-only transition) still masks
    it. (Without the queue, agno's cancel of a paused run records the intent
    only, and the row stays PAUSED.)"""
    _masked(_probe("paused-end", variant), "CANCELLED")


@pytest.mark.parametrize("variant", ["stream", "non-stream"])
def test_a_run_whose_client_disconnects_is_masked(
    test_engine: Engine, variant: str
) -> None:
    """agno saves the cancelled run on a detached task, after its root span."""
    _masked(_probe("disconnect", variant), "CANCELLED")


def test_a_background_run_that_errors_is_masked(test_engine: Engine) -> None:
    _masked(_probe("background-error", "-"), "ERROR")


@pytest.mark.parametrize(
    "variant",
    [
        "run:store:db",
        "run:nostore:none",
        "arun-stream:store:none",
        "arun-stream:nostore:db",
    ],
)
def test_a_team_members_value_is_masked_in_every_run_row(
    test_engine: Engine, variant: str
) -> None:
    _masked(_probe("team", variant), "COMPLETED")


@pytest.mark.parametrize("variant", ["run:none", "arun:db"])
def test_a_workflow_steps_value_is_masked_in_every_run_row(
    test_engine: Engine, variant: str
) -> None:
    _masked(_probe("workflow", variant), "COMPLETED")
