"""``/connections`` routes: stored IBM i sign-ons.

Every route needs a principal. Members see and change their own connections;
admins also reach others' as ``<owner>/<name>`` (to read, check and remove
them) and list everyone's with ``?all=true``. Only the owner changes a
connection (``PATCH``), admins included: another owner's is
``connection_not_owned`` (403). Passwords go in and never come out.

``/connections:default`` reads (``GET``), sets (``PUT {"connection": ref}``),
and clears (``DELETE``) the caller's own default connection; the first
connection a principal adds while they have none becomes it.

A connection an ixora/v3 agent's manifest declares (``managed_by``) changes
only through ``ixora agents apply``: update, remove and set-default answer
``connection_managed`` (409, with ``agent``).

Refusals answer ``{"detail", "error_id"}`` plus ``agents`` (in use) or
``expected``/``actual`` (certificate mismatch); listing everyone's
connections without the admin role is ``admin_required`` (403). A stored
password that no longer decrypts (its row was edited outside ixora, or its key
left the keyring) is ``credential_unreadable`` (409): remove the connection and
add it again. No default is ``no_default_connection`` (404); another owner's
connection as the default is ``connection_not_owned`` (403). A sign-on (add,
check, update) the service holds is ``rate_limited`` (429): sign-ons as that
profile on that system are on hold after rejections in a row, one of the
caller's is in progress, or too many of the caller's were rejected.

``POST /{ref}/explore`` reads the IBM i as one of the caller's own connections,
read-only (:mod:`connections.explore`); another owner's is
``connection_not_owned`` (403), admins included, and a manifest SQL tool it
cannot resolve is ``manifest_invalid`` (400) or ``unknown_tool`` (422). A
caller with ``EXPLORE_REQUESTS_PER_PERSON`` explore requests open (each until
its response has been read) is ``rate_limited`` (429).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass, field
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from connections.explore import ExploreRequest, explore
from connections.service import (
    DEFAULT_PORT,
    CertificateInfo,
    CertificateMismatch,
    Connection,
    ConnectionInUse,
    ConnectionManaged,
    ConnectionNameTaken,
    ConnectionNotFound,
    ConnectionNotOwned,
    InvalidConnection,
    SignOnFailed,
    SignOnThrottled,
    get_connections_service,
)
from runtime import bindings
from vault import VaultError, VaultUnavailable

_REFUSALS: dict[type[Exception], tuple[int, str]] = {
    InvalidConnection: (422, "invalid_connection"),
    ConnectionNotFound: (404, "connection_not_found"),
    ConnectionNotOwned: (403, "connection_not_owned"),
    ConnectionNameTaken: (409, "connection_name_taken"),
    ConnectionManaged: (409, "connection_managed"),
    ConnectionInUse: (409, "connection_in_use"),
    SignOnFailed: (400, "signon_failed"),
    SignOnThrottled: (429, "rate_limited"),
    CertificateMismatch: (400, "certificate_mismatch"),
    VaultUnavailable: (503, "vault_unavailable"),
    VaultError: (409, "credential_unreadable"),
}


def _refusal(exc: Exception) -> ApiError:
    # The most specific entry: VaultUnavailable is also a VaultError.
    status, error_id = next(
        _REFUSALS[cls] for cls in type(exc).__mro__ if cls in _REFUSALS
    )
    extra: dict[str, Any] = {}
    if isinstance(exc, ConnectionInUse):
        extra["agents"] = exc.agent_ids
    elif isinstance(exc, ConnectionManaged):
        extra["agent"] = exc.agent_id
    elif isinstance(exc, CertificateMismatch):
        extra |= {"expected": exc.expected, "actual": exc.actual}
    return ApiError(status, error_id, str(exc), **extra)


class _ConnectionsRoute(ApiRoute):
    """Also answers the service's refusals with their status and body."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except tuple(_REFUSALS) as exc:
                return _refusal(exc).response()

        return route_handler


connections_router = APIRouter(
    prefix="/connections",
    tags=["connections"],
    route_class=_ConnectionsRoute,
    dependencies=[Depends(current_principal)],
)


class ProbeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str
    port: int = DEFAULT_PORT


class AddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str
    port: int = DEFAULT_PORT
    user: str
    password: SecretStr = Field(min_length=1)
    fingerprint: str
    name: str | None = None
    options: dict[str, str] | None = None


class DefaultBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection: str = Field(min_length=1, description="Connection name or id.")


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: SecretStr | None = Field(default=None, min_length=1)
    options: dict[str, str] | None = None
    unset_options: list[str] = []
    fingerprint: str | None = None


@dataclass(frozen=True)
class BoundConnection(Connection):
    """A connection and the agents whose profile slots it fills."""

    bound_agents: list[str] = field(kw_only=True)


def _with_agents(conn: Connection) -> BoundConnection:
    agents = bindings.get_bindings_service().agents_bound_to(conn.id)
    return BoundConnection(**asdict(conn), bound_agents=agents)


@connections_router.post("/probe", response_model=CertificateInfo)
async def probe_certificate(
    body: ProbeBody, principal: Principal = Depends(current_principal)
) -> CertificateInfo:
    """The TLS certificate the host's Mapepire daemon presents, to confirm
    before ``POST /connections`` pins it."""
    return await get_connections_service().probe_certificate(
        body.host, body.port, person=principal.name
    )


@connections_router.post("", status_code=201, response_model=Connection)
def add_connection(
    body: AddBody, principal: Principal = Depends(current_principal)
) -> Connection:
    """Sign on through the pinned certificate and store the connection; it
    becomes the caller's default when they have none (``is_default``)."""
    return get_connections_service().add(
        principal,
        host=body.host,
        port=body.port,
        user=body.user,
        password=body.password,
        fingerprint=body.fingerprint,
        name=body.name,
        options=body.options,
    )


@connections_router.get("", response_model=list[BoundConnection])
def list_connections(
    all_owners: bool = Query(False, alias="all"),
    principal: Principal = Depends(current_principal),
) -> list[BoundConnection]:
    if all_owners and not principal.is_admin:
        raise ApiError(
            403,
            "admin_required",
            "Admin role required to list every owner's connections",
        )
    service = get_connections_service()
    return [
        _with_agents(conn) for conn in service.list(principal, all_owners=all_owners)
    ]


@connections_router.get(":default", response_model=Connection)
def get_default_connection(
    principal: Principal = Depends(current_principal),
) -> Connection:
    """The caller's default connection."""
    default = get_connections_service().default(principal)
    if default is None:
        raise ApiError(
            404,
            "no_default_connection",
            "You have no default connection. Set one: ixora connections default <name>",
        )
    return default


@connections_router.put(":default", response_model=Connection)
def set_default_connection(
    body: DefaultBody, principal: Principal = Depends(current_principal)
) -> Connection:
    """Make one of the caller's own connections their default."""
    return get_connections_service().set_default(principal, body.connection)


@connections_router.delete(":default", status_code=204)
def clear_default_connection(
    principal: Principal = Depends(current_principal),
) -> Response:
    """Leave the caller without a default connection (idempotent)."""
    get_connections_service().clear_default(principal)
    return Response(status_code=204)


@connections_router.post("/{ref:path}/check", response_model=Connection)
def check_connection(
    ref: str, principal: Principal = Depends(current_principal)
) -> Connection:
    """Sign on again; refresh the release, special authorities, and group profile."""
    return get_connections_service().check(principal, ref)


@connections_router.post("/{ref:path}/explore")
async def explore_connection(
    ref: str,
    body: ExploreRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """Run one read-only exploration operation as one of the caller's own
    connections: its profile, JDBC options (access at most ``read call``), and
    library list. Statement outcomes are an Envelope (HTTP 200, ``ok`` true or false)."""
    return await explore(principal, ref, body.root, request.scope.get("state"))


@connections_router.get("/{ref:path}", response_model=BoundConnection)
def get_connection(
    ref: str, principal: Principal = Depends(current_principal)
) -> BoundConnection:
    return _with_agents(get_connections_service().get(principal, ref))


@connections_router.patch("/{ref:path}", response_model=Connection)
def update_connection(
    ref: str, body: UpdateBody, principal: Principal = Depends(current_principal)
) -> Connection:
    """Change the stored password, JDBC options, or pinned certificate."""
    return get_connections_service().update(
        principal,
        ref,
        password=body.password,
        options=body.options,
        unset_options=body.unset_options,
        fingerprint=body.fingerprint,
    )


@connections_router.delete("/{ref:path}", status_code=204)
def remove_connection(
    ref: str, principal: Principal = Depends(current_principal)
) -> Response:
    """Delete the connection and its stored password; 409 while agents are bound."""
    get_connections_service().remove(principal, ref)
    return Response(status_code=204)
