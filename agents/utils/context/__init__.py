"""Context-provider package — the lifespan registry for context backends.

``registry`` is the explicit lifespan registry (no module globals) that
``app/factory.py`` drives; today its only registrant is the Parallel web
search backend (:mod:`agents.utils.web_context`).
"""

from __future__ import annotations

from agents.utils.context.registry import ContextRegistry, context_registry

__all__ = ["ContextRegistry", "context_registry"]
