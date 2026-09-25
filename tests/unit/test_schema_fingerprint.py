"""``db.tables.schema_fingerprint``: a boot compares it with the fingerprint the
last sync stored, so it must be the same in every process for the same
definitions (a hash that followed Python's hash seed or object ids would sync
on every boot), and differ when a definition or ``SYNC_STEPS`` changes.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import CheckConstraint, text

from db import tables


@pytest.mark.parametrize("seed", ["0", "4242"])
def test_every_process_computes_the_same_fingerprint(
    seed: str, repo_root: Path, tmp_path: Path
) -> None:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(repo_root)}
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            "from db.tables import schema_fingerprint; print(schema_fingerprint())",
        ],
        cwd=tmp_path,  # outside the checkout: the child reads no .env
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert child.stdout.strip() == tables.schema_fingerprint()


def test_a_changed_definition_changes_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = tables.schema_fingerprint()
    [key_check] = [
        c
        for c in tables.model_providers.constraints
        if isinstance(c, CheckConstraint) and c.name == "model_providers_key_check"
    ]
    monkeypatch.setattr(key_check, "sqltext", text("key_secret_id IS NOT NULL"))
    assert tables.schema_fingerprint() != before


def test_bumping_sync_steps_changes_the_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    before = tables.schema_fingerprint()
    monkeypatch.setattr(tables, "SYNC_STEPS", tables.SYNC_STEPS + 1)
    assert tables.schema_fingerprint() != before


def test_planning_a_constraint_leaves_the_definitions_alone() -> None:
    """``AddConstraint`` by default takes a constraint out of its table's
    CREATE TABLE, which would change the fingerprint after the first sync."""
    before = tables.schema_fingerprint()
    for constraint in tables.model_providers.constraints:
        tables._add_constraint(constraint)
    assert tables.schema_fingerprint() == before


def test_every_check_is_table_level() -> None:
    """A sync drops every check and re-creates the ones in ``table.constraints``.
    A check attached to a column is not there: the next sync would drop it."""
    attached = [
        f"{table.name}.{column.name}"
        for table in tables.ixora_metadata.sorted_tables
        for column in table.columns
        if any(isinstance(c, CheckConstraint) for c in column.constraints)
    ]
    assert attached == []
