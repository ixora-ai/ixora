"""Monkey-patch Agno's Claude model to support structured outputs on 4.6 models.

Agno's ``_supports_structured_outputs()`` in ``agno/models/anthropic/claude.py``
has a pattern check that only allows claude-sonnet-4-5 and claude-opus-4-1/4-5,
blocking claude-sonnet-4-6 and claude-opus-4-6.  The Anthropic API confirms
structured outputs are GA for all 4.6 models.

This patch replaces ``_supports_structured_outputs`` so that any model **not**
in the explicit blocklist and **not** matching the claude-3-* legacy prefix
is assumed to support structured outputs.

Remove once agno ships a version that recognises 4.6 models.
"""

from __future__ import annotations

from agno.models.anthropic.claude import Claude


def _patched_supports_structured_outputs(self: Claude) -> bool:  # type: ignore[override]
    # Explicit blocklist — kept in sync with Agno's NON_STRUCTURED_OUTPUT_MODELS
    if self.id in self.NON_STRUCTURED_OUTPUT_MODELS:
        return False

    # Legacy claude-3-* family never supported structured outputs
    if self.id.startswith("claude-3-"):
        return False

    # Pre-4.5 sonnet (only claude-sonnet-4-20250514 / claude-sonnet-4)
    if self.id in ("claude-sonnet-4-20250514", "claude-sonnet-4"):
        return False

    # Everything else (4.5, 4.6, and future models) — supported
    return True


Claude._supports_structured_outputs = _patched_supports_structured_outputs  # type: ignore[assignment]
