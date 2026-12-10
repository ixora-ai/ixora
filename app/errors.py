"""Error-body exception handlers for a caller-supplied AgentOS app.

agno 3.0 tags the error bodies it produces with ``error_id`` / ``error_type``
(``migration_required_error``, ``schema_mismatch_error``, ...) so a client can
branch on the failure class instead of parsing ``detail``. ``AgentOS.get_app()``
installs the handlers that emit them only when it builds the FastAPI app itself
(``if not self._app_set``); ``app.main`` hands it a pre-built ``base_app``
(``app.factory.ixora_base_app``), so they never register there. Without them FastAPI's default handler answers with
a bare ``{"detail": ...}`` — dropping the identity ``AgnoHTTPException`` carries
— and any exception escaping a route comes back as a plain-text
``Internal Server Error``.

:func:`install_error_handlers` registers equivalent handlers on the base app.
``_error_body`` mirrors ``agno.os.app._error_body`` rather than importing it:
it is a private helper of that module, and its output is the wire contract
downstream clients (agentos-sdk, ixora-cli) consume.

ixora's own routes (auth, vault, connections, runtime, manifests) refuse with
:class:`ApiError` and run on :class:`ApiRoute`, which answers every refusal —
and a request body that fails validation — as ``{"detail": "<message>",
"error_id": "<code>", ...}`` whichever app mounts them. A refusal that carries an
``error_id`` also leaves it on ``request.state.error_id``, which ixora's
decision trail records as the reason (:mod:`auth.decisions`).
"""

from __future__ import annotations

import logging
import traceback
from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

logger = logging.getLogger(__name__)


class ApiError(HTTPException):
    """A refusal answered as ``{"detail", "error_id", **extra}``.

    ``extra`` holds the fields a client acts on (``agents``, ``current_version``,
    ``unbound``, …). Outside an :class:`ApiRoute` the app's HTTPException
    handler sends the same body.
    """

    def __init__(
        self,
        status_code: int,
        error_id: str,
        detail: str,
        *,
        headers: Mapping[str, str] | None = None,
        **extra: Any,
    ) -> None:
        super().__init__(status_code, detail, dict(headers) if headers else None)
        self.error_id = error_id
        self.extra = extra

    def response(self) -> JSONResponse:
        return JSONResponse(
            {"detail": self.detail, "error_id": self.error_id, **self.extra},
            status_code=self.status_code,
            headers=self.headers,
        )


# The most validation errors one 422 lists, and the most of each part of an
# error's location (a key the body chose) it repeats.
MAX_ERRORS = 20
_MAX_LOCATION_PART = 64


def _invalid_request(exc: RequestValidationError) -> ApiError:
    """One readable line per validation error: ``body.port: Input should be…``,
    for the first MAX_ERRORS of them."""
    errors = exc.errors()
    # A refusal a validator raised as its own error type (an ixora/v2
    # manifest: app.manifest.schema.refuse_v2) keeps its status and id.
    for error in errors:
        if error.get("type") == "manifest_invalid":
            return ApiError(400, "manifest_invalid", str(error["msg"]))
    problems = [
        ".".join(str(part)[:_MAX_LOCATION_PART] for part in error["loc"])
        + f": {error['msg']}"
        for error in errors[:MAX_ERRORS]
    ]
    if len(errors) > MAX_ERRORS:
        problems.append(f"and {len(errors) - MAX_ERRORS:,} more errors")
    return ApiError(422, "invalid_request", "; ".join(problems) or "Invalid request")


class ApiRoute(APIRoute):
    """Answers :class:`ApiError` (from the route or its dependencies) and request
    validation failures in the ``{"detail", "error_id"}`` shape."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def route_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except ApiError as exc:
                request.state.error_id = exc.error_id
                return exc.response()
            except RequestValidationError as exc:
                return _invalid_request(exc).response()

        return route_handler


def _error_body(detail: str, exc: BaseException) -> dict[str, Any]:
    """Build the JSON error body, carrying the error's identity when the exception has one.

    ``AgnoError`` subclasses (and ``AgnoHTTPException``, which wraps them) expose
    ``error_id`` and a type so clients can branch on the kind of failure rather
    than on ``detail`` text.
    """
    body: dict[str, Any] = {"detail": detail}
    error_id = getattr(exc, "error_id", None)
    if error_id:
        body["error_id"] = error_id
        body["error_type"] = getattr(exc, "error_type", None) or getattr(
            exc, "type", None
        )
    return body


def install_error_handlers(app: FastAPI) -> None:
    """Register the HTTPException / Exception handlers AgentOS skips on a base app.

    Call before ``create_agent_os(..., base_app=app)``; ``get_app()`` keeps the
    app's handler table intact.
    """

    @app.exception_handler(HTTPException)
    async def http_exception_handler(
        request: Request, exc: HTTPException
    ) -> JSONResponse:
        logger.error("HTTP exception: %s %s", exc.status_code, exc.detail)
        # An ApiError raised inside an agno handler keeps its shape, also when
        # agno turned it into a plain HTTPException of the same status (its
        # Company routes re-raise a PermissionError that way).
        refusal = exc if isinstance(exc, ApiError) else exc.__context__
        if isinstance(refusal, ApiError) and refusal.status_code == exc.status_code:
            request.state.error_id = refusal.error_id
            return refusal.response()
        body = _error_body(str(exc.detail), exc)
        if "error_id" in body:
            request.state.error_id = body["error_id"]
        return JSONResponse(
            status_code=exc.status_code, content=body, headers=exc.headers
        )

    @app.exception_handler(Exception)
    async def general_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled exception:\n%s", traceback.format_exc(limit=5))

        status_code = getattr(exc, "status_code", 500)
        # 4xx exceptions that carry their own status wrote their message for
        # the client; 5xx details must never echo str(exc) — unhandled server
        # errors are routinely store or driver failures whose text carries
        # connection strings, SQL fragments, and hostnames. The traceback is
        # in the server log above; the wire gets the exception type only.
        detail = (
            str(exc)
            if status_code < 500
            else f"Internal server error ({type(exc).__name__})"
        )
        return JSONResponse(
            status_code=status_code,
            content=_error_body(detail, exc),
        )
