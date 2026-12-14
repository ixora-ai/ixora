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
there, so every Slack member would act as ``local``.

Who a Slack message runs as. agno verifies Slack's request signature in the
route and its middleware lets the route through; the routes are public to
ixora's caller middleware too (:data:`auth.scopes.INTERFACE_PATHS`). So the
run has no caller: :func:`auth.context.mark_interface` marks it. The mark is also written
on the authority agno built for the sender, because agno runs an Ixora
Assistant turn, and the background runs it starts, in the durable queue
worker: the ticket carries that authority, and
:func:`auth.context.interface_origin` reads the mark there. Its tool calls run on
the connections of the agent's sources, as every run's do. A run's ``user_id``
is the Slack member id. ``default_role`` names the role agno checks a member's
permissions with; Ixora Assistant, which runs other agents, needs one.

Thread follow-ups. By default a bot answers in a channel only when a message
mentions it. A bot stored with ``reply_to_thread_after_mention`` also follows
a thread where it was mentioned or has posted (agno's option of the same
name): agno quotes the recent thread to the run and gives it a ``skip_reply``
tool, so the agent may stay silent on a reply not meant for it. agno does so
only for an ``Agent`` or ``Team`` instance, which :class:`StoredAgent` passes
as. Each such reply is authorized as its sender, as a mention is. The Slack
app then needs the bot invited to the conversation and the message event and
history scope for its type: ``message.channels`` with ``channels:history``,
``message.groups`` with ``groups:history``, or ``message.mpim`` with
``mpim:history``.

Which agents. A code-defined agent or team, and Ixora Assistant, are the
objects the AgentOS holds. A manifest agent (``ixora agents apply``) is a row,
loaded for each request; :class:`StoredAgent` stands in for it and loads its
current published version, so a bot runs what the last apply or rollback made
current. Like a scheduled run, a bot's run uses what the agent's owner attached
to it, their personal toolkits included.

A Slack run does not pass ixora's HTTP middleware, so two things are done
here instead (:func:`install`): each run is logged (``slack.run``), and each
continue of a paused run (an Approve or Deny click, a cancel) holds the same
claim as a REST continue (:class:`app.run_claims.RunClaim`), so a click and an
``ixora agents continue`` of one run cannot both execute its confirmed calls.
agno runs no pre-hook on a continue, so the wrapper also refuses a continue
of a manifest agent whose sources cannot run (:func:`continue_check`), as the
run guard does for a REST continue; it posts the reason and runs nothing.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import SecretStr

from auth.context import mark_interface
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
# agno's own run_event, continue_run and cancel_paused, which :func:`install`
# wraps.
_AGNO: dict[str, Any] = {}
# The AgentOS :func:`mount` was called with, for the routes.
_AGENT_OS: Any = None


@dataclass(frozen=True)
class Bot:
    kind: TargetKind
    target_id: str
    default_role: str | None
    reply_to_thread_after_mention: bool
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
            reply_to_thread_after_mention=s.bound["reply_to_thread_after_mention"],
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
    reply_to_thread_after_mention: bool = False,
    actor: str,
) -> Bot:
    """Store the bot of ``kind`` ``target_id``, replacing the one it has."""
    name = f"{kind}:{target_id}"
    bound = {
        "kind": kind,
        "target_id": target_id,
        "default_role": default_role,
        "reply_to_thread_after_mention": reply_to_thread_after_mention,
    }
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
    return Bot(
        kind,
        target_id,
        default_role,
        reply_to_thread_after_mention,
        ref.created_at,
        ref.updated_at,
    )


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


class StoredAgent:
    """A manifest agent as a bot's agent. Every attribute but ``id`` and
    ``name`` is read from the agent's current published version, loaded as a
    run route loads it (so ``app._agent_load`` finishes it) and kept for
    :data:`FRESH_SECONDS`: one Slack message reads the agent several times.
    A run of an agent with Toolbox tools always gets an agent of its own,
    because its toolkit holds that run's Toolbox lease
    (:mod:`toolbox.runtime`)."""

    FRESH_SECONDS = 5.0
    RUNS = frozenset({"arun", "run", "acontinue_run", "continue_run"})

    def __init__(self, agent_os: Any, agent_id: str, loaded: Any) -> None:
        self.id = agent_id
        self.name = getattr(loaded, "name", None) or agent_id
        self._agent_os = agent_os
        self._loaded = (time.monotonic(), loaded)

    def _current(self) -> Any:
        at, loaded = self._loaded
        if time.monotonic() - at > self.FRESH_SECONDS:
            fresh = load_stored_agent(self._agent_os, self.id)
            if fresh is None:
                raise RuntimeError(f"Agent {self.id} is no longer published.")
            loaded = fresh
            self._loaded = (time.monotonic(), loaded)
        return loaded

    @property  # type: ignore[misc]
    def __class__(self) -> type:
        """The loaded agent's class, so agno's ``isinstance(entity, Agent)``
        checks treat this bot like a code-defined agent's: a thread follow-up
        reads the thread and may skip, and a redelivered event is not run
        twice. ``type()`` still answers ``StoredAgent``."""
        return type(self._loaded[1])

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        current = self._current()
        if name in self.RUNS:
            from toolbox.runtime import toolbox_tools

            if toolbox_tools(current) is not None:
                fresh = load_stored_agent(self._agent_os, self.id)
                if fresh is None:
                    raise RuntimeError(f"Agent {self.id} is no longer published.")
                current = fresh
        return getattr(current, name)


