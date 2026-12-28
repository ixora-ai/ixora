"""The auth audit trail: one ``ixora.auth_audit`` row per auth event.

Each row is written in the transaction of the change it records, so a change
that rolls back leaves no row. Recorded (``action``):

- ``sign_in``, ``sign_in.failed``: a password sign-in, and a refused one;
- ``token.refused``: a sign-in key that exists but is revoked or expired, or
  whose user is disabled, presented at ``POST /auth/token``;
- ``invite.issue``, ``reset.issue``, ``login.issue``: a one-time code issued;
  ``invite.redeem``, ``reset.redeem``, ``login.redeem``: one redeemed;
- ``role.change``, ``user.disable``, ``user.enable``, ``user.remove``;
- ``service_account.mint``: written by ``POST /auth/service-accounts`` in the
  mint transaction (:mod:`auth.sa_router`); ``service_account.revoke``: agno's
  route, recorded by :mod:`auth.caller` once agno answers 2xx; the accounts a
  disable, reset or removal revokes are in that row's ``detail``;
- ``bootstrap.register``, ``bootstrap.revoke``: the bootstrap sign-in key;
- ``mcp_tool.add``, ``mcp_tool.update``, ``mcp_tool.remove``: an agent or team
  published as an MCP tool, and ``mcp_builtin.set``: the built-in MCP tools
  turned on or off (:mod:`app.mcp_tools`).

``actor`` defaults to the request's principal; the boot records ``boot``, and
``python -m auth`` records :data:`CONTAINER_EXEC`. ``source_ip`` is the
request's client address.

Role and role-assignment changes are on agno's change trail instead
(``ai.agno_authz_audit``), written by agno's role store through
:func:`audit_sink`. The same sink writes agno's decision trail
(``ai.agno_authz_decisions``): one ``access.allowed`` or ``access.denied`` row
per authenticated request, written by agno's gates and by
:mod:`auth.caller` and :mod:`auth.decisions`. :class:`IxoraAuditSink` shapes
those rows, and :func:`prune_decisions` bounds the trail. Both trails are read
through agno's admin-only ``GET /authz/audit`` and ``GET /authz/decisions``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from functools import cache
from typing import Any

from agno.db.schemas.service_accounts import SERVICE_ACCOUNT_PRINCIPAL_PREFIX
from agno.os.authz.audit import AuditEvent, DbAuditSink
from sqlalchemy import BigInteger, Column, MetaData, Table, Text, delete, insert, select
from sqlalchemy.engine import Connection, Engine

from auth.context import client_ip, current_principal
from config import settings
from db.session import get_postgres_db
from db.tables import auth_audit

logger = logging.getLogger(__name__)

# The actor of an operator command run inside the API container.
CONTAINER_EXEC = "container-exec"
# The actor of what the boot does.
BOOT = "boot"


def record(
    conn: Connection,
    action: str,
    *,
    target: str | None = None,
    actor: str | None = None,
    via: str | None = None,
    credential_id: object = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Write one audit row on ``conn``. Without ``actor``, the request's
    principal (and its ``via``) is the actor."""
    if actor is None and (principal := current_principal.get()) is not None:
        actor, via = principal.name, principal.via
    conn.execute(
        insert(auth_audit).values(
            actor=actor,
            via=via,
            action=action,
            target=target,
            source_ip=client_ip.get(),
            credential_id=None if credential_id is None else str(credential_id),
            detail=detail,
        )
    )


# agno's reason for a person's allowed request on a route it maps to no scope.
_NO_SCOPES_REQUIRED = "no_scopes_required"
# ixora's own reason for an allowed request on a route that asks for no scope
# (:func:`auth.decisions.record_decision`); never stored.
ANY_CALLER = "any_caller"

# Rows a prune deletes per transaction, and the time between prunes.
PRUNE_BATCH = 10_000
PRUNE_INTERVAL_SECONDS = 24 * 3600


