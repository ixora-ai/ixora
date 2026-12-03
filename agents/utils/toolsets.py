"""External tool constructors with credential validation.

Each builder checks for required credentials and logs a warning if they are
missing, so operators can spot misconfiguration early in the startup logs.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, TypeAlias

from agno.tools import Toolkit
from agno.tools.function import Function

from agents.tools.ibmi import IBMiToolkit
from config import settings

logger = logging.getLogger(__name__)

# Union matching agno's Agent/Team ``tools`` parameter.
ToolType: TypeAlias = Toolkit | Callable[..., Any] | Function | dict[str, Any]


def slack_tools(
    *,
    include_tools: list[str] | None = None,
    exclude_tools: list[str] | None = None,
    confirm: list[str] | None = None,
) -> Toolkit | None:
    """Agno SlackTools for Slack workspace integration.

    Returns ``None`` when ``SLACK_TOKEN`` is not set so the service can start
    without Slack credentials. Pair with :func:`collect_tools` to drop the
    ``None`` from an agent's tool list in one step.

    Slack is a library-only integration with no remote handshake to defer,
    so the cleanest "missing credential" outcome is to omit it entirely
    rather than surface a runtime error later.

    ``include_tools``, ``exclude_tools`` and ``confirm`` narrow the tools the
    way agno's ``Toolkit`` does (``confirm`` is ``requires_confirmation_tools``);
    the ``slack`` built-in toolkit passes a manifest's narrowing here.
    """
    secret = settings.tools.slack_token
    if not secret:
        logger.warning("SLACK_TOKEN is not set — Slack tools will not be available.")
        return None

    from agno.tools.slack import SlackTools

    # Pass the typed setting explicitly: agno falls back to ``os.environ`` and
    # a ``.env``-only value is visible to pydantic-settings but not to agno.
    return SlackTools(
        token=secret.get_secret_value(),
        enable_send_message=True,
        enable_send_message_thread=True,
        enable_list_channels=True,
        enable_get_channel_history=True,
        include_tools=include_tools,
        exclude_tools=exclude_tools,
        requires_confirmation_tools=confirm,
    )


def collect_tools(*tools: ToolType | None) -> list[ToolType]:
    """Build a tools list, filtering out ``None`` entries from optional tools."""
    return [t for t in tools if t is not None]


def ixora_tools(
    toolset: str | list[str] | None = None,
    **kwargs: Any,
) -> IBMiToolkit:
    """Build an agent's IBM i toolset — a scoped :class:`IBMiToolkit`.

    The ``toolset`` names become the toolkit's internal **scope** (used by
    ``list_tools``/``describe_tool``/``run_tool``). The toolkit registers
    only its own fixed method surface as agent functions, so the agent's
    tool count stays small no matter how many toolsets it is granted;
    execution runs in-process over Mapepire on the connection bound to the
    calling agent's profile, else the caller's default connection.

        Simple:  ixora_tools("performance")
        Scoped:  ixora_tools(["performance", "daily_health"])

    ``include_tools`` / ``requires_confirmation_tools`` are accepted for
    source compatibility but **ignored** — the toolkit owns its method
    surface and its own HITL set (``validate_and_run_sql``, ``run_cl``,
    ``run_write_tool``).
    """
    names: list[str] = (
        [toolset] if isinstance(toolset, str) else list(toolset) if toolset else []
    )
    return IBMiToolkit(toolsets=names or None, **kwargs)
