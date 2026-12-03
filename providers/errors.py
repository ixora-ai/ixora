"""Model provider refusals; ``providers.router`` maps each to its status and
``error_id``. Messages never carry a key or an upstream response body."""

from __future__ import annotations

from collections.abc import Sequence


class ProvidersError(Exception):
    """Base of the provider errors below."""


class InvalidProvider(ProvidersError, ValueError):
    """A bad name, a URL where none is taken or none where one is needed, a
    missing key, or nothing to change (HTTP 422 ``invalid_provider``)."""


class ProviderNotFound(ProvidersError):
    """No stored provider has the name (HTTP 404)."""


class ProviderNameReserved(ProvidersError):
    """The name is reserved: ``custom``, ``openai-compatible``, or an agno
    provider (HTTP 409)."""


class ProviderFromEnvironment(ProvidersError):
    """The instance environment holds the name (HTTP 409)."""


class ProviderNameTaken(ProvidersError):
    """A stored provider already has the name (HTTP 409)."""


class ProviderInUse(ProvidersError):
    """Catalog or environment models name the provider (HTTP 409
    ``{"models": [{"model", "source"}]}``)."""

    def __init__(self, name: str, models: Sequence[tuple[str, str]]) -> None:
        self.models = [{"model": model, "source": source} for model, source in models]
        super().__init__(
            f"Provider '{name}' is used by model(s) "
            f"{', '.join(model for model, _ in models)}. Remove those from the "
            "catalog first."
        )


class ProviderKeyRequired(ProvidersError):
    """A new URL for a provider with a key needs the key again (HTTP 400)."""


class ProviderAuthFailed(ProvidersError):
    """The provider refused the key (HTTP 400; never 401, which clients retry
    with a fresh token)."""

    def __init__(
        self, message: str, *, upstream_status: int, upstream_error: str | None
    ) -> None:
        super().__init__(message)
        self.upstream_status = upstream_status
        self.upstream_error = upstream_error


class ProviderUnreachable(ProvidersError):
    """The probe got no usable answer (HTTP 400; never 5xx, which clients
    retry, revealing the key again)."""

    def __init__(self, message: str, *, upstream_status: int | None) -> None:
        super().__init__(message)
        self.upstream_status = upstream_status
