"""Give tagged models their provider's current key, on every client getter.

agno builds a model without a key and reads one when it first builds its
client, then caches the client on the model. Every model call goes through
one of those getters, whatever the run path (agents, teams, A2A, MCP, the job
queue, memory managers, the learning stores, the web-context sub-agent), so a
getter is the one place where a key change reaches every holder.

``agents.base`` tags each model whose provider is not an environment provider
(``_ixora_provider = <name>``, ``_ixora_cred = None``). :func:`install` wraps
the getters of ``Claude``, ``OpenAIChat``, ``OpenAIResponses``, ``Gemini``,
``OpenAIEmbedder`` (and so ``OpenAILikeEmbedder``) and ``GeminiEmbedder``. A
custom provider's class (agno's ``DeepSeek``, ``xAI``, ...) subclasses
``OpenAIChat`` or ``OpenAIResponses`` and keeps its getters
(:func:`providers.kinds.custom_providers` admits no other), so the same
wrappers serve it. On a tagged object, each call:

1. reads the provider's credential (:meth:`ProvidersService.credential`); no
   provider, or a key that cannot be read, raises
   :class:`~agno.exceptions.ModelAuthenticationError`;
2. when the credential's ``(id, version, name, URL)`` differs from the one the
   object was last given, sets the key and URL explicitly and drops the cached
   clients without closing them (an in-flight call finishes on the old one).
   An OpenAI model on OpenAI's own URL keeps ``base_url`` unset: agno reads
   only that as OpenAI's default endpoint;
3. for an OpenAI-compatible provider, builds the client itself with redirects
   off.

An untagged object goes straight to agno's getter. This module imports nothing
from ``db`` or ``vault`` at import time.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from agno.exceptions import ModelAuthenticationError

from providers.kinds import BUILTIN_URLS, CUSTOM, OPENAI_COMPATIBLE

TAG = "_ixora_provider"
STAMP = "_ixora_cred"
PLACEHOLDER_KEY = "sk-not-required"

_SENTINEL = "_ixora_refresh_patched"


def tag(obj: Any, provider: str) -> Any:
    """Mark ``obj`` (a model or the embedder) as served by stored provider
    ``provider``; returns it."""
    setattr(obj, TAG, provider)
    setattr(obj, STAMP, None)
    return obj


def _set_anthropic(model: Any, key: str | None, url: str) -> None:
    model.api_key = key
    model.auth_token = None
    model.client_params = {**(model.client_params or {}), "base_url": url}


def _set_openai(model: Any, key: str | None, url: str) -> None:
    model.api_key = key
    # agno sends Ixora Assistant's linked-work block, and so its finished-work
    # reports, to an OpenAI model only on its default endpoint: no base_url.
    # The built-in URL is that endpoint while OPENAI_BASE_URL is absent: the
    # OpenAI client reads the variable when it is present, even when empty.
    default = url == BUILTIN_URLS["openai"] and "OPENAI_BASE_URL" not in os.environ
    model.base_url = None if default else url


def _set_google(model: Any, key: str | None, url: str) -> None:
    model.api_key = key
    model.vertexai = False


def _set_compatible(model: Any, key: str | None, url: str) -> None:
    # Never None or "": agno's classes would read their environment variable.
    model.api_key = key or PLACEHOLDER_KEY
    model.base_url = url


def _set_embedder(embedder: Any, kind: str, key: str | None, url: str) -> None:
    """Give an embedder its provider's key and URL and drop its clients."""
    if kind == "google":
        embedder.api_key = key
        embedder.vertexai = False
        embedder.gemini_client = None
        return
    if kind == "openai":
        embedder.api_key = key
        embedder.base_url = BUILTIN_URLS["openai"]
    else:
        embedder.api_key = key or PLACEHOLDER_KEY
        embedder.base_url = url
    embedder.openai_client = None
    embedder.async_client = None


_SETTERS: dict[str, Callable[[Any, str | None, str], None]] = {
    "anthropic": _set_anthropic,
    "openai": _set_openai,
    "google": _set_google,
    OPENAI_COMPATIBLE: _set_compatible,
    CUSTOM: _set_compatible,
}


