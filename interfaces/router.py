"""Routes for chat interface bots (:mod:`interfaces.slack`).

The caller middleware's scope map gates them with the vault scopes
(``vault:read``, ``vault:write``, ``vault:delete``), which only admins hold by
role: a bot is two instance secrets. Values are write-only. A bot added or
removed applies on the next restart; ``status`` says what this boot did.

Refusals: ``vault_unavailable`` (503), ``invalid_target`` (422),
``target_not_found`` (404), ``default_role_required`` (422),
``role_not_found``, ``interface_not_found`` (404), ``role_reserved`` (409).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from auth.roles import refuse_scheduler_role, role_exists, role_not_found
from interfaces import slack
from vault import Vault, VaultUnavailable, get_vault

interfaces_router = APIRouter(
    tags=["interfaces"], route_class=ApiRoute, dependencies=[Depends(current_principal)]
)


class SlackBot(BaseModel):
    token: SecretStr = Field(min_length=1)
    signing_secret: SecretStr = Field(min_length=1)
    # The role a Slack member's permissions are checked with. Required for
    # Ixora Assistant, which runs other agents.
    default_role: str | None = None
    # Also follow a thread where the bot was mentioned or has posted: an
    # untagged reply runs with the recent thread quoted, and the agent may
    # skip it. The Slack app needs the message event and history scope for
    # the conversation type (see interfaces.slack).
    reply_to_thread_after_mention: bool = False


class InterfaceInfo(BaseModel):
    type: Literal["slack"] = "slack"
    kind: slack.TargetKind
    target_id: str
    default_role: str | None
    reply_to_thread_after_mention: bool
    # Where the Slack app sends events and interactions: these two paths.
    events_path: str
    interactions_path: str
    # ``mounted``, ``restart`` (stored since the boot), or ``skipped: <why>``.
    status: str
    created_at: datetime | None
    updated_at: datetime | None


def _vault() -> Vault:
    try:
        return get_vault()
    except VaultUnavailable as exc:
        raise ApiError(503, "vault_unavailable", str(exc)) from None


def _info(bot: slack.Bot) -> InterfaceInfo:
    return InterfaceInfo(
        kind=bot.kind,
        target_id=bot.target_id,
        default_role=bot.default_role,
        reply_to_thread_after_mention=bot.reply_to_thread_after_mention,
        events_path=f"{bot.prefix}/events",
        interactions_path=f"{bot.prefix}/interactions",
        status=bot.status,
        created_at=bot.created_at,
        updated_at=bot.updated_at,
    )


@interfaces_router.get("/interfaces", response_model=list[InterfaceInfo])
def list_interfaces(vault: Vault = Depends(_vault)) -> list[InterfaceInfo]:
    """The stored bots; secret values are never returned."""
    return [_info(bot) for bot in slack.bots(vault)]


@interfaces_router.put(
    "/interfaces/slack/{kind}/{target_id}", response_model=InterfaceInfo
)
def put_slack_bot(
    kind: slack.TargetKind,
    target_id: str,
    body: SlackBot,
    principal: Principal = Depends(current_principal),
    vault: Vault = Depends(_vault),
) -> InterfaceInfo:
    """Store the Slack bot of an agent or team, replacing the one it has. It
    answers after the next restart."""
    if not slack.valid_target_id(target_id):
        raise ApiError(422, "invalid_target", f"{target_id!r} is not a valid id.")
    component = slack.target(kind, target_id)
    if component is None:
        raise ApiError(404, "target_not_found", f"No {kind} {target_id}.")
    if body.default_role is not None:
        if not role_exists(body.default_role):
            raise role_not_found(body.default_role)
        refuse_scheduler_role(body.default_role)
    elif slack.is_manager(component):
        raise ApiError(
            422,
            "default_role_required",
            f"{component.name} runs other agents and reads the Company, so a "
            "Slack member needs a role there. Name one: --default-role <role>.",
        )
    bot = slack.add(
        vault,
        kind=kind,
        target_id=target_id,
        token=body.token,
        signing_secret=body.signing_secret,
        default_role=body.default_role,
        reply_to_thread_after_mention=body.reply_to_thread_after_mention,
        actor=principal.name,
    )
    return _info(bot)


@interfaces_router.delete("/interfaces/slack/{kind}/{target_id}", status_code=204)
def delete_slack_bot(
    kind: slack.TargetKind,
    target_id: str,
    principal: Principal = Depends(current_principal),
    vault: Vault = Depends(_vault),
) -> Response:
    """Delete the bot's secrets. Its routes stay mounted until the next
    restart, and Slack requests keep verifying against the old signing secret
    until then."""
    if not slack.remove(vault, kind=kind, target_id=target_id, actor=principal.name):
        raise ApiError(
            404, "interface_not_found", f"No Slack bot for {kind} {target_id}."
        )
    return Response(status_code=204)
