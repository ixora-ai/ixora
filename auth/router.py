"""``/auth`` routes: who am I, and access-token management.

Minting and listing tokens is for admins. A principal may revoke its own tokens;
an admin may revoke any. A new token is returned once and never again.

Refusals: ``authentication_required`` (401), ``admin_required`` (403),
``principal_conflict`` (409: another role, or disabled), ``token_not_found`` (404).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal, require_admin
from auth.principals import (
    DEFAULT_EXPIRY_DAYS,
    IssuedToken,
    Principal,
    PrincipalService,
    Role,
    TokenInfo,
    get_principal_service,
    validate_principal_name,
)
from connections.service import get_connections_service

auth_router = APIRouter(prefix="/auth", tags=["auth"], route_class=ApiRoute)


class CurrentToken(BaseModel):
    id: UUID
    label: str
    prefix: str
    expires_at: datetime | None


class Me(BaseModel):
    name: str
    role: Role
    # None when the caller holds no token (IXORA_AUTH=none, the scheduler).
    token: CurrentToken | None
    # The name of the caller's default connection, if they have one.
    default_connection: str | None


class CreateToken(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: str
    role: Role | None = None
    label: str = Field(default="cli", min_length=1, max_length=64)
    # null: the token never expires.
    expires_in_days: int | None = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=3650)

    @field_validator("user")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        return validate_principal_name(value)


@auth_router.get("/me", response_model=Me)
def me(
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> Me:
    token = None
    if principal.token_id is not None:
        info = next(
            (
                t
                for t in service.list_tokens(principal_name=principal.name)
                if t.id == principal.token_id
            ),
            None,
        )
        if info is not None:
            token = CurrentToken(
                id=info.id,
                label=info.label,
                prefix=info.prefix,
                expires_at=info.expires_at,
            )
    default = get_connections_service().default(principal)
    return Me(
        name=principal.name,
        role=principal.role,
        token=token,
        default_connection=None if default is None else default.name,
    )


@auth_router.post("/tokens", response_model=IssuedToken, status_code=201)
def create_token(
    body: CreateToken,
    admin: Principal = Depends(require_admin),
    service: PrincipalService = Depends(get_principal_service),
) -> IssuedToken:
    """Mint a token for ``user``, creating the user (default role member) if new."""
    try:
        return service.issue_token(
            body.user,
            role=body.role,
            label=body.label,
            expires_in_days=body.expires_in_days,
            created_by=admin,
        )
    except ValueError as exc:
        raise ApiError(409, "principal_conflict", str(exc)) from None


@auth_router.get(
    "/tokens", response_model=list[TokenInfo], dependencies=[Depends(require_admin)]
)
def list_tokens(
    user: str | None = None,
    service: PrincipalService = Depends(get_principal_service),
) -> list[TokenInfo]:
    """Every token's metadata, or one user's; never a token or its hash."""
    return service.list_tokens(principal_name=user)


@auth_router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(
    token_id: UUID,
    principal: Principal = Depends(current_principal),
    service: PrincipalService = Depends(get_principal_service),
) -> Response:
    allowed = principal.is_admin or any(
        t.id == token_id for t in service.list_tokens(principal_name=principal.name)
    )
    if not allowed or not service.revoke_token(token_id):
        raise ApiError(404, "token_not_found", f"No token {token_id}")
    return Response(status_code=204)
