"""CORS setup and repair for AgentOS entry points."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


def _add_wildcard_cors(app: FastAPI) -> None:
    """Wildcard CORS that credentialed clients can use.

    ``allow_origin_regex`` makes Starlette echo the exact requesting origin
    (plus ``Vary: Origin``) on every response instead of sending a literal
    ``*``, which browsers reject whenever the request carries credentials —
    os.agno.com sends credentialed requests, so the out-of-the-box
    ``CORS_ORIGINS=*`` must echo.

    Reflecting any origin with credentials enabled is safe here: ixora has
    no cookie or session auth for a hostile page to ride — every credential
    (sign-in key, access JWT, service-account token) travels in the
    Authorization header, which browsers never attach cross-origin — so this
    grants nothing beyond what a literal ``*`` already did. Adding a cookie
    credential would end that premise.
    Deployments that need origin lockdown set an explicit CORS_ORIGINS list.
    """
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )


def add_cors(app: FastAPI, origins: list[str]) -> None:
    """Install the CORS middleware for the configured ``CORS_ORIGINS``.

    Wildcard: echo any origin with credentials enabled (see
    ``_add_wildcard_cors``). Explicit list: allow exactly those origins
    with credentials enabled. Explicit lists need no wildcard repair, but
    only ``app.main`` gets Agno's defaults merged in (``AgentOS.get_app()``
    rewrites that app in place). ``app.multi_main``'s parent app is never
    rewritten, and its CORS middleware answers preflights before any
    mounted instance — an explicit list must itself name every UI origin,
    including https://os.agno.com.
    """
    if "*" in origins:
        _add_wildcard_cors(app)
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def restore_wildcard_cors(app: FastAPI, origins: list[str]) -> None:
    """Re-assert wildcard CORS after ``AgentOS.get_app()``.

    Agno's ``get_app()`` rebuilds the CORS middleware
    (``agno.os.utils.update_cors_middleware``): it merges our configured
    origins with the default Agno domains, then drops ``"*"`` from the
    result. With the out-of-the-box ``CORS_ORIGINS=*`` that leaves only the
    Agno allowlist, so browsers block every other UI origin (e.g. the
    ixora-cli UI on http://localhost:13000). Explicit origins survive the
    merge, so only the wildcard case needs repair.
    """
    if "*" not in origins:
        return

    app.user_middleware = [
        m for m in app.user_middleware if m.cls is not CORSMiddleware
    ]
    app.middleware_stack = None
    _add_wildcard_cors(app)
