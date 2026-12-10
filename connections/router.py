"""``/connections`` routes: stored database connections (IBM i and every
MCP Toolbox source type).

Every route needs a principal. A connection is *personal* (its owner's) or
*instance* (every member reads, checks and explores it; admins add, change
and remove it). A member lists their personal connections and every instance
one; an admin lists everyone's, agent-owned ones included, with ``?all=true``.
``?type`` and ``?scope`` narrow the list. ``{ref}`` is an id, a name (the
caller's personal connection, else the instance one; ``?scope`` picks), or
``<owner>/<name>`` for an admin. An agent-owned connection (an ixora/v3
agent's inline source) is named by its id and changes only through
``ixora agents apply``: update and remove answer ``connection_managed`` (409).

Every route that returns a connection returns its view (:class:`ConnectionView`):
the document with ``${NAME}`` references, the names of its secrets (never
their values), and the agents that use it among those the caller may read. A
credential written as literal text in a document is shown only to the
connection's owner (an admin for an instance connection); everyone else sees
``***``.

``/connections:default`` reads (``GET``), sets (``PUT {"connection": ref}``),
and clears (``DELETE``) the caller's own default connection, a personal IBM i
one; the first such connection a principal adds while they have none becomes
it.

Refusals answer ``{"detail", "error_id"}`` plus ``agents`` (in use),
``agent`` (agent-owned), ``names`` (secrets), or ``expected``/``actual``
(certificate mismatch). A stored value that no longer decrypts is
``credential_unreadable`` (409). A sign-on (add, check, update; IBM i or
Toolbox) the service holds is ``rate_limited`` (429).

``POST /{ref}/explore`` reads an IBM i connection read-only
(:mod:`connections.explore`); explore on any other type answers
``explore_op_unsupported`` (400).
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.errors import ApiError, ApiRoute
from auth.dependencies import current_principal
from auth.principals import Principal
from auth.scopes import readable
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

    name: str = Field(min_length=1)
    scope: str = "personal"
    document: dict[str, Any]
    secrets: dict[str, SecretStr] = {}


class DefaultBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection: str = Field(min_length=1, description="Connection name or id.")


class UpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any] | None = None
    secrets: dict[str, SecretStr] = {}


class AgentRef(BaseModel):
    id: str
    source: str


class IbmiProfile(BaseModel):
    """What the IBM i reported at the last sign-on."""

    system_name: str | None
    release: str | None
    special_authorities: list[str]
    group_profile: str | None


class ConnectionView(BaseModel):
    """A connection as a caller sees it: no secret values."""

    id: str
    name: str
    type: str
    scope: str
    owner: str
    agent: AgentRef | None
    access: str
    document: dict[str, Any]
    secrets: list[str]
    ibmi: IbmiProfile | None
    used_by: list[str]
    # The owner's default connection (a personal IBM i one).
    is_default: bool
    credential_version: int
    created_at: datetime
    updated_at: datetime
    last_checked_at: datetime | None
    last_used_at: datetime | None


class Replaced(BaseModel):
    agents: list[str]
    processes: int
    agents_kept_narrow: list[str]


class UpdatedView(ConnectionView):
    replaced: Replaced


class CheckResult(BaseModel):
    ok: bool
    type: str
    checked_at: datetime | None
    ibmi: IbmiProfile | None


def _profile(conn: Connection) -> IbmiProfile | None:
    if conn.type != "ibmi":
        return None
    return IbmiProfile(
        system_name=conn.system_name,
        release=conn.release,
        special_authorities=conn.special_authorities,
        group_profile=conn.group_profile,
    )


def _reads_literals(conn: Connection, principal: Principal) -> bool:
    """Who sees a credential written as literal text: the owner of a
    personal or agent-owned connection, an admin for an instance one."""
    if conn.scope == "instance":
        return principal.is_admin
    return conn.owner_id == principal.id


def _view(conn: Connection, request: Request, principal: Principal) -> ConnectionView:
    from sources.service import masked_config

    document = conn.document()
    if not _reads_literals(conn, principal):
        document = masked_config(document)
    used_by = get_connections_service().used_by(conn.id)
    allowed = readable(getattr(request.state, "scopes", None) or [], "agents")
    if "*" not in allowed:
        used_by = [a for a in used_by if a in allowed]
    return ConnectionView(
        id=str(conn.id),
        name=conn.name,
        type=conn.type,
        scope=conn.scope,
        owner=conn.owner,
        agent=(
            None
            if conn.agent_id is None
            else AgentRef(id=conn.agent_id, source=conn.agent_source or "")
        ),
        access=conn.access,
        document=document,
        secrets=conn.secret_names(),
        ibmi=_profile(conn),
        used_by=used_by,
        is_default=conn.is_default,
        credential_version=conn.credential_version,
        created_at=conn.created_at,
        updated_at=conn.updated_at,
        last_checked_at=conn.last_checked_at,
        last_used_at=conn.last_used_at,
    )


def _scope(scope: str | None) -> str | None:
    if scope is not None and scope not in ("personal", "instance"):
        raise InvalidConnection("scope must be personal or instance")
    return scope


@connections_router.post("/probe", response_model=CertificateInfo)
async def probe_certificate(
    body: ProbeBody, principal: Principal = Depends(current_principal)
) -> CertificateInfo:
    """The TLS certificate the host's Mapepire daemon presents, to confirm
    before ``POST /connections`` pins it."""
    return await get_connections_service().probe_certificate(
        body.host, body.port, person=principal.name
    )


@connections_router.post("", status_code=201, response_model=ConnectionView)
def add_connection(
    body: AddBody, request: Request, principal: Principal = Depends(current_principal)
) -> ConnectionView:
    """Check the document, sign on with it, then store the connection. A
    personal IBM i connection becomes the caller's default when they have
    none (``is_default``)."""
    conn = get_connections_service().add(
        principal,
        name=body.name,
        scope=body.scope,
        document=body.document,
        secrets=body.secrets,
    )
    return _view(conn, request, principal)


@connections_router.get("", response_model=list[ConnectionView])
def list_connections(
    request: Request,
    all_owners: bool = Query(False, alias="all"),
    type: str | None = Query(None),
    scope: str | None = Query(None),
    principal: Principal = Depends(current_principal),
) -> list[ConnectionView]:
    if all_owners and not principal.is_admin:
        raise ApiError(
            403,
            "admin_required",
            "Admin role required to list every owner's connections",
        )
    service = get_connections_service()
    return [
        _view(conn, request, principal)
        for conn in service.list(
            principal, all_owners=all_owners, type=type, scope=_scope(scope)
        )
    ]


@connections_router.get(":default", response_model=ConnectionView)
def get_default_connection(
    request: Request, principal: Principal = Depends(current_principal)
) -> ConnectionView:
    """The caller's default connection."""
    default = get_connections_service().default(principal)
    if default is None:
        raise ApiError(
            404,
            "no_default_connection",
            "You have no default connection. Set one: ixora connections default <name>",
        )
    return _view(default, request, principal)


