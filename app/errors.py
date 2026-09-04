"""Error-body exception handlers for a caller-supplied AgentOS app.

agno 3.0 tags the error bodies it produces with ``error_id`` / ``error_type``
(``migration_required_error``, ``schema_mismatch_error``, ...) so a client can
branch on the failure class instead of parsing ``detail``. ``AgentOS.get_app()``
installs the handlers that emit them only when it builds the FastAPI app itself
(``if not self._app_set``); ``app.main`` hands it a pre-built ``base_app``, so
they never register there. Without them FastAPI's default handler answers with
a bare ``{"detail": ...}`` — dropping the identity ``AgnoHTTPException`` carries
— and any exception escaping a route comes back as a plain-text
``Internal Server Error``.

:func:`install_error_handlers` registers equivalent handlers on the base app.
``_error_body`` mirrors ``agno.os.app._error_body`` rather than importing it:
it is a private helper of that module, and its output is the wire contract
downstream clients (agentos-sdk, ixora-cli) consume. ``app.multi_main`` needs
none of this — agno owns each mounted app there and installs its own.
"""

from __future__ import annotations

import logging
import traceback
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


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
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        logger.error("HTTP exception: %s %s", exc.status_code, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(str(exc.detail), exc),
            headers=exc.headers,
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
