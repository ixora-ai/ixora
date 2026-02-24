"""
Auth Dependencies
=================

FastAPI dependencies for scope-based authorization on specific routes.
"""

from __future__ import annotations

from fastapi import HTTPException, Request


def require_scope(scope: str):
    """FastAPI dependency that requires the authenticated key to have a specific scope.

    Usage::

        @router.post("/auth/keys")
        async def create_key(request: Request, _=Depends(require_scope("admin"))):
            ...
    """

    async def _check(request: Request) -> None:
        scopes: list[str] = getattr(request.state, "scopes", [])
        if "admin" in scopes:
            return  # Admin bypasses all scope checks
        if scope not in scopes:
            raise HTTPException(status_code=403, detail=f"Scope '{scope}' required")

    return _check


def require_auth(request: Request) -> None:
    """FastAPI dependency that requires the request to be authenticated.

    This is a no-op when AUTH_ENABLED is false (middleware won't set state).
    Use on routes that must always require auth regardless of global setting.
    """
    if not getattr(request.state, "authenticated", False):
        # If middleware didn't authenticate, check if auth is even enabled
        from os import getenv

        if getenv("AUTH_ENABLED", "").lower() == "true":
            raise HTTPException(status_code=401, detail="Authentication required")
