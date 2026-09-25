"""The add-time probe: its request per kind, and how it reads the answer."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from providers.errors import ProviderAuthFailed, ProviderUnreachable
from providers.probe import ProbeResult, probe

URL = "http://gpu.acmedev:8000/v1"
BODY_SECRET = "the-upstream-said-something-private"


def _answer(
    status: int, body: Any = None, *, seen: list[httpx.Request] | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body if body is not None else {})

    return httpx.MockTransport(handler)


def _raising(exc: Exception) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    ("kind", "url", "target", "headers"),
    [
        (
            "anthropic",
            "https://api.anthropic.com",
            "https://api.anthropic.com/v1/models?limit=1",
            {"x-api-key": "k1", "anthropic-version": "2023-06-01"},
        ),
        (
            "openai",
            "https://api.openai.com/v1",
            "https://api.openai.com/v1/models",
            {"authorization": "Bearer k1"},
        ),
        (
            "google",
            "https://generativelanguage.googleapis.com",
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
            {"x-goog-api-key": "k1"},
        ),
        ("openai-compatible", URL, f"{URL}/models", {"authorization": "Bearer k1"}),
        (
            "custom",
            "https://api.deepseek.com",
            "https://api.deepseek.com/models",
            {"authorization": "Bearer k1"},
        ),
    ],
)
def test_the_request_of_each_kind(
    kind: str, url: str, target: str, headers: dict[str, str]
) -> None:
    seen: list[httpx.Request] = []

    probe(kind, url, "k1", transport=_answer(200, {"data": []}, seen=seen))

    (request,) = seen
    assert (request.method, str(request.url)) == ("GET", target)
    assert {k: request.headers[k] for k in headers} == headers


def test_no_authorization_header_without_a_key() -> None:
    seen: list[httpx.Request] = []

    probe("openai-compatible", URL, None, transport=_answer(200, {}, seen=seen))

    assert "authorization" not in seen[0].headers


@pytest.mark.parametrize("kind", ["anthropic", "custom"])
def test_a_builtin_or_custom_2xx_is_accepted_without_models(kind: str) -> None:
    body = {"data": [{"id": "deepseek-chat"}]}

    result = probe(kind, "https://a", "k", transport=_answer(200, body))

    assert result == ProbeResult(served_models=None, warning=None)


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize(
    "kind", ["anthropic", "openai", "google", "openai-compatible", "custom"]
)
def test_401_and_403_are_auth_failures(kind: str, status: int) -> None:
    with pytest.raises(ProviderAuthFailed) as refused:
        probe(kind, URL, "k", transport=_answer(status))

    assert refused.value.upstream_status == status


def test_a_google_400_with_an_invalid_key_is_an_auth_failure() -> None:
    body = {"error": {"status": "INVALID_ARGUMENT", "details": ["API_KEY_INVALID"]}}

    with pytest.raises(ProviderAuthFailed) as refused:
        probe("google", URL, "k", transport=_answer(400, body))

    assert refused.value.upstream_status == 400
    assert refused.value.upstream_error == "INVALID_ARGUMENT"


def test_another_google_400_is_unreachable() -> None:
    body = {"error": {"status": "FAILED_PRECONDITION"}}

    with pytest.raises(ProviderUnreachable) as refused:
        probe("google", URL, "k", transport=_answer(400, body))

    assert refused.value.upstream_status == 400


@pytest.mark.parametrize("kind", ["openai-compatible", "custom"])
@pytest.mark.parametrize("status", [404, 405])
def test_a_server_without_a_model_list_is_accepted_unchecked(
    kind: str, status: int
) -> None:
    result = probe(kind, URL, "k", transport=_answer(status))

    assert result == ProbeResult(
        served_models=None,
        warning=(
            f"{URL}/models answered HTTP {status}: the server does not list its "
            "models, so the key was not checked"
        ),
    )


def test_a_builtin_404_is_unreachable() -> None:
    with pytest.raises(ProviderUnreachable) as refused:
        probe("openai", "https://api.openai.com/v1", "k", transport=_answer(404))

    assert refused.value.upstream_status == 404
    assert str(refused.value) == "https://api.openai.com/v1/models answered HTTP 404"


def test_a_redirect_is_unreachable_and_not_followed() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})

    with pytest.raises(ProviderUnreachable) as refused:
        probe("openai-compatible", URL, "k", transport=httpx.MockTransport(handler))

    assert refused.value.upstream_status == 302
    assert len(seen) == 1


@pytest.mark.parametrize("status", [429, 500, 502])
def test_rate_limits_and_server_errors_are_unreachable(status: int) -> None:
    with pytest.raises(ProviderUnreachable) as refused:
        probe("openai-compatible", URL, "k", transport=_answer(status))

    assert str(refused.value) == f"{URL}/models answered HTTP {status}"


@pytest.mark.parametrize(
    ("exc", "name"),
    [
        (httpx.ConnectError("refused"), "ConnectError"),
        (httpx.ConnectTimeout("slow"), "ConnectTimeout"),
        (httpx.ReadTimeout("slow"), "ReadTimeout"),
    ],
)
def test_connection_errors_and_timeouts_are_unreachable(
    exc: Exception, name: str
) -> None:
    with pytest.raises(ProviderUnreachable) as refused:
        probe("openai-compatible", URL, "k", transport=_raising(exc))

    assert refused.value.upstream_status is None
    assert str(refused.value) == f"Could not reach {URL}: {name}"


@pytest.mark.parametrize(
    ("kind", "error", "expected"),
    [
        ("anthropic", {"type": "authentication_error"}, "authentication_error"),
        ("openai", {"code": "invalid_api_key", "type": "x"}, "invalid_api_key"),
        ("openai", {"code": None, "type": "insufficient_quota"}, "insufficient_quota"),
        ("openai-compatible", {"code": "bad key!"}, None),
        ("openai-compatible", {"code": "x" * 65}, None),
        ("google", {"status": "PERMISSION_DENIED"}, "PERMISSION_DENIED"),
        ("anthropic", "not an object", None),
    ],
)
def test_upstream_error_is_a_plain_token_only(
    kind: str, error: Any, expected: str | None
) -> None:
    with pytest.raises(ProviderAuthFailed) as refused:
        probe(kind, URL, "k", transport=_answer(401, {"error": error}))

    assert refused.value.upstream_error == expected


@pytest.mark.parametrize(
    ("error", "suffix"),
    [({"code": "invalid_api_key"}, " (invalid_api_key)"), ({"code": "bad key!"}, "")],
)
def test_the_auth_failure_detail_names_the_upstream_error(
    error: dict[str, str], suffix: str
) -> None:
    with pytest.raises(ProviderAuthFailed) as refused:
        probe(
            "openai",
            "https://api.openai.com/v1",
            "k",
            transport=_answer(403, {"error": error}),
        )

    assert str(refused.value) == (
        "https://api.openai.com/v1/models answered HTTP 403: the key was not "
        f"accepted{suffix}"
    )


@pytest.mark.parametrize("status", [401, 500])
def test_the_body_never_reaches_the_detail(status: int) -> None:
    body = {"error": {"message": BODY_SECRET, "code": "invalid_api_key"}}

    with pytest.raises((ProviderAuthFailed, ProviderUnreachable)) as refused:
        probe(
            "openai", "https://api.openai.com/v1", "k", transport=_answer(status, body)
        )

    assert BODY_SECRET not in str(refused.value)


def test_discovery_sorts_and_dedupes_the_ids() -> None:
    body = {"data": [{"id": "b"}, {"id": "a"}, {"id": "b"}, {"id": 3}, "x", {}]}

    result = probe("openai-compatible", URL, None, transport=_answer(200, body))

    assert result == ProbeResult(served_models=["a", "b"], warning=None)


@pytest.mark.parametrize(
    "body", [{"models": ["a"]}, [{"id": "a"}], "not json", {"data": "a"}]
)
def test_a_body_that_is_not_a_model_list_warns(body: Any) -> None:
    text = body if isinstance(body, str) else json.dumps(body)

    result = probe("openai-compatible", URL, None, transport=_answer(200, text))

    assert result == ProbeResult(
        served_models=None, warning=f"{URL}/models did not return a model list"
    )
