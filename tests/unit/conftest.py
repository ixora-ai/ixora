"""Unit-tier fixtures.

Pure-function tests live here. No DB, no MCP, no Agno runtime. Helpers in
this conftest should never touch the filesystem outside ``tmp_path`` or the
network at all.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest


@pytest.fixture(autouse=True)
def _no_database_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A shell set up for the integration tier must not change a unit test."""
    for name in ("HOST", "PORT", "USER", "PASS", "DATABASE", "DRIVER"):
        monkeypatch.delenv(f"DB_{name}", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def _no_vector_table(monkeypatch: pytest.MonkeyPatch) -> None:
    """Building a knowledge base must not open Postgres.

    agno's ``Knowledge.__post_init__`` creates the vector table unless
    ``vector_db.exists()``, which connects. Loading an agent or a pack's
    knowledge target builds one, so the table is reported present.
    """
    from agno.vectordb.pgvector import PgVector

    monkeypatch.setattr(PgVector, "exists", lambda self: True)


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[float], None]]:
    """Replace ``time.time`` and ``time.monotonic`` with a controllable stub.

    Yields a setter ``advance(seconds)`` that increments the frozen clock.
    Useful for rate-limiter window-expiry tests without real ``time.sleep``.
    """
    import time

    current = [1_700_000_000.0]  # arbitrary fixed start

    def fake_time() -> float:
        return current[0]

    def advance(seconds: float) -> None:
        current[0] += seconds

    monkeypatch.setattr(time, "time", fake_time)
    monkeypatch.setattr(time, "monotonic", fake_time)
    yield advance


@pytest.fixture
def empty_redaction_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start from an empty ``vault.redact`` registry, restored afterwards.

    The registry is process-wide: values other tests register (``pw-a`` in
    ``test_vault_store``) would mask part of this test's values.
    """
    from collections import OrderedDict

    from vault import redact

    monkeypatch.setattr(redact, "_owners", {})
    monkeypatch.setattr(redact, "_values", ())
    monkeypatch.setattr(redact, "_instance", ())
    monkeypatch.setattr(redact, "_runs", OrderedDict())
    monkeypatch.setattr(redact, "_sensitive", {})
    monkeypatch.setattr(redact, "_sensitive_order", OrderedDict())


@pytest.fixture
def environment_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """The instance default model is the environment's, without reading a
    stored default from the database: a stored team with no model loads with
    it (``runtime.models.stored_team_model``)."""
    import runtime.models as models_mod

    monkeypatch.setattr(
        models_mod, "default_model_id", models_mod.environment_default_model_id
    )
