"""IBM i learning infrastructure (Agno-backed)."""

from learning.factory import DEFAULT_CONFIG, LearningConfig, get_learning
from learning.knowledge import ibmi_knowledge

__all__ = [
    "DEFAULT_CONFIG",
    "LearningConfig",
    "get_learning",
    "ibmi_knowledge",
]