@connections_router.put(":default", response_model=ConnectionView)
def set_default_connection(
    body: DefaultBody,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> ConnectionView:
    """Make one of the caller's own personal IBM i connections their default."""
    conn = get_connections_service().set_default(principal, body.connection)
    return _view(conn, request, principal)


@connections_router.delete(":default", status_code=204)
def clear_default_connection(
    principal: Principal = Depends(current_principal),
) -> Response:
    """Leave the caller without a default connection (idempotent)."""
    get_connections_service().clear_default(principal)
    return Response(status_code=204)


@connections_router.post("/{ref:path}/check", response_model=CheckResult)
def check_connection(
    ref: str,
    scope: str | None = Query(None),
    principal: Principal = Depends(current_principal),
) -> CheckResult:
    """Sign on again with the stored values; an IBM i sign-on refreshes the
    release, special authorities and group profile."""
    conn = get_connections_service().check(principal, ref, _scope(scope))
    return CheckResult(
        ok=True, type=conn.type, checked_at=conn.last_checked_at, ibmi=_profile(conn)
    )


@connections_router.post("/{ref:path}/explore")
async def explore_connection(
    ref: str,
    body: ExploreRequest,
    request: Request,
    principal: Principal = Depends(current_principal),
) -> dict[str, Any]:
    """Run one read-only exploration operation on an IBM i connection the
    caller may explore: its profile, JDBC options (access at most ``read
    call``), and library list. Statement outcomes are an Envelope (HTTP 200,
    ``ok`` true or false)."""
    return await explore(principal, ref, body.root, request.scope.get("state"))


@connections_router.get("/{ref:path}", response_model=ConnectionView)
def get_connection(
    ref: str,
    request: Request,
    scope: str | None = Query(None),
    principal: Principal = Depends(current_principal),
) -> ConnectionView:
    conn = get_connections_service().get(principal, ref, _scope(scope))
    return _view(conn, request, principal)


@connections_router.patch("/{ref:path}", response_model=UpdatedView)
def update_connection(
    ref: str,
    body: UpdateBody,
    request: Request,
    scope: str | None = Query(None),
    principal: Principal = Depends(current_principal),
) -> UpdatedView:
    """Replace the whole document, or rotate the values in ``secrets``."""
    done = get_connections_service().update(
        principal,
        ref,
        document=body.document,
        secrets=body.secrets,
        scope=_scope(scope),
    )
    view = _view(done.connection, request, principal)
    allowed = readable(getattr(request.state, "scopes", None) or [], "agents")
    shown = (
        (lambda ids: ids)
        if "*" in allowed
        else (lambda ids: [a for a in ids if a in allowed])
    )
    return UpdatedView(
        **view.model_dump(),
        replaced=Replaced(
            agents=shown(done.agents),
            processes=done.processes,
            agents_kept_narrow=shown(done.agents_kept_narrow),
        ),
    )


@connections_router.delete("/{ref:path}", status_code=204)
def remove_connection(
    ref: str,
    scope: str | None = Query(None),
    principal: Principal = Depends(current_principal),
) -> Response:
    """Delete the connection and its stored values; 409 while agents use it."""
    get_connections_service().remove(principal, ref, _scope(scope))
    return Response(status_code=204)
