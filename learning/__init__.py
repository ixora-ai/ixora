"""IBM i learning infrastructure (Agno-backed)."""

from typing import TYPE_CHECKING, Any

from learning.factory import DEFAULT_CONFIG, LearningConfig, get_learning

NAME = "IBM i Learning Store"
DESCRIPTION = (
    "Agent-curated learnings — gems, gotchas, and verified findings — "
    "captured during sessions and reused as RAG context on future runs."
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