def load_stored_agent(agent_os: Any, agent_id: str) -> Any | None:
    """The current published version of manifest agent ``agent_id``."""
    from agno.os.utils import get_agent_by_id

    try:
        return get_agent_by_id(
            agent_id, db=agent_os.db, registry=agent_os.registry, published_only=True
        )
    except Exception as exc:  # agno raises its HTTP error for a broken config
        logger.warning("Stored agent %s could not be loaded: %s", agent_id, exc)
        return None


def is_manager(component: Any) -> bool:
    """Whether ``component`` is Ixora Assistant (agno's manager team)."""
    return _AGENT_OS is not None and component is _AGENT_OS.manager


def target(kind: TargetKind, target_id: str, agent_os: Any = None) -> Any | None:
    """The agent or team a bot answers for: a code-defined agent or team,
    Ixora Assistant (agno's manager team), or a manifest agent."""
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
    if kind == "agent":
        loaded = load_stored_agent(agent_os, target_id)
        if loaded is not None:
            return StoredAgent(agent_os, target_id, loaded)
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
                agent=component if bot.kind == "agent" else None,
                team=component if bot.kind == "team" else None,
                prefix=bot.prefix,
                token=_secret(vault, TOKEN_KIND, bot.name),
                signing_secret=_secret(vault, SIGNING_SECRET_KIND, bot.name),
                default_role=(
                    None if bot.default_role is None else role_slug(bot.default_role)
                ),
                reply_to_thread_after_mention=bot.reply_to_thread_after_mention,
            )
        except (VaultError, ValueError) as exc:
            _MOUNTED[bot.name] = f"skipped: {exc}"
            logger.error("Slack bot %s not mounted: %s", bot.name, exc)
            continue
        agent_os.interfaces.append(interface)
        INTERFACE_PATHS.update({f"{bot.prefix}/events", f"{bot.prefix}/interactions"})
        _MOUNTED[bot.name] = "mounted"
        logger.info("Slack bot %s mounted at %s", bot.name, bot.prefix)


def continue_check(agent_id: str, run_id: str) -> str | None:
    """Why a Slack continue of manifest agent ``agent_id``'s run ``run_id``
    must not run, else None: the agent's current version cannot run
    (:func:`runtime.guard.connection_refusal`), or a connection the run
    overrides is gone or its owner disabled (:func:`runtime.override.
    continue_refusal`). A Slack run carries no caller, so it never overrides;
    the row is checked all the same."""
    from runtime.agents import stored_agent
    from runtime.guard import connection_refusal
    from runtime.override import continue_refusal

    stored = stored_agent(agent_id)
    refusal = None if stored is None else connection_refusal(agent_id, stored.config)
    if refusal is None:
        refusal, _ = continue_refusal(agent_id, run_id, None, None)
    return None if refusal is None else str(refusal.detail)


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
    _AGNO.update(
        run_event=run_event, continue_run=continue_run, cancel_paused=cancel_paused
    )

    @functools.wraps(run_event)
    async def marked_run(
        event_context: Any, client: Any, ctx: Any, **kwargs: Any
    ) -> None:
        mark_interface(getattr(event_context, "authority", None), "slack")
        logger.info(
            "slack.run %s=%s run_id=%s slack_team=%s slack_user=%s channel=%s",
            ctx.entity_type,
            ctx.entity_id,
            event_context.run_id,
            event_context.team_id,
            event_context.owner,
            event_context.channel,
        )
        await _AGNO["run_event"](event_context, client, ctx, **kwargs)

    @functools.wraps(continue_run)
    async def claimed_continue(
        event_context: Any, client: Any, ctx: Any, requirements: Any, **kwargs: Any
    ) -> bool:
        mark_interface(getattr(event_context, "authority", None), "slack")
        if ctx.entity_type == "agent":
            # agno runs no pre-hook on a continue: the run check is here.
            refusal = await asyncio.to_thread(
                continue_check, ctx.entity_id, event_context.run_id
            )
            if refusal is not None:
                raise executor.DecisionRefused(refusal)
        try:
            async with RunClaim(event_context.run_id, event_context.user_id):
                logger.info(
                    "slack.continue %s=%s run_id=%s slack_user=%s",
                    ctx.entity_type,
                    ctx.entity_id,
                    event_context.run_id,
                    kwargs.get("clicker") or event_context.owner,
                )
                return await _AGNO["continue_run"](
                    event_context, client, ctx, requirements, **kwargs
                )
        except (RunClaimed, ClaimsBusy) as exc:
            raise executor.DecisionRefused(str(exc)) from None

    @functools.wraps(cancel_paused)
    async def claimed_cancel(event_context: Any, client: Any, ctx: Any) -> None:
        mark_interface(getattr(event_context, "authority", None), "slack")
        try:
            async with RunClaim(event_context.run_id, event_context.user_id):
                await _AGNO["cancel_paused"](event_context, client, ctx)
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
