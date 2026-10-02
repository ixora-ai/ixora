"""The auth audit trail: one ``ixora.auth_audit`` row per auth event.

Each row is written in the transaction of the change it records, so a change
that rolls back leaves no row. Recorded (``action``):

- ``sign_in``, ``sign_in.failed``: a password sign-in, and a refused one;
- ``token.refused``: a sign-in key that exists but is revoked or expired, or
  whose user is disabled, presented at ``POST /auth/token``;
- ``invite.issue``, ``reset.issue``, ``login.issue``: a one-time code issued;
  ``invite.redeem``, ``reset.redeem``, ``login.redeem``: one redeemed;
- ``role.change``, ``user.disable``, ``user.enable``, ``user.remove``;
- ``service_account.mint``, ``service_account.revoke``: through agno's routes
  (recorded after agno answers, :mod:`auth.caller`); the accounts a disable,
  reset or removal revokes are in that row's ``detail``;
- ``bootstrap.register``, ``bootstrap.revoke``: the bootstrap sign-in key.

``actor`` defaults to the request's principal; the boot records ``boot``, and
``python -m auth`` records :data:`CONTAINER_EXEC`. ``source_ip`` is the
request's client address.

Role and role-assignment changes are on agno's change trail instead
(``ai.agno_authz_audit``), written by agno's role store through
:func:`audit_sink`.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from agno.os.authz.audit import DbAuditSink
from sqlalchemy import insert
from sqlalchemy.engine import Connection

from auth.context import client_ip, current_principal
from db.session import get_postgres_db
from db.tables import auth_audit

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


@cache
def audit_sink() -> DbAuditSink:
    """agno's audit sink on the main database, one per process: agno's role
    store writes its change trail through it."""
    return DbAuditSink(db=get_postgres_db())
