"""Registry-tier fixtures: the integration tier's test database.

``create_registry()`` reads the ``ixora`` schema, so every test here runs
against the bootstrapped test database, whichever tier ran before it.
"""

from __future__ import annotations

import pytest
from sqlalchemy.engine import Engine

from tests.integration.conftest import _postgres_url, test_engine

__all__ = ["_postgres_url", "test_engine"]


@pytest.fixture(autouse=True)
def _test_database(test_engine: Engine) -> None:
    """Point the registry at the test database."""
