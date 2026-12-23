"""Root pytest configuration shared across all tiers.

Tier-specific fixtures live in `tests/{unit,integration,http,yaml}/conftest.py`.
This file holds only repo-wide concerns: env scrubbing and the project root
path.
"""

from __future__ import annotations

import gc
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config: pytest.Config) -> None:
    """Stop every settings class from reading the repo-root ``.env``.

    ``config/*.py`` declare ``env_file=".env"`` so a bare ``uv run`` picks up
    the developer's stack config. Under pytest that file would silently supply
    values tests assume are absent (``IXORA_AUTH``, ``SLACK_TOKEN``, ...) —
    ``monkeypatch.delenv`` only touches ``os.environ`` — and local runs would
    diverge from CI, which has no ``.env``. This runs before collection, so
    modules that read ``settings`` at import time (``agents.config``) are
    built without it too.
    """
    # The route tests build a whole AgentOS app each, which leaves millions of
    # live objects: with Python's default thresholds a quarter of the run is
    # garbage collection.
    gc.set_threshold(50_000, 20, 20)

    from config.settings import Settings

    for cls in (Settings, *(f.annotation for f in Settings.model_fields.values())):
        cls.model_config["env_file"] = None


@pytest.fixture
def repo_root() -> Path:
    """Absolute path to the repository root."""
    return REPO_ROOT


@pytest.fixture(autouse=True)
def _scrub_test_env() -> Iterator[None]:
    """Snapshot ``os.environ`` and restore it after every test, and drop the
    cached :mod:`config` singleton so the next test rebuilds from current env.

    Tests that mutate auth-related env vars (IXORA_AUTH, AUTH_RATE_LIMIT,
    IXORA_VAULT_KEY_FILE, ...) leak across tests otherwise. The
    snapshot/restore keeps env clean. The ``config.reload()`` call drops the
    Pydantic Settings cache so the next test's first ``settings.X`` access
    re-reads the (restored) env — without this, tests would see whichever
    cached values the first test to access ``settings`` happened to capture.
    """
    from config import reload as _reload_config

    snapshot = dict(os.environ)
    _reload_config()  # start the test with a fresh singleton
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(snapshot)
        _reload_config()


@pytest.fixture(autouse=True)
def approval_modes(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The approval modes every agent run reads (``app._approval_mode``), in
    memory and ``confirm`` until a test sets one: once any test imports the
    patch, it applies to every later agent run in the session, which must not
    reach a database. Integration tests build ``ApprovalWiring`` on their own
    engine."""
    import runtime.approvals as approvals
    from tests.fakes.approvals import FakeApprovals

    fake = FakeApprovals()
    monkeypatch.setattr(approvals, "get_approval_wiring", lambda: fake)
    return fake


@pytest.fixture
def no_provider_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unset every model provider variable (the developer's shell may export
    some), so no built-in or custom provider is an environment provider."""
    from providers.kinds import provider_settings

    for name in provider_settings():
        monkeypatch.delenv(name, raising=False)
