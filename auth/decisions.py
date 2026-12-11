"""agno's decision trail: the rows ixora writes where agno's gates do not.

agno records ``access.allowed`` and ``access.denied`` to the sink on
``app.state.authz_audit`` (:func:`auth.audit.audit_sink`, set by AgentOS from
``Authorization(audit=...)``) at its route gate and its MCP tool gate, for a
JWT. It writes nothing for a route it maps to no scope, for what ixora refuses
after its gate, or for a service-account request. Two writers of ixora's fill
that in, so every authenticated request has a row:

- :class:`~auth.caller.CallerMiddleware` records each request it handles when
  the response starts, with :func:`record_decision`: allowed unless the
  response is 401 or 403, and the refusal's ``error_id`` as the reason;
- :class:`UnreachedRecorder` sits outside agno's ``AuthMiddleware`` and
  records the 401 and 403 that agno answers itself for a service account it
  verified or the scheduler, which never reach the caller middleware.

A scheduler request (agno's scheduler token, :mod:`auth.service_accounts`)
also gets agno's own row: agno decides it on the scheduler account's role and
records the decision with ``sa:scheduler-worker`` as the principal (reason
``scheduler_account_allowed`` or ``scheduler_account_denied``). The caller
middleware's row for the same request names the schedule's owner as the
principal, so an allowed scheduled request has two rows: the scheduler's
dispatch and the owner's. A request agno refuses there has agno's row alone,
because agno answers before it sets ``user_id``.

Ixora Assistant's schedule tools change schedules and Routines without a
request; :mod:`app.assistant_decisions` writes their rows.

Not recorded: a request with no credential, a JWT that does not verify, and a
service-account token agno does not verify (unknown, revoked or expired), so
that nobody without a valid credential can grow the trail.

None mode has no sink: every writer here does nothing.
"""

from __future__ import annotations

from collections.abc import Sequence

from urllib.parse import unquote

from agno.db.schemas.scheduler import INTERNAL_SCHEDULER_USER_ID, SCHEDULE_OWNER_HEADER
from agno.os.authz.audit import arecord_decision, resolve_audit_sink
from starlette._utils import get_route_path
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from auth.scopes import ADMIN_SCOPE, Policy, route_policy

# ``scope["state"]`` key: a decision row exists for this request.
RECORDED = "decision_recorded"

# ``scope["state"]`` key: the schedule owner's scopes, which decided a
# scheduled request. They go on the owner's decision row only: agno leaves
# ``state["scopes"]`` empty for a scheduled request on purpose.
DECISION_SCOPES = "ixora_decision_scopes"


def bearer_token(scope: Scope) -> str | None:
    """The bearer token of the request, if it sends one."""
    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    return token.strip() or None if scheme.lower() == "bearer" else None


def required_scopes(policy: Policy) -> list[str]:
    """The scopes the route's policy asks for: none for a route any caller may
    use, the admin scope for one with no policy."""
    if policy.kind == "unmapped":
        return [ADMIN_SCOPE]
    return list(policy.scopes)


def scheduled_owner(scope: Scope) -> str | None:
    """The owner of the schedule a scheduler request fires
    (``X-Schedule-Owner``, decoded); ``None`` for any other request and for an
    unowned schedule."""
    if scope.get("state", {}).get("user_id") != INTERNAL_SCHEDULER_USER_ID:
        return None
    raw = Headers(scope=scope).get(SCHEDULE_OWNER_HEADER)
    return unquote(raw) if raw else None


async def record_decision(
    scope: Scope, *, allowed: bool, required: Sequence[str], reason: str | None = None
) -> None:
    """Write one decision row for the request in ``scope`` and mark it
    recorded. The principal, scopes and token reference come from what agno's
    middleware left on ``scope["state"]``; a scheduled request's principal is
    the schedule's owner (:func:`scheduled_owner`), and its scopes the
    owner's (:data:`DECISION_SCOPES`). A write that fails is
    logged by the sink and never refuses the request."""
    state = scope.setdefault("state", {})
    state[RECORDED] = True
    await arecord_decision(
        Request(scope),
        allowed=allowed,
        target=f"{scope['method']} {get_route_path(scope)}",
        principal=scheduled_owner(scope) or state.get("user_id"),
        required_scopes=list(required),
        scopes=state.get(DECISION_SCOPES, state.get("scopes")),
        claims=state.get("claims"),
        token=bearer_token(scope),
        reason=reason,
    )


class UnreachedRecorder:
    """Record the 401 and 403 agno answers for a service account it verified
    or the scheduler, which no gate of agno's records and the caller
    middleware never sees (a scope the account lacks, a scheduled run agno
    refuses).

    A pure ASGI middleware, added outside agno's ``AuthMiddleware``. It writes
    ``access.denied`` when the response is 401 or 403, nothing recorded the
    request yet, and agno verified a service-account token (it sets
    ``service_account_name`` only then) or the principal is the scheduler. The
    row's token reference is the first 12 hex of the token's SHA-256, which is
    the first 12 characters of the account's ``token_hash``.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or resolve_audit_sink(scope["app"]) is None:
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})

        async def recording_send(message: Message) -> None:
            if (
                message["type"] == "http.response.start"
                and message["status"] in (401, 403)
                and not state.get(RECORDED)
                and self._unreached(state)
            ):
                required = state.get("required_scopes") or required_scopes(
                    route_policy(scope["method"], get_route_path(scope))
                )
                await record_decision(scope, allowed=False, required=required)
            await send(message)

        await self.app(scope, receive, recording_send)

    @staticmethod
    def _unreached(state: dict[str, object]) -> bool:
        return (
            state.get("user_id") == INTERNAL_SCHEDULER_USER_ID
            or state.get("service_account_name") is not None
        )
