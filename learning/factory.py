"""
Factory for the IBM i LearningMachine.

One configuration, one factory, one call site per agent. Scale extension
points live in this file:
  - LearningConfig fields       — custom schemas, per-store modes, extra
                                  instructions
  - DEFAULT_CONFIG              — shared default used by every agent/team
  - LEARNING_NAMESPACE          — the one shared namespace, "ibmi"

Adding a custom schema never requires touching agent code.

The DEFAULT_CONFIG machine is one process-wide instance named
``LEARNING_MACHINE_NAME`` and declared on the Ixora registry: a stored
component references it as ``learning: {"name": "ixora"}`` and gets the live
instance back on load. A custom-config machine is unnamed and belongs to the
one agent that built it (agno inlines it in that agent's config).

A machine that extracts with the platform default model follows a change of
the default in place (:func:`follow_default_model`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import Any

from agno.learn import (
    DecisionLogConfig,
    EntityMemoryConfig,
    LearnedKnowledgeConfig,
    LearningMachine,
    LearningMode,
    SessionContextConfig,
    UserMemoryConfig,
    UserProfileConfig,
)
from agno.learn.schemas import LearnedKnowledge

from db.session import get_postgres_db

# Registry name of the shared machine. Distinct from the "ibmi" namespace
# that list_learning shows beside it; matches the registry's own name.
LEARNING_MACHINE_NAME = "ixora"

# The machine fields that hold a store config, each with its own model.
_STORE_FIELDS = (
    "user_profile",
    "user_memory",
    "session_context",
    "entity_memory",
    "learned_knowledge",
    "decision_log",
)

# The machines built on the platform default model (see follow_default_model).
_on_default: list[LearningMachine] = []

# Every agent and team shares one learning namespace. Per-system scoping
# depended on the per-request IBM i connection, which agent sources replaced.
LEARNING_NAMESPACE = "ibmi"


@dataclass
class RedactedLearnedKnowledge(LearnedKnowledge):
    """agno's learned-knowledge shape, masked as it is built.

    Every user's agents search the one learned-knowledge base, so a password
    or token an agent saves into a learning is masked
    (:func:`skills.secret_scan.redact`) before it is embedded and stored. The
    other stores write through the database, which masks them the same way
    (:mod:`db.redacted`).
    """

    def __post_init__(self) -> None:
        from skills.secret_scan import redact

        self.title = redact(self.title)
        self.learning = redact(self.learning)
        if self.context:
            self.context = redact(self.context)


@cache
def _default_learning_model() -> Any:
    """Resolve the extraction model once: ``IXORA_LEARNING_MODEL`` (or the
    ``defaults.learning_model`` YAML key), else the platform default model.

    The machine is shared by every component that references it, and agno
    binds the first component's model into a machine that has none — so the
    fallback is the configured platform default, not whichever agent happens
    to initialize first.
    """
    from agents.base import get_model
    from agents.config import DEFAULT_LEARNING_MODEL_ID

    return get_model(DEFAULT_LEARNING_MODEL_ID)


@dataclass(frozen=True)
class LearningConfig:
    """Declarative config for the IBM i LearningMachine.

    Change a field here to change behavior for every agent + team.
    Per-agent specialization is possible via ``get_learning(config=...)``
    but should be rare.
    """

    mode: LearningMode = LearningMode.AGENTIC

    # Schemas — None means "use Agno's generic shape". Add an IBM i-specific
    # dataclass here when extraction quality on a store needs improvement.
    user_profile_schema: type | None = None
    user_memory_schema: type | None = None
    entity_memory_schema: type | None = None
    session_context_schema: type | None = None

    # Per-store mode override
    user_profile_mode: LearningMode | None = None
    user_memory_mode: LearningMode | None = None
    entity_memory_mode: LearningMode | None = None
    session_context_mode: LearningMode | None = None
    decision_log_mode: LearningMode | None = None
    learned_knowledge_mode: LearningMode | None = LearningMode.AGENTIC

    # Per-store enable flags. Disabled stores don't register on the
    # LearningMachine, so they never fire an extraction LLM call and
    # don't add to the blocking tail at run end.
    enable_user_profile: bool = True
    enable_user_memory: bool = True
    enable_session_context: bool = True
    enable_entity_memory: bool = True
    enable_learned_knowledge: bool = True
    enable_decision_log: bool = True

    # Model used by every enabled store for extraction. When None each
    # store falls back to Agno's default (typically the agent's model).
    # Set this to a Haiku instance to cut the critical-path extraction
    # cost without touching the agent's primary model.
    learning_model: Any = None

    # Optional per-store additional_instructions; keyed by store name:
    #   "user_profile" | "user_memory" | "session_context" |
    #   "entity_memory" | "learned_knowledge" | "decision_log"
    extra_instructions: Mapping[str, str] = field(default_factory=dict)


DEFAULT_CONFIG = LearningConfig(
    # IBM i conversations are multi-turn troubleshooting flows, not one-off
    # Q&A. session_context stays on the hot path (the sole ALWAYS store —
    # one blocking Haiku call) so the agent carries narrative across turns.
    # entity_memory is AGENTIC-only in agno 2.8 (ALWAYS raises at
    # construction; the automatic extraction pass was removed upstream) —
    # per-system facts persist when the agent calls its entity tools, e.g.
    # remember_about. Every other store runs AGENTIC via ``mode`` fallback.
    session_context_mode=LearningMode.ALWAYS,
    # Steer the two capture paths toward IBM i's highest-value learnings.
    # entity_memory is tool-driven — point it at schema truth (what exists
    # on THIS system), the direct antidote to repeat SQL failures.
    # learned_knowledge is also AGENTIC — bias the insights it saves toward
    # reusable SQL error->fix patterns.
    extra_instructions={
        "entity_memory": (
            "Record IBM i schema facts discovered this turn: which "
            "fully-qualified QSYS2/library objects and columns EXIST or DO NOT "
            "EXIST on this system, and note the OS/TR level when a column is "
            "absent. Record durable system facts, not row data."
        ),
        "learned_knowledge": (
            "Prioritize reusable SQL insights: when a statement failed and was "
            "then corrected, the saved learning should capture the failing "
            "pattern, the SQLCODE/SQLSTATE, the root cause (missing column, "
            "wrong qualifier, TR-level difference), and the working fix."
        ),
    },
)


def get_learning(config: LearningConfig = DEFAULT_CONFIG) -> LearningMachine:
    """Return the IBM i LearningMachine for ``config``.

    Every agent and team should call this with no arguments: that returns
    the one shared, named machine (memoized, so every caller and the
    registry hold the same instance). Pass a custom ``config`` only when a
    specific agent genuinely needs a different learning profile — that
    builds a fresh, unnamed machine owned by the caller.
    """
    if config is DEFAULT_CONFIG:
        return _shared_learning()
    return _build_learning(config, name=None)


@cache
def _shared_learning() -> LearningMachine:
    return _build_learning(DEFAULT_CONFIG, name=LEARNING_MACHINE_NAME)


def _build_learning(config: LearningConfig, *, name: str | None) -> LearningMachine:
    """Assemble a ``LearningMachine`` from a declarative config.

    Disabled stores are emitted as ``False`` to LearningMachine so they
    are never initialized and never run an extraction LLM call. When
    ``config.learning_model`` is set, it overrides the per-store model
    for every enabled store; otherwise the extraction model resolves
    lazily via ``_default_learning_model()``. The resolved model is also
    set on the machine itself so agno never binds a component's model
    into it.
    """
    ns = LEARNING_NAMESPACE
    ei = config.extra_instructions
    model = config.learning_model or _default_learning_model()

    user_profile: Any = False
    if config.enable_user_profile:
        user_profile = UserProfileConfig(
            mode=config.user_profile_mode or config.mode,
            schema=config.user_profile_schema,
            additional_instructions=ei.get("user_profile"),
            model=model,
        )

    user_memory: Any = False
    if config.enable_user_memory:
        user_memory = UserMemoryConfig(
            mode=config.user_memory_mode or config.mode,
            schema=config.user_memory_schema,
            additional_instructions=ei.get("user_memory"),
            model=model,
        )

    session_context: Any = False
    if config.enable_session_context:
        session_context = SessionContextConfig(
            mode=config.session_context_mode or config.mode,
            schema=config.session_context_schema,
            additional_instructions=ei.get("session_context"),
            model=model,
        )

    entity_memory: Any = False
    if config.enable_entity_memory:
        entity_memory = EntityMemoryConfig(
            mode=config.entity_memory_mode or config.mode,
            schema=config.entity_memory_schema,
            namespace=ns,
            additional_instructions=ei.get("entity_memory"),
            model=model,
        )

    learned_knowledge: Any = False
    knowledge_obj: Any = None
    if config.enable_learned_knowledge:
        # Deferred import: ``learning.knowledge`` constructs a PgVector on
        # first access (PEP 562 ``__getattr__``), which touches Postgres.
        # Importing inside the function keeps tier-1 unit tests infra-free.
        from learning.knowledge import ibmi_knowledge

        knowledge_obj = ibmi_knowledge
        learned_knowledge = LearnedKnowledgeConfig(
            mode=config.learned_knowledge_mode or config.mode,
            schema=RedactedLearnedKnowledge,
            namespace=ns,
            additional_instructions=ei.get("learned_knowledge"),
            model=model,
        )

    decision_log: Any = False
    if config.enable_decision_log:
        decision_log = DecisionLogConfig(
            mode=config.decision_log_mode or config.mode,
            additional_instructions=ei.get("decision_log"),
            model=model,
        )

    machine = LearningMachine(
        name=name,
        db=get_postgres_db(),
        model=model,
        knowledge=knowledge_obj,
        namespace=ns,
        user_profile=user_profile,
        user_memory=user_memory,
        session_context=session_context,
        entity_memory=entity_memory,
        learned_knowledge=learned_knowledge,
        decision_log=decision_log,
    )
    if config.learning_model is None:
        from agents.base import on_default

        if on_default(model):
            _on_default.append(machine)
    return machine


def follow_default_model(build: Callable[[], Any]) -> None:
    """Give every machine on the platform default ``build()``, and each of its
    store configs too (a store reads its config's model on every call).

    Runs when an admin changes the default; later machines build on the new
    one. A machine pinned by ``IXORA_LEARNING_MODEL`` or a custom config keeps
    its model.
    """
    _default_learning_model.cache_clear()
    for machine in _on_default:
        model = build()
        machine.model = model
        for field_name in _STORE_FIELDS:
            store_config: Any = getattr(machine, field_name, None)
            if hasattr(store_config, "model"):
                store_config.model = model
