"""Tier-1 unit tests for ``agents.utils.toolsets.slack_tools``.

The typed setting ``settings.tools.slack_token`` is the single source of
truth. agno's ``SlackTools`` falls back to ``os.environ["SLACK_TOKEN"]``, so
the builder must hand the setting over explicitly or a ``.env``-only value
(read by pydantic-settings, invisible to agno) enables the toolkit without
authenticating it. No network: ``SlackTools`` only builds a ``WebClient``.
"""

from __future__ import annotations

import os

import pytest
from agno.tools.slack import SlackTools

import agents.utils.toolsets as toolsets
from config import settings


def test_constructor_receives_settings_token_without_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Populate the frozen settings singleton, then drop the variable from the
    # process env so agno's own fallback has nothing to find.
    monkeypatch.setenv("SLACK_TOKEN", "xoxb-from-settings")
    assert settings.tools.slack_token is not None
    monkeypatch.delenv("SLACK_TOKEN")
    assert "SLACK_TOKEN" not in os.environ

    result = toolsets.slack_tools()

    assert isinstance(result, SlackTools)
    assert result.token == "xoxb-from-settings"
