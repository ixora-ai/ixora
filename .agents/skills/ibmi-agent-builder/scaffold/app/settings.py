"""Model factory for the IBM i agent workbench.

Every agent calls :func:`default_model` so the model id lives in exactly one
place. Override it for the whole workbench with the ``WORKBENCH_MODEL`` env
var (``provider:model_id`` form), or per agent by passing an explicit model
to the ``Agent`` constructor.

    WORKBENCH_MODEL=anthropic:claude-sonnet-4-6   # default
    WORKBENCH_MODEL=openai:gpt-4o
"""

from __future__ import annotations

from os import getenv

from agno.models.base import Model

_DEFAULT_SPEC = "anthropic:claude-sonnet-4-6"


def default_model() -> Model:
    """Return the workbench's default chat model.

    Reads ``WORKBENCH_MODEL`` (``provider:model_id``). A bare value with no
    ``:`` is treated as an Anthropic model id.
    """
    spec = getenv("WORKBENCH_MODEL", _DEFAULT_SPEC).strip()
    provider, _, model_id = spec.partition(":")
    if not model_id:
        provider, model_id = "anthropic", spec

    if provider == "anthropic":
        from agno.models.anthropic import Claude

        return Claude(id=model_id)
    if provider == "openai":
        from agno.models.openai import OpenAIChat

        return OpenAIChat(id=model_id)
    raise ValueError(
        f"Unsupported WORKBENCH_MODEL provider {provider!r} in {spec!r}; "
        "expected 'anthropic' or 'openai'."
    )
