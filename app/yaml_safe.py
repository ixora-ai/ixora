"""YAML that a person can write, parsed without anchors or aliases.

``yaml.safe_load`` returns an aliased node as a shared reference, and
``json.dumps`` or ``yaml.dump`` then writes it out in full each time it
appears: nine levels of nine aliases is under a kilobyte of YAML and about
390 million values. Parse with :func:`load_no_aliases` wherever the text comes
from a person: a manifest's tool file, the builder's ``tools_yaml``, a stored
``dependencies.ibmi_tools`` (an agent's owner can set it through agno's config
routes), a ``SKILL.md``'s frontmatter. The YAML ixora writes carries no
aliases. Text nested deeper than the recursion limit raises ``RecursionError``,
so callers catch it beside ``yaml.YAMLError``.

This module imports only PyYAML, so any package can use it.
"""

from __future__ import annotations

from typing import Any

import yaml


class NoAliasLoader(yaml.SafeLoader):
    """``SafeLoader`` that refuses anchors and aliases (``yaml.YAMLError``)."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.peek_event()
        if isinstance(event, yaml.AliasEvent) or getattr(event, "anchor", None):
            raise yaml.composer.ComposerError(
                None,
                None,
                "anchors and aliases (&name, *name) are not allowed",
                event.start_mark,
            )
        return super().compose_node(parent, index)


def load_no_aliases(text: str) -> Any:
    """Parse ``text``; raises ``yaml.YAMLError``, also for an anchor or alias."""
    return yaml.load(text, Loader=NoAliasLoader)
