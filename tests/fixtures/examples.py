"""The example manifests, which live in the ixora-ai/ibmi-examples and
ixora-ai/cookbook repositories. ``make examples`` clones both into
``.examples/`` at the repository root, and CI does the same before the YAML
tier. The tests that read them skip when the clones are missing."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = ROOT / ".examples"
IBMI_EXAMPLES = EXAMPLES_DIR / "ibmi-examples"
COOKBOOK = EXAMPLES_DIR / "cookbook"

requires_examples = pytest.mark.skipif(
    not (IBMI_EXAMPLES.is_dir() and COOKBOOK.is_dir()),
    reason="the example repositories are not cloned; run `make examples`",
)


def manifests(kind: str) -> list[Path]:
    """Every ``agent`` or ``team`` manifest in both repositories, ``.md`` or
    ``.yaml``."""
    return sorted(
        p
        for repo in (IBMI_EXAMPLES, COOKBOOK)
        for suffix in ("md", "yaml")
        for p in repo.rglob(f"{kind}.{suffix}")
    )


def example(name: str) -> Path:
    """The folder of the example named ``name``, in either repository."""
    found = [p.parent for p in manifests("agent") if p.parent.name == name]
    found += [p.parent for p in manifests("team") if p.parent.name == name]
    assert len(found) == 1, f"example {name!r}: found {found}"
    return found[0]
