"""The boot ``app.main`` runs before its first ``create_agent_os``:
schema → vault → auth → builtin skills.

First, outside ``RUNTIME_ENV=dev``, it refuses the database password ``ai``
(the old dev default): write access to the database is admin access.

After the vault check, the embedders: a warning when the stored provider the
knowledge embedder needs is missing, and one per knowledge base built with
another embedder (:mod:`knowledge.embedding_guard`). Then one warning naming
each stored component whose id agno reserves for its built-in managers, and,
after auth, one per role that lost agno's built-in components with agno 3.3.
:func:`check_scheduler_account` runs later, once AgentOS has started.

It must precede ``create_agent_os``: AgentOS creates its tables on construction
and a 3.0 PostgresDb refuses to open a table still in the 2.x shape. The schema
step also creates the ``ixora`` schema the vault and auth read next.

When several API processes boot against one database at once, concurrent ``CREATE SCHEMA``/``create_all``/``ALTER`` and
builtin-skill inserts collide. A transaction-scoped Postgres advisory lock runs
the boots one at a time: the first does the work, the others find it done.
"""

from __future__ import annotations

import logging
from typing import Any

from agno.knowledge import Knowledge
from agno.registry._reserved import MANAGER_RESOURCES, RESERVED_MANAGER_IDS
from agno.utils.log import log_warning
from sqlalchemy import text

from agents.config import SKILLS_DIR
from auth.bootstrap import bootstrap_auth
from auth.roles import SCHEDULER_ROLE, missing, ordered, role_meta, role_scopes
from auth.scopes import holds
from db import get_postgres_db
from db.engine import get_engine
from db.url import refuse_default_db_password
from db.migrate import migrate_databases
from skills import get_skills_store
from vault import check_vault_on_boot

# The advisory lock key every ixora process takes around its boot ("ixora").
BOOT_LOCK_KEY = 0x69786F7261

logger = logging.getLogger(__name__)


def warn_without_embedder_provider(knowledge_bases: list[Knowledge]) -> None:
    """Warn once per stored provider a knowledge base's embedder reads its key
    from when the store does not hold it.

    Only an embedder served by the provider store is tagged
    (``agents.base.get_embedder``); one whose provider the environment holds,
    or whose SDK reads its own variables (Ollama, Cohere, AWS Bedrock, ...),
    needs nothing stored.
    """
    from providers.refresh import TAG
    from providers.service import get_providers_service

    needed: set[str] = {
        tag
        for k in knowledge_bases
        if k.vector_db is not None
        and (tag := getattr(k.vector_db.embedder, TAG, None)) is not None
    }
    if not needed:
        return
    stored = get_providers_service().snapshot()
    for provider in sorted(needed - set(stored)):
        logger.warning(
            "No %s model provider: knowledge search and learned knowledge need "
            "it for embeddings (IXORA_EMBEDDING_MODEL). Add it with: ixora "
            "models providers add %s",
            provider,
            provider,
        )


def check_embedders() -> None:
    """The embedder checks of every knowledge base, built-in or created: the
    stored provider, then the embedder that built each vector table."""
    from knowledge.embedding_guard import check_knowledge_embedders
    from registry.databases import knowledge_entries

    knowledge_bases = knowledge_entries()
    warn_without_embedder_provider(knowledge_bases)
    check_knowledge_embedders(knowledge_bases)


def warn_reserved_component_ids() -> None:
    """Warn about each stored component whose id agno reserves for its
    built-in managers (``RESERVED_MANAGER_IDS``, even with the managers off).

    Since agno 3.2 such a component no longer loads, runs or lists: every
    route that resolves it answers with a rehydration error. An archived row
    counts too: agno refuses to enable its managers while one exists, and
    ``DELETE /components/{id}`` only archives, so the advice is a hard delete.
    """
    db = get_postgres_db()
    for component_id in sorted(RESERVED_MANAGER_IDS):
        component = db.get_component(component_id, include_deleted=True)
        if component is None:
            continue
        logger.warning(
            "Stored %s %r (%s) uses an id agno reserves for its built-in "
            "managers: agno no longer loads, runs or lists it, and refuses to "
            "enable its managers while the row exists, archived or not. "
            "Re-create it under another id and move its sessions, then remove "
            "the row for good (DELETE /components/%s only archives it): "
            'python -c "from db import get_postgres_db; '
            "get_postgres_db().delete_component('%s', hard_delete=True)\" "
            "in the API container.",
            component.get("component_type") or "component",
            component_id,
            "archived" if component.get("deleted_at") is not None else "live",
            component_id,
            component_id,
        )


