"""Slack bots: agno's Slack interface, one bot per agent or team.

A bot is one Slack app (its bot token and signing secret) that answers for one
agent or team. An admin stores it with ``PUT /interfaces/slack/{kind}/{id}``
(``ixora interfaces add slack``). Both values are vault secrets in instance
scope, named ``<kind>:<id>``; the bot has no other row. agno mounts interfaces
only while it builds the app, so a bot added or removed applies on the next
restart.

At boot :func:`mount` builds one ``agno.os.interfaces.slack.Slack`` per stored
bot at ``/slack/<id>`` and gives it to the AgentOS before ``get_app()``. A bot
that cannot be built (its target is gone, a secret cannot be read) is skipped
and reported by :func:`statuses`; it never stops the boot. Under
``IXORA_AUTH=none`` no bot is mounted: a run with no caller is ``local``'s
there, so every Slack member would run on ``local``'s default connection.

Who a Slack message runs as. agno verifies Slack's request signature in the
route and its middleware lets the route through; the routes are public to
ixora's caller middleware too (:data:`auth.scopes.INTERFACE_PATHS`). So the
run has no caller: :data:`auth.context.interface_run` marks it, and
:func:`runtime.resolve.run_caller` answers ``None``. Its tool calls run only on
the connections the agent is bound to, as a scheduled run's do, and an unbound
slot refuses the call. Nobody's default connection is used. A run's ``user_id``
is the Slack member id. ``default_role`` names the role agno checks a member's
permissions with; Ixora Assistant, which runs other agents, needs one.

A Slack run does not pass ixora's HTTP middleware, so two things are done
here instead (:func:`install`): each run is logged (``slack.run``), and each
continue of a paused run (an Approve or Deny click, a cancel) holds the same
claim as a REST continue (:class:`app.run_claims.RunClaim`), so a click and an
``ixora agents continue`` of one run cannot both execute its confirmed calls.
"""

from __future__ import annotations

import functools
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import SecretStr

from auth.context import interface_run
from auth.roles import role_slug
from auth.scopes import INTERFACE_PATHS
from config import settings
from vault import Vault, VaultError, get_vault

logger = logging.getLogger(__name__)

TOKEN_KIND = "interface.slack.token"
SIGNING_SECRET_KIND = "interface.slack.signing_secret"

TargetKind = Literal["agent", "team"]

# An agent or team id as it appears in a route path.
_TARGET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

# What happened to each stored bot at this boot, by ``<kind>:<id>``.
_MOUNTED: dict[str, str] = {}
# The AgentOS :func:`mount` was called with, for the routes.
_AGENT_OS: Any = None


@dataclass(frozen=True)
class Bot:
    kind: TargetKind
    target_id: str
    default_role: str | None
    created_at: datetime | None
    updated_at: datetime | None

    @property
    def name(self) -> str:
        return f"{self.kind}:{self.target_id}"

    @property
    def prefix(self) -> str:
        return f"/slack/{self.target_id}"

    @property
    def status(self) -> str:
        """``mounted``, why it was skipped, or ``restart`` for a bot stored
        since the boot."""
        return _MOUNTED.get(self.name, "restart")


def valid_target_id(target_id: str) -> bool:
    return _TARGET_ID.fullmatch(target_id) is not None


def bots(vault: Vault) -> list[Bot]:
    """The stored bots: every signing secret that has its token."""
    tokens = {s.name for s in vault.list(owner_id=None, kind=TOKEN_KIND)}
    return [
        Bot(
            kind=s.bound["kind"],
            target_id=s.bound["target_id"],
            default_role=s.bound.get("default_role"),
            created_at=s.created_at,
            updated_at=s.updated_at,
        )
        for s in vault.list(owner_id=None, kind=SIGNING_SECRET_KIND)
        if s.name in tokens
    ]


def add(
    vault: Vault,
    *,
    kind: TargetKind,
    target_id: str,
    token: SecretStr,
    signing_secret: SecretStr,
    default_role: str | None,
    actor: str,
) -> Bot:
    """Store the bot of ``kind`` ``target_id``, replacing the one it has."""
    name = f"{kind}:{target_id}"
    bound = {"kind": kind, "target_id": target_id, "default_role": default_role}
    # The signing secret last: a bot exists once both are stored (bots()).
    vault.put(
        owner_id=None, kind=TOKEN_KIND, name=name, value=token, bound=bound, actor=actor
    )
    ref = vault.put(
        owner_id=None,
        kind=SIGNING_SECRET_KIND,
        name=name,
        value=signing_secret,
        bound=bound,
        actor=actor,
    )
    return Bot(kind, target_id, default_role, ref.created_at, ref.updated_at)


def remove(vault: Vault, *, kind: TargetKind, target_id: str, actor: str) -> bool:
    """Delete the bot's secrets; whether there was one."""
    name = f"{kind}:{target_id}"
    found = False
    for secret_kind in (SIGNING_SECRET_KIND, TOKEN_KIND):
        for ref in vault.list(owner_id=None, kind=secret_kind):
            if ref.name == name:
                vault.delete(ref.id, actor=actor)
                found = True
    return found


def is_manager(component: Any) -> bool:
    """Whether ``component`` is Ixora Assistant (agno's manager team)."""
    return _AGENT_OS is not None and component is _AGENT_OS.manager


