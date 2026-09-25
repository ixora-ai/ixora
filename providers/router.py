"""``/model-providers`` routes: named sign-ons to model APIs.

Admin-only by scope (``config:write``, reading the list included, since it
shows where model traffic goes). Keys go in and never come out.

``GET`` lists the environment providers (read-only, ``source: "environment"``)
and then the stored ones; ``GET /supported`` lists the custom providers (agno's
providers keyed by one API key) this image can add. ``POST`` adds a provider
after its probe accepts the key; ``PATCH`` changes its key or URL and bumps
``credential_version``; ``POST /{name}/check`` probes again with the stored
key; ``DELETE`` removes it.

Refusals answer ``{"detail", "error_id"}`` plus ``models`` (in use),
``upstream_status`` and ``upstream_error`` (the probe). A probe failure is
400, never 401 (clients retry a 401 with a fresh token) and never 5xx (clients
retry it, and each retry reveals the key again).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from providers.errors import (
    InvalidProvider,
    ProviderAuthFailed,
    ProviderFromEnvironment,
    ProviderInUse,
    ProviderKeyRequired,
    ProviderNameReserved,
    ProviderNameTaken,
    ProviderNotFound,
    ProviderUnreachable,
)
from providers.service import (
    ModelProvider,
    ProviderResult,
    SupportedProvider,
    get_providers_service,
    supported_providers,
)
from toolkits.ssrf import UrlRefused
from vault import VaultError, VaultUnavailable

_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    InvalidProvider: (422, "invalid_provider"),
    ProviderNotFound: (404, "provider_not_found"),
    ProviderNameReserved: (409, "provider_name_reserved"),
    ProviderFromEnvironment: (409, "provider_from_environment"),
    ProviderNameTaken: (409, "provider_name_taken"),
    ProviderInUse: (409, "provider_in_use"),
    UrlRefused: (400, "provider_url_refused"),
    ProviderKeyRequired: (400, "provider_key_required"),
    ProviderAuthFailed: (400, "provider_auth_failed"),
    ProviderUnreachable: (400, "provider_unreachable"),
    VaultUnavailable: (503, "vault_unavailable"),
    VaultError: (409, "credential_unreadable"),
}


def _refusal(exc: Exception) -> ApiError:
    # The most specific entry: VaultUnavailable is also a VaultError.
    status, error_id = next(
        _REFUSALS[cls] for cls in type(exc).__mro__ if cls in _REFUSALS
    )
    extra: dict[str, Any] = {}
    if isinstance(exc, ProviderInUse):
        extra["models"] = exc.models
    elif isinstance(exc, ProviderAuthFailed):
        extra |= {
            "upstream_status": exc.upstream_status,
            "upstream_error": exc.upstream_error,
        }
    elif isinstance(exc, ProviderUnreachable):
        extra["upstream_status"] = exc.upstream_status
    return ApiError(status, error_id, str(exc), **extra)


class _ProvidersRoute(ApiRoute):
    """Also answers the service's refusals with their status and body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except tuple(_REFUSALS) as exc:
                return _refusal(exc).response()

        return route_handler


providers_router = APIRouter(
    prefix="/model-providers",
    tags=["model-providers"],
    route_class=_ProvidersRoute,
    dependencies=[Depends(current_principal)],
)


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    base_url: str | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1)


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    api_key: SecretStr | None = Field(default=None, min_length=1)


@providers_router.get("", response_model=list[ModelProvider])
def list_providers() -> list[ModelProvider]:
    """The environment providers, then the stored ones."""
    return get_providers_service().list()


@providers_router.get("/supported", response_model=list[SupportedProvider])
def list_supported() -> list[SupportedProvider]:
    """The custom providers an admin can add by name with an API key."""
    return supported_providers()


@providers_router.post("", status_code=201, response_model=ProviderResult)
def add_provider(
    body: AddBody, principal: Principal = Depends(current_principal)
) -> ProviderResult:
    """Test the key against the provider, then store it."""
    return get_providers_service().add(
        principal, body.name, base_url=body.base_url, api_key=body.api_key
    )


@providers_router.patch("/{name}", response_model=ProviderResult)
def update_provider(
    name: str, body: UpdateBody, principal: Principal = Depends(current_principal)
) -> ProviderResult:
    """A new key or URL; agents use it on their next model call."""
    return get_providers_service().update(
        principal, name, base_url=body.base_url, api_key=body.api_key
    )


@providers_router.post("/{name}/check", response_model=ProviderResult)
def check_provider(
    name: str, principal: Principal = Depends(current_principal)
) -> ProviderResult:
    """Probe the provider again with its stored key."""
    return get_providers_service().check(principal, name)


@providers_router.delete("/{name}", status_code=204)
def remove_provider(
    name: str, principal: Principal = Depends(current_principal)
) -> Response:
    get_providers_service().remove(principal, name)
    return Response(status_code=204)
