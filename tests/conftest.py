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


@pytest.fixture
def repo_root() -> Path:
    """Absolute path to the repository root."""
    return REPO_ROOT


@pytest.fixture(autouse=True)
def _scrub_test_env() -> Iterator[None]:
    """Snapshot ``os.environ`` and restore it after every test.

    Tests that mutate auth-related env vars (AUTH_ENABLED, AUTH_RATE_LIMIT,
    OS_SECURITY_KEY, MCP_AUTH_MODE, ...) leak across tests otherwise. This
    autouse fixture guarantees a clean slate without requiring every test
    to remember ``patch.dict(os.environ, ..., clear=False)``.
    """
    snapshot = dict(os.environ)
    try:
        yield
    finally:
        os.environ.clear()
        os.environ.update(snapshot)
