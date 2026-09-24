"""The ibmi-core pack's knowledge labels are the knowledge bases' display names.

A stored agent's ``knowledge: {"name": ...}`` resolves by display name, so the
label the manifest shows must be the name a manifest author has to write.
Loading a knowledge target builds the Knowledge object; nothing connects.
"""

from __future__ import annotations

import pytest

from app.packs.catalog.ibmi_core import IBMI_CORE


@pytest.mark.parametrize(
    "component", IBMI_CORE.knowledge, ids=[c.id for c in IBMI_CORE.knowledge]
)
def test_knowledge_label_is_the_display_name(component) -> None:
    assert component.label == component.load().name
