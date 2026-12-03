"""The add-time probe: one request that tells whether a provider accepts a key.

Each kind lists its models with the key (:func:`probe`). One httpx request
with a 10 s timeout, no redirects followed and no retries. The response body
is never logged or returned: a refusal carries the HTTP status, and at most
the provider's error code when it is a plain token (``upstream_error``).

- 2xx: accepted. An OpenAI-compatible server's ``{"data": [{"id"}]}`` gives
  ``served_models``; any other body gives none and a warning. A custom
  provider (agno's class, agno's URL) is probed the OpenAI way, and its
  models are not listed, as for a built-in.
- 401 or 403 (and google's 400 ``API_KEY_INVALID``): :class:`ProviderAuthFailed`.
- An OpenAI-compatible or custom 404 or 405: accepted with a warning, because
  the server does not list its models, so the key was not checked.
- Anything else, including a 3xx, a 429, a 5xx, and a connection error,
  timeout or TLS error: :class:`ProviderUnreachable`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from providers.errors import ProviderAuthFailed, ProviderUnreachable
from providers.kinds import CUSTOM, OPENAI_COMPATIBLE

TIMEOUT_SECONDS = 10.0

_UPSTREAM_ERROR = re.compile(r"^[A-Za-z_]{1,64}$")


@dataclass(frozen=True)
class ProbeResult:
    served_models: list[str] | None = None
    warning: str | None = None


def _request(
    kind: str, url: str, api_key: str | None
) -> tuple[str, dict[str, str], dict[str, str]]:
    """The endpoint, query parameters and headers of one kind's probe."""
    if kind == "anthropic":
        return (
            f"{url}/v1/models",
            {"limit": "1"},
            {"x-api-key": api_key or "", "anthropic-version": "2023-06-01"},
        )
    if kind == "google":
        return (
            f"{url}/v1beta/models",
            {"pageSize": "1"},
            {"x-goog-api-key": api_key or ""},
        )
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return f"{url}/models", {}, headers


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def upstream_error(kind: str, body: Any) -> str | None:
    """The provider's error code, when it is a plain token."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    if kind == "anthropic":
        code = error.get("type")
    elif kind == "google":
        code = error.get("status")
    else:
        code = error.get("code") or error.get("type")
    return code if isinstance(code, str) and _UPSTREAM_ERROR.match(code) else None


def served_models(body: Any) -> list[str] | None:
    """The sorted, unique model IDs of a ``{"data": [{"id": ...}]}`` body."""
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        return None
    ids = {
        item["id"]
        for item in data
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    return sorted(ids)


def probe(
    kind: str,
    url: str,
    api_key: str | None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> ProbeResult:
    """List the provider's models at ``url`` with ``api_key``; raise
    :class:`ProviderAuthFailed` or :class:`ProviderUnreachable` unless accepted."""
    endpoint, params, headers = _request(kind, url, api_key)
    try:
        with httpx.Client(
            timeout=TIMEOUT_SECONDS, follow_redirects=False, transport=transport
        ) as client:
            response = client.get(endpoint, params=params, headers=headers)
    except httpx.HTTPError as exc:
        raise ProviderUnreachable(
            f"Could not reach {url}: {type(exc).__name__}", upstream_status=None
        ) from None
    status = response.status_code
    compatible = kind == OPENAI_COMPATIBLE
    openai_style = compatible or kind == CUSTOM
    if 200 <= status < 300:
        if not compatible:
            return ProbeResult()
        models = served_models(_json(response))
        if models is None:
            return ProbeResult(warning=f"{endpoint} did not return a model list")
        return ProbeResult(served_models=models)
    if status in (401, 403) or (
        kind == "google" and status == 400 and "API_KEY_INVALID" in response.text
    ):
        code = upstream_error(kind, _json(response))
        raise ProviderAuthFailed(
            f"{endpoint} answered HTTP {status}: the key was not accepted"
            + (f" ({code})" if code else ""),
            upstream_status=status,
            upstream_error=code,
        )
    if openai_style and status in (404, 405):
        return ProbeResult(
            warning=(
                f"{endpoint} answered HTTP {status}: the server does not list its "
                "models, so the key was not checked"
            )
        )
    raise ProviderUnreachable(
        f"{endpoint} answered HTTP {status}", upstream_status=status
    )