def _refresh(obj: Any, *, embedder: bool = False) -> str:
    """Bring a tagged object up to its provider's credential; returns its kind."""
    from providers.service import get_providers_service
    from vault import VaultError

    name = getattr(obj, TAG)
    try:
        cred = get_providers_service().credential(name)
    except VaultError as exc:
        raise ModelAuthenticationError(
            f"Model provider '{name}': its stored key cannot be read ({exc})",
            model_name=getattr(obj, "name", None),
        ) from None
    if cred is None:
        raise ModelAuthenticationError(
            f"Model provider '{name}' is not configured on this instance. An "
            f"admin adds it with: ixora models providers add {name}",
            model_name=getattr(obj, "name", None),
        )
    stamp = (cred.provider_id, cred.version, cred.name, cred.base_url)
    if getattr(obj, STAMP, None) != stamp:
        key = cred.api_key.get_secret_value() if cred.api_key is not None else None
        if embedder:
            _set_embedder(obj, cred.kind, key, cred.base_url)
        else:
            _SETTERS[cred.kind](obj, key, cred.base_url)
            for attr in ("client", "async_client"):
                if hasattr(obj, attr):
                    setattr(obj, attr, None)
        setattr(obj, STAMP, stamp)
    return cred.kind


def _unusable(client: Any) -> bool:
    return client is None or client.is_closed()


def _wrap(cls: type, attr: str, *, build: Callable[[Any], Any] | None) -> None:
    original = cls.__dict__[attr]

    def getter(self: Any) -> Any:
        if getattr(self, TAG, None) is None:
            return original(self)
        kind = _refresh(self)
        if build is not None and kind == OPENAI_COMPATIBLE:
            build(self)
        return original(self)

    getter.__name__ = original.__name__
    getter.__doc__ = original.__doc__
    setattr(cls, attr, getter)


def _build_sync(model: Any) -> None:
    """An OpenAI-compatible client that does not follow redirects."""
    if _unusable(model.client):
        from openai import DefaultHttpxClient, OpenAI

        params = model._get_client_params()
        params["http_client"] = DefaultHttpxClient(follow_redirects=False)
        model.client = OpenAI(**params)


def _build_async(model: Any) -> None:
    if _unusable(model.async_client):
        from openai import AsyncOpenAI, DefaultAsyncHttpxClient

        params = model._get_client_params()
        params["http_client"] = DefaultAsyncHttpxClient(follow_redirects=False)
        model.async_client = AsyncOpenAI(**params)


def _wrap_property(
    cls: type, attr: str, *, build: Callable[[Any], None] | None = None
) -> None:
    original = cls.__dict__[attr]

    def getter(self: Any) -> Any:
        if getattr(self, TAG, None) is not None:
            kind = _refresh(self, embedder=True)
            if build is not None and kind == OPENAI_COMPATIBLE:
                build(self)
        return original.fget(self)

    setattr(cls, attr, property(getter, doc=original.__doc__))


def _build_embedder_sync(embedder: Any) -> None:
    """An OpenAI-compatible embedder client that does not follow redirects."""
    if embedder.openai_client is None:
        from openai import DefaultHttpxClient, OpenAI

        embedder.openai_client = OpenAI(
            api_key=embedder.api_key,
            base_url=embedder.base_url,
            http_client=DefaultHttpxClient(follow_redirects=False),
        )


def _build_embedder_async(embedder: Any) -> None:
    if embedder.async_client is None:
        from openai import AsyncOpenAI, DefaultAsyncHttpxClient

        embedder.async_client = AsyncOpenAI(
            api_key=embedder.api_key,
            base_url=embedder.base_url,
            http_client=DefaultAsyncHttpxClient(follow_redirects=False),
        )


def install() -> None:
    """Wrap the client getters (idempotent)."""
    import agno.models.base as agno_models

    if getattr(agno_models, _SENTINEL, False):
        return
    from agno.knowledge.embedder.google import GeminiEmbedder
    from agno.knowledge.embedder.openai import OpenAIEmbedder
    from agno.models.anthropic import Claude
    from agno.models.google import Gemini
    from agno.models.openai import OpenAIChat, OpenAIResponses

    for cls in (Claude, OpenAIResponses):
        _wrap(cls, "get_client", build=None)
        _wrap(cls, "get_async_client", build=None)
    _wrap(OpenAIChat, "get_client", build=_build_sync)
    _wrap(OpenAIChat, "get_async_client", build=_build_async)
    _wrap(Gemini, "get_client", build=None)
    # OpenAILikeEmbedder (stored and custom providers) inherits these.
    _wrap_property(OpenAIEmbedder, "client", build=_build_embedder_sync)
    _wrap_property(OpenAIEmbedder, "aclient", build=_build_embedder_async)
    # GeminiEmbedder.aclient returns its client.
    _wrap_property(GeminiEmbedder, "client")
    setattr(agno_models, _SENTINEL, True)
