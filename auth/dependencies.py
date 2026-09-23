"""FastAPI dependencies for routes that need a caller."""

from __future__ import annotations

from fastapi import Request

from app.errors import ApiError
from auth.principals import Principal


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
