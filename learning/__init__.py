"""IBM i learning infrastructure (Agno-backed)."""

from typing import TYPE_CHECKING, Any

from learning.factory import DEFAULT_CONFIG, LearningConfig, get_learning

# Metadata read by `app.registry.emit_manifest()` via AST extraction so the
# CLI can label this component in its picker. Bare strings on purpose —
# the registry's _extract_string_constant only reads top-level constants
# without importing this module (which would trigger Postgres).
NAME = "IBM i Knowledge Base"
DESCRIPTION = (
    "Curated IBM i documentation + accumulated agent learnings, exposed to "
    "every IBM i agent via search_knowledge=True for RAG-augmented answers."
)

if TYPE_CHECKING:
    # Static-analysis-only re-export. At runtime, ``ibmi_knowledge`` is
    # resolved by the module ``__getattr__`` below so importing the
    # package does not construct a PgVector / hit Postgres.
    from learning.knowledge import ibmi_knowledge as ibmi_knowledge

__all__ = [
    "DEFAULT_CONFIG",
    "LearningConfig",
    "get_learning",
    "ibmi_knowledge",
]


def __getattr__(name: str) -> Any:
    """Expose ``ibmi_knowledge`` lazily so importing this package does not
    require Postgres. Consumers (including ``app.registry`` via
    ``getattr(module, "ibmi_knowledge")``) still resolve correctly on
    first access.
    """
    if name == "ibmi_knowledge":
        from learning.knowledge import ibmi_knowledge

        return ibmi_knowledge
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
