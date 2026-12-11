"""IBM i learning infrastructure (Agno-backed)."""

from typing import TYPE_CHECKING, Any

from learning.factory import (
    DEFAULT_CONFIG,
    LEARNING_MACHINE_NAME,
    LearningConfig,
    get_learning,
)

if TYPE_CHECKING:
    # Static-analysis-only re-export. At runtime, ``learned_knowledge`` is
    # resolved by the module ``__getattr__`` below so importing the
    # package does not construct a PgVector / hit Postgres.
    from learning.knowledge import learned_knowledge as learned_knowledge

__all__ = [
    "DEFAULT_CONFIG",
    "LEARNING_MACHINE_NAME",
    "LearningConfig",
    "get_learning",
    "learned_knowledge",
]


def __getattr__(name: str) -> Any:
    """Expose ``learned_knowledge`` lazily so importing this package does not
    require Postgres. Consumers (including ``app.registry`` via
    ``getattr(module, "learned_knowledge")``) still resolve correctly on
    first access.
    """
    if name == "learned_knowledge":
        from learning.knowledge import learned_knowledge

        return learned_knowledge
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
