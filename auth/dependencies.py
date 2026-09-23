"""FastAPI dependencies for routes that need a caller."""

from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from auth.principals import Principal


def current_principal(request: Request) -> Principal:
    """The principal the auth middleware resolved; 401 when there is none."""
    principal = getattr(request.state, "principal", None)
    if not isinstance(principal, Principal):
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return principal


def require_admin(principal: Principal = Depends(current_principal)) -> Principal:
    """The caller, who must hold the admin role; 403 otherwise."""
    if not principal.is_admin:
        raise HTTPException(status_code=403, detail="Admin role required")
    return principal