def target(kind: TargetKind, target_id: str, agent_os: Any = None) -> Any | None:
    """The agent or team a bot answers for, as the AgentOS holds it: a
    code-defined agent or team, or Ixora Assistant (agno's manager team)."""
    agent_os = agent_os or _AGENT_OS
    if agent_os is None:
        return None
    if kind == "team":
        manager = agent_os.manager
        if manager is not None and manager.id == target_id:
            return manager
    for component in (agent_os.agents if kind == "agent" else agent_os.teams) or []:
        if getattr(component, "id", None) == target_id:
            return component
    return None


def _secret(vault: Vault, kind: str, name: str) -> str:
    ref = next(s for s in vault.list(owner_id=None, kind=kind) if s.name == name)
    return vault.reveal(
        ref.id, purpose="boot: mount Slack interface", instance=True
    ).get_secret_value()


def mount(agent_os: Any) -> None:
    """Give ``agent_os`` one Slack interface per stored bot. Call between
    ``AgentOS(...)`` and ``get_app()``."""
    from agno.os.interfaces.slack import Slack

    global _AGENT_OS
    _AGENT_OS = agent_os
    _MOUNTED.clear()
    try:
        vault = get_vault()
        stored = bots(vault)
    except VaultError as exc:
        logger.error("Slack bots not mounted: %s", exc)
        return
    if not stored:
        return
    if settings.auth.mode == "none":
        for bot in stored:
            _MOUNTED[bot.name] = "skipped: IXORA_AUTH=none"
        logger.error(
            "Slack bots not mounted under IXORA_AUTH=none: every Slack member "
            "would run as the local admin."
        )
        return
    install()
    for bot in stored:
        component = target(bot.kind, bot.target_id, agent_os)
        if component is None:
            _MOUNTED[bot.name] = f"skipped: no {bot.kind} {bot.target_id}"
            logger.error("Slack bot %s not mounted: no such %s", bot.name, bot.kind)
            continue
        try:
            # Always explicit: agno reads SLACK_TOKEN and SLACK_SIGNING_SECRET
            # from the environment for a value it is not given.
            interface = Slack(
                **{bot.kind: component},
                prefix=bot.prefix,
                token=_secret(vault, TOKEN_KIND, bot.name),
                signing_secret=_secret(vault, SIGNING_SECRET_KIND, bot.name),
                default_role=(
                    None if bot.default_role is None else role_slug(bot.default_role)
                ),
            )
        except (VaultError, ValueError) as exc:
            _MOUNTED[bot.name] = f"skipped: {exc}"
            logger.error("Slack bot %s not mounted: %s", bot.name, exc)
            continue
        agent_os.interfaces.append(interface)
        INTERFACE_PATHS.update({f"{bot.prefix}/events", f"{bot.prefix}/interactions"})
        _MOUNTED[bot.name] = "mounted"
        logger.info("Slack bot %s mounted at %s", bot.name, bot.prefix)


def install() -> None:
    """Mark and log each Slack run, and claim each continue (module docs).

    agno's handlers look ``run_event`` and ``cancel_paused`` up on the executor
    module when they run; its approval handlers imported ``continue_run`` by
    name, so that one is replaced on both modules."""
    from agno.os.interfaces.slack import executor, hitl

    from app.run_claims import ClaimsBusy, RunClaim, RunClaimed

    if getattr(executor.run_event, "__ixora__", False):
        return
    run_event, continue_run, cancel_paused = (
        executor.run_event,
        executor.continue_run,
        executor.cancel_paused,
    )

    @functools.wraps(run_event)
    async def marked_run(event_context: Any, client: Any, ctx: Any) -> None:
        interface_run.set("slack")
        logger.info(
            "slack.run %s=%s run_id=%s slack_team=%s slack_user=%s channel=%s",
            ctx.entity_type,
            ctx.entity_id,
            event_context.run_id,
            event_context.team_id,
            event_context.owner,
            event_context.channel,
        )
        await run_event(event_context, client, ctx)

    @functools.wraps(continue_run)
    async def claimed_continue(
        event_context: Any, client: Any, ctx: Any, requirements: Any, **kwargs: Any
    ) -> bool:
        interface_run.set("slack")
        try:
            async with RunClaim(event_context.run_id, event_context.user_id):
                logger.info(
                    "slack.continue %s=%s run_id=%s slack_user=%s",
                    ctx.entity_type,
                    ctx.entity_id,
                    event_context.run_id,
                    kwargs.get("clicker") or event_context.owner,
                )
                return await continue_run(
                    event_context, client, ctx, requirements, **kwargs
                )
        except (RunClaimed, ClaimsBusy) as exc:
            raise executor.DecisionRefused(str(exc)) from None

    @functools.wraps(cancel_paused)
    async def claimed_cancel(event_context: Any, client: Any, ctx: Any) -> None:
        interface_run.set("slack")
        try:
            async with RunClaim(event_context.run_id, event_context.user_id):
                await cancel_paused(event_context, client, ctx)
        except (RunClaimed, ClaimsBusy) as exc:
            # Another continue of the run is executing: it decides the run.
            logger.warning(
                "slack.cancel refused run_id=%s: %s", event_context.run_id, exc
            )

    marked_run.__ixora__ = True  # type: ignore[attr-defined]
    executor.run_event = marked_run  # type: ignore[assignment]
    executor.continue_run = claimed_continue  # type: ignore[assignment]
    hitl.continue_run = claimed_continue  # type: ignore[assignment]
    executor.cancel_paused = claimed_cancel  # type: ignore[assignment]
