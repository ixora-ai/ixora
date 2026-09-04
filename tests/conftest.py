"""Root pytest configuration shared across all tiers.

Tier-specific fixtures live in `tests/{unit,integration,http,yaml}/conftest.py`.
This file holds only repo-wide concerns: env scrubbing and the project root
path.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config: pytest.Config) -> None:
    """Stop every settings class from reading the repo-root ``.env``.

    ``config/*.py`` declare ``env_file=".env"`` so a bare ``uv run`` picks up
    the developer's stack config. Under pytest that file would silently supply
    values tests assume are absent (``AUTH_ENCRYPTION_KEY``, ``SLACK_TOKEN``,
    ...) — ``monkeypatch.delenv`` only touches ``os.environ`` — and local runs
    would diverge from CI, which has no ``.env``. This runs before collection,
    so modules that read ``settings`` at import time (``auth.context``) are
    built without it too.
    """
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

    Tests that mutate auth-related env vars (AUTH_ENABLED, AUTH_RATE_LIMIT,
    OS_SECURITY_KEY, MCP_AUTH_MODE, ...) leak across tests otherwise. The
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