def warn_roles_without_built_ins() -> None:
    """Warn about each role that reads or runs every agent or team but not
    agno's built-in ones (``MANAGER_RESOURCES``: Ixora Assistant, Platform
    Builder, Mini Agent).

    Since agno 3.3 a scope for a whole type (``agents:run``) no longer reaches
    a built-in component; each needs its own scope (``agents:miniagent:run``).
    Until a role holds it, its members cannot chat with Ixora Assistant, and
    their Routines and Tasks on Mini Agent, the default executor, are refused
    (``403``, recorded by agno as ``schedule_owner_denied``). The shipped ``member`` role gets the
    scopes from its template; a role an admin wrote is left as written, so
    the boot names it and the command that adds them.
    """
    for name in ordered(role_meta()):
        if name == SCHEDULER_ROLE:
            # Locked, and its template leaves Platform Builder out on purpose.
            continue
        held = role_scopes(name)
        lost = [
            f"{kind}:{component_id}:{action}"
            for kind, component_id in sorted(
                resource.split("/", 1) for resource in MANAGER_RESOURCES.values()
            )
            for action in ("read", "run")
            if holds(held, f"{kind}:{action}")
            and not holds(held, f"{kind}:{component_id}:{action}")
        ]
        if lost:
            logger.warning(
                "Role %s reads or runs every agent or team but not agno's "
                "built-in ones (Ixora Assistant, Platform Builder, Mini Agent): "
                "since agno 3.3 each needs its own scope. To give them back: "
                "ixora roles edit %s %s",
                name,
                name,
                " ".join(f"--add {scope}" for scope in lost),
            )


def warn_pinned_jobs(deployment_id: str | None) -> None:
    """Warn about queued or paused jobs stamped for another instance id.

    agno's worker claims only jobs stamped with its own ``deployment_id`` (or
    none), and a continue or requeue keeps the stamp, so after
    ``IXORA_SYSTEM_ID`` changes on a database the old id's jobs wait forever,
    and so does every later run in their sessions. An API process that still
    runs with the old id on the same database may claim them."""
    db = get_postgres_db()
    with get_engine().connect() as conn:
        preparer = conn.dialect.identifier_preparer
        table = (
            f"{preparer.quote_schema(db.db_schema)}.{preparer.quote(db.job_table_name)}"
        )
        if conn.execute(text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            return
        rows = conn.execute(
            text(
                f"SELECT deployment_id, count(*) FROM {table} "
                "WHERE status IN ('queued', 'paused') AND deployment_id IS NOT NULL "
                "AND deployment_id IS DISTINCT FROM :mine GROUP BY 1 ORDER BY 1"
            ),
            {"mine": deployment_id},
        ).all()
    for pinned, count in rows:
        log_warning(
            f"{count} queued or paused background run(s) are pinned to instance "
            f"id {pinned!r}, and this instance ({deployment_id or 'no IXORA_SYSTEM_ID'}) "
            f"does not claim them: they and later runs in their sessions wait "
            f"until an instance with IXORA_SYSTEM_ID={pinned} runs on this "
            "database, or until they are cancelled (GET /queue/jobs lists them)."
        )


async def check_scheduler_account(agent_os: Any) -> None:
    """Log an error when the scheduler sends its requests as the
    scheduler's service account (token mode with ``IXORA_SCHEDULER``) and
    that account is not active, or its ``scheduler`` role no longer holds
    the shipped scopes. Run it after AgentOS's startup, which creates the
    account.

    agno refuses every scheduled request while the account is not active.
    It creates the account only where no row has its name: a service account
    minted under ``scheduler-worker`` before this release, revoked or not,
    keeps it from being created. A revoked scheduler account is never
    re-created."""
    from agno.company.execution import _call

    from auth.roles import SCHEDULER_ROLE, TEMPLATES
    from auth.service_accounts import SCHEDULER_ACCOUNT

    account = getattr(agent_os, "_scheduler_account", None)
    if account is None:
        return
    # Where agno created the account: the main database.
    db = agent_os._service_account_db
    status = await account._status(db)
    if status != "active":
        row = await _call(
            db, "get_service_account_by_name", SCHEDULER_ACCOUNT, include_revoked=True
        )
        table = f"the {db.service_accounts_table_name} table"
        if row is None:
            fix = "The API did not create it: see the warnings above."
        elif row["id"] != account._id:
            fix = (
                f"Another service account holds its name: delete that row from "
                f"{table} and restart."
            )
        else:
            fix = f"Delete its row from {table} and restart: the API creates it again."
        logger.error(
            "The scheduler's service account %s is %s, so every schedule and "
            "Routine is refused. %s",
            SCHEDULER_ACCOUNT,
            status,
            fix,
        )
    template = TEMPLATES[SCHEDULER_ROLE]
    if missing(role_scopes(SCHEDULER_ROLE), template.scopes) or missing(
        template.scopes, role_scopes(SCHEDULER_ROLE)
    ):
        logger.error(
            "Role %s does not hold the scopes it ships with, so scheduled runs "
            "may be refused. Restore it: ixora roles reset %s",
            SCHEDULER_ROLE,
            SCHEDULER_ROLE,
        )


def boot() -> None:
    """Refuse the dev database password, then migrate the schema, load the
    vault, set up auth, and register the baked-in ``.skills/`` tree as builtin
    shared platform skills (idempotent by content hash) so manifests can
    reference them by name, holding the boot lock."""
    refuse_default_db_password()
    with get_engine().begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": BOOT_LOCK_KEY})
        migrate_databases()
        check_vault_on_boot()
        check_embedders()
        warn_reserved_component_ids()
        bootstrap_auth()
        warn_roles_without_built_ins()
        get_skills_store().seed_builtin(SKILLS_DIR)
