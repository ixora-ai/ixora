"""The boot both entry points run before their first ``create_agent_os``:
schema → vault → auth → builtin skills.

First, outside ``RUNTIME_ENV=dev``, it refuses the database password ``ai``
(the old dev default): write access to the database is admin access.

After the vault check, one warning when no ``openai`` model provider exists:
the knowledge and learned-knowledge embedder needs it.

It must precede ``create_agent_os``: AgentOS creates its tables on construction
and a 3.0 PostgresDb refuses to open a table still in the 2.x shape. The schema
step also creates the ``ixora`` schema the vault and auth read next.

Under ``IXORA_DB_ISOLATION=shared`` several API containers boot against one
database at once, and concurrent ``CREATE SCHEMA``/``create_all``/``ALTER`` and
builtin-skill inserts collide. A transaction-scoped Postgres advisory lock runs
the boots one at a time: the first does the work, the others find it done.
"""

from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.engine import make_url

from agents.config import SKILLS_DIR
from auth.bootstrap import bootstrap_auth
from config import settings
from db.engine import get_engine
from db.migrate import migrate_databases
from skills import get_skills_store
from vault import check_vault_on_boot

# The advisory lock key every ixora process takes around its boot ("ixora").
BOOT_LOCK_KEY = 0x69786F7261

logger = logging.getLogger(__name__)


def warn_without_openai() -> None:
    """Warn when ``openai`` is neither an environment nor a stored provider."""
    from providers.kinds import is_environment_provider
    from providers.service import get_providers_service

    if is_environment_provider("openai") or "openai" in (
        get_providers_service().snapshot()
    ):
        return
    logger.warning(
        "No openai model provider: knowledge search and learned knowledge need "
        "it for embeddings. Add it with: ixora models providers add openai"
    )


# The dev stack's old default password; refused outside RUNTIME_ENV=dev.
DEV_DB_PASSWORD = "ai"


def refuse_default_db_password() -> None:
    """Refuse to boot on the database password ``ai`` unless ``RUNTIME_ENV=dev``."""
    if settings.runtime.runtime_env == "dev":
        return
    if make_url(settings.database.url).password == DEV_DB_PASSWORD:
        raise RuntimeError(
            f"The database password is {DEV_DB_PASSWORD!r}, the old dev default. "
            "Set a strong DB_PASS (and change it in Postgres), or RUNTIME_ENV=dev "
            "for local development."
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
        warn_without_openai()
        bootstrap_auth()
        get_skills_store().seed_builtin(SKILLS_DIR)