def is_passthrough(event: AuditEvent) -> bool:
    """Whether agno wrote ``event`` for an allowed request on a route it maps to
    no scope. A person's row says so in its reason; a service account's has no
    reason, so it is told from ixora's by :data:`ANY_CALLER`."""
    if event.action != "access.allowed":
        return False
    reason = event.metadata.get("reason")
    if reason == _NO_SCOPES_REQUIRED:
        return True
    return (
        reason is None
        and not event.metadata.get("required")
        and (event.actor or "").startswith(SERVICE_ACCOUNT_PRINCIPAL_PREFIX)
    )


def _shaped(event: AuditEvent) -> AuditEvent | None:
    """The decision event as ixora stores it, or ``None`` to drop it; any other
    event as it is.

    - An allowed request on a route agno maps to no scope is dropped:
      :mod:`auth.caller` records those requests itself, once each.
    - An allowed row stores no scopes (``scopes`` NULL, ``required`` stays): the
      member bundle on every row would dominate the table.
    - A denied row carries its reason in the target
      (``GET /connections (session_stale)``), which agno does not persist
      otherwise, and ``--search`` then finds it.

    A denied row's reason is consumed, so shaping an event twice changes nothing
    more.
    """
    if event.action not in ("access.allowed", "access.denied"):
        return event
    if is_passthrough(event):
        return None
    metadata = dict(event.metadata)
    if event.action == "access.allowed":
        metadata["scopes"] = None
        return replace(event, metadata=metadata)
    reason = metadata.pop("reason", None)
    target = f"{event.target} ({reason})" if reason else event.target
    return replace(event, target=target, metadata=metadata)


class IxoraAuditSink(DbAuditSink):
    """agno's database audit sink, with ixora's rules for the decision trail
    (:func:`_shaped`)."""

    def record(self, event: AuditEvent) -> None:
        if (shaped := _shaped(event)) is not None:
            super().record(shaped)

    async def arecord(self, event: AuditEvent) -> None:
        if (shaped := _shaped(event)) is not None:
            await super().arecord(shaped)


@cache
def audit_sink() -> IxoraAuditSink:
    """The audit sink on the main database, one per process: agno's role store
    writes its change trail through it, and agno's gates and ixora's
    middleware write the decision trail."""
    return IxoraAuditSink(db=get_postgres_db())


def prune_decisions(engine: Engine) -> int:
    """Delete the decision rows older than ``IXORA_AUDIT_RETENTION_DAYS``, in
    batches of :data:`PRUNE_BATCH`, each in its own transaction; returns how
    many went. agno never deletes a row, so this is the trail's only bound.
    The change trail is kept."""
    db = get_postgres_db()
    decisions = Table(
        db.authz_decisions_table_name,
        MetaData(schema=db.db_schema),
        Column("event_id", Text, primary_key=True),
        Column("created_at", BigInteger),
    )
    days = settings.auth.audit_retention_days
    cutoff = int(time.time()) - days * 86400
    expired = (
        select(decisions.c.event_id)
        .where(decisions.c.created_at < cutoff)
        .limit(PRUNE_BATCH)
    )
    total = 0
    while True:
        with engine.begin() as conn:
            deleted = conn.execute(
                delete(decisions).where(decisions.c.event_id.in_(expired))
            ).rowcount
        total += deleted
        if deleted < PRUNE_BATCH:
            break
    if total:
        logger.info("Pruned %d decision row(s) older than %d day(s)", total, days)
    return total


async def prune_decisions_daily(engine: Engine) -> None:
    """Prune the decision trail now and then every day (a lifespan task: one
    per process, never under the boot lock, and off the event loop)."""
    while True:
        try:
            await asyncio.to_thread(prune_decisions, engine)
        except Exception:
            logger.exception("Pruning the decision trail failed")
        await asyncio.sleep(PRUNE_INTERVAL_SECONDS)
