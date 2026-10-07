"""FastAPI dependencies for routes that need a caller."""

from __future__ import annotations

from fastapi import Request

from app.errors import ApiError
from auth import issuer
from auth.principals import Principal, get_principal_service
from config import settings


def current_principal(request: Request) -> Principal:
    """The principal the caller middleware resolved; 401 when there is none."""
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise ApiError(
            401,
            "authentication_required",
            "Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require_person(principal: Principal, refusal: str) -> None:
    """``403 people_only`` (``refusal`` its detail) for a service account or a
    scheduled run: only a person may make the change."""
    if principal.via is not None:
        raise ApiError(403, "people_only", refusal)


def person_access_token(request: Request) -> None:
    """Token mode: 401 unless the request carries a person's access JWT whose
    sign-in key is still usable. For a route outside every AgentOS app
    (``app.multi_main``'s ``/instances``), which agno's ``AuthMiddleware``
    does not cover; service-account tokens are not accepted there."""
    if settings.auth.mode != "token":
        return
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    claims = issuer.verify(token.strip()) if scheme.lower() == "bearer" else None
    if claims is None or not get_principal_service().session(
        str(claims.get("sub", "")), str(claims.get("sid", ""))
    ):
        raise ApiError(
            401,
            "authentication_required",
            "Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
