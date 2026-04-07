"""
Global Learning Search Store
==============================

Read-only LearningStore that provides a ``search_all_learnings`` tool.
Searches across ALL namespace boundaries in the shared knowledge base,
enabling cross-domain insight discovery.

Agents still save to their own domain — this store is read-only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

from agno.utils.log import log_debug


@dataclass
class GlobalSearchStore:
    """Read-only LearningStore that searches across all namespaces.

    Registered as a custom_store on domain agents' LearningMachines.
    Provides a single tool: ``search_all_learnings``.
    """

    knowledge: Any = None  # agno.knowledge.Knowledge

    # --- LearningStore protocol (all no-ops except get_tools) ---

    @property
    def learning_type(self) -> str:
        return "global_search"

    @property
    def schema(self) -> Any:
        return None

    def recall(self, **kwargs: Any) -> None:
        return None

    async def arecall(self, **kwargs: Any) -> None:
        return None

    def process(self, messages: List[Any], **kwargs: Any) -> None:
        pass

    async def aprocess(self, messages: List[Any], **kwargs: Any) -> None:
        pass

    def build_context(self, data: Any) -> str:
        return ""

    @property
    def was_updated(self) -> bool:
        return False

    def get_tools(self, **kwargs: Any) -> List[Callable]:
        return self._build_tools()

    async def aget_tools(self, **kwargs: Any) -> List[Callable]:
        return self._build_tools()

    # --- Internal ---

    def _build_tools(self) -> list[Callable]:
        store = self

        def search_all_learnings(query: str, limit: int = 5) -> str:
            """Search for insights across ALL agent domains.

            Unlike search_learnings (which is scoped to your domain), this tool
            searches the entire shared knowledge base — every namespace. Use it
            when your investigation may benefit from insights discovered by other
            domain agents (e.g., a performance issue related to security config).

            Args:
                query: Keywords describing what you're looking for.
                limit: Maximum number of results to return (default 5).

            Returns:
                Formatted list of relevant learnings from any domain, or a
                message if none found.
            """
            if not store.knowledge:
                return "Global search unavailable: no knowledge base configured."

            try:
                docs = store.knowledge.search(query=query, max_results=limit)
            except Exception as e:
                log_debug(f"GlobalSearchStore.search failed: {e}")
                return f"Search failed: {e}"

            if not docs:
                return "No relevant learnings found across any domain."

            parts: list[str] = []
            for i, doc in enumerate(docs, 1):
                formatted = _format_document(doc)
                if formatted:
                    parts.append(f"{i}. {formatted}")

            if not parts:
                return "No relevant learnings found across any domain."

            return (
                f"Found {len(parts)} learning(s) across all domains:\n\n"
                + "\n".join(parts)
            )

        return [search_all_learnings]


def _format_document(doc: Any) -> Optional[str]:
    """Parse a Document from Knowledge.search() and format it for display."""
    content = getattr(doc, "content", None)
    if not content:
        return None

    # Document.content is JSON-encoded learning data
    try:
        data = json.loads(content) if isinstance(content, str) else content
    except (json.JSONDecodeError, TypeError):
        # Plain text content — show it directly
        return content if isinstance(content, str) else None

    if not isinstance(data, dict):
        return str(data)

    lines: list[str] = []

    title = data.get("title")
    if title:
        lines.append(f"**{title}**")

    learning = data.get("learning")
    if learning:
        lines.append(learning)

    context = data.get("context")
    if context:
        lines.append(f"_Context: {context}_")

    tags = data.get("tags")
    if tags and isinstance(tags, list):
        lines.append(f"_Tags: {', '.join(tags)}_")

    namespace = data.get("namespace")
    if namespace:
        lines.append(f"_Domain: {namespace}_")

    if not lines:
        return None

    return "\n   ".join(lines)
