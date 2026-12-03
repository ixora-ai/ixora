"""Chat interfaces: the bots that let people message an agent or team from a
chat application. Slack is the one there is (:mod:`interfaces.slack`)."""

from interfaces.router import interfaces_router

__all__ = ["interfaces_router"]
