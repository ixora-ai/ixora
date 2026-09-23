"""Admin routes for instance secrets and the vault keyring.

Instance secrets (``instance.env``) are write-only: listing returns names and
timestamps, never values. They are exported as environment variables at the
next restart (:mod:`vault.env`).
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, SecretStr

from auth.dependencies import require_admin
from auth.principals import Principal
from vault.boot import get_vault
from vault.env import INSTANCE_ENV, validate_env_name
from vault.errors import VaultError, VaultUnavailable
from vault.service import SecretRef, Vault

vault_router = APIRouter(tags=["vault"], dependencies=[Depends(require_admin)])


class SecretInfo(BaseModel):
    name: str
    created_at: datetime | None
    updated_at: datetime | None


class SecretValue(BaseModel):
    value: SecretStr = Field(min_length=1)


class VaultStatusResponse(BaseModel):
    active_key_id: str
    key_ids: list[str]
    rows_by_key_id: dict[str, int]
    secrets: int


class RotateResponse(BaseModel):
    rotated: int


def _vault() -> Vault:
    try:
        return get_vault()
    except VaultUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None


def _instance_secret(vault: Vault, name: str) -> SecretRef | None:
    return next(
        (s for s in vault.list(owner_id=None, kind=INSTANCE_ENV) if s.name == name),
        None,
    )


@vault_router.get("/secrets", response_model=list[SecretInfo])
def list_secrets(vault: Vault = Depends(_vault)) -> list[SecretInfo]:
    """Instance secrets by name; values are never returned."""
    return [
        SecretInfo(name=s.name, created_at=s.created_at, updated_at=s.updated_at)
        for s in vault.list(owner_id=None, kind=INSTANCE_ENV)
    ]


@vault_router.put("/secrets/{name}", status_code=204)
def put_secret(
    name: str,
    body: SecretValue,
    vault: Vault = Depends(_vault),
    admin: Principal = Depends(require_admin),
) -> Response:
    """Store an instance secret; it is exported as ``$name`` from the next restart."""
    try:
        validate_env_name(name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    vault.put(
        owner_id=None, kind=INSTANCE_ENV, name=name, value=body.value, actor=admin.name
    )
    return Response(status_code=204)


@vault_router.delete("/secrets/{name}", status_code=204)
def delete_secret(
    name: str,
    vault: Vault = Depends(_vault),
    admin: Principal = Depends(require_admin),
) -> Response:
    secret = _instance_secret(vault, name)
    if secret is None:
        raise HTTPException(status_code=404, detail=f"No instance secret {name}")
    vault.delete(secret.id, actor=admin.name)
    return Response(status_code=204)


@vault_router.get("/vault/status", response_model=VaultStatusResponse)
def vault_status(vault: Vault = Depends(_vault)) -> VaultStatusResponse:
    status = vault.status()
    return VaultStatusResponse(
        active_key_id=status.active_key_id,
        key_ids=status.key_ids,
        rows_by_key_id=status.rows_by_key_id,
        secrets=status.secrets,
    )


@vault_router.post("/vault/rotate", response_model=RotateResponse)
def rotate_vault(
    vault: Vault = Depends(_vault), admin: Principal = Depends(require_admin)
) -> RotateResponse:
    """Re-encrypt every secret under the active (first) key of the key file."""
    try:
        return RotateResponse(rotated=vault.rotate(actor=admin.name))
    except VaultError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
