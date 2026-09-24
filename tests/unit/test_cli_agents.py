"""cli.py's AGENTS map points at agent modules that exist."""

from __future__ import annotations

import pytest
from agno.agent import Agent

import cli


@pytest.mark.parametrize("key", sorted(cli.AGENTS))
def test_agents_entry_loads(key: str) -> None:
    assert isinstance(cli.load_agent(key), Agent)
