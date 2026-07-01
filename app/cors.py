"""CORS repair for AgentOS entry points."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware


def restore_wildcard_cors(app: FastAPI, origins: list[str]) -> None:
    """Re-assert wildcard CORS after ``AgentOS.get_app()``.

    Agno's ``get_app()`` rebuilds the CORS middleware
    (``agno.os.utils.update_cors_middleware``): it merges our configured
    origins with the default Agno domains, then drops ``"*"`` from the
    result. With the out-of-the-box ``CORS_ORIGINS=*`` that leaves only the
    Agno allowlist, so browsers block every other UI origin (e.g. the
    ixora-cli UI on http://localhost:13000). Explicit origins survive the
    merge, so only the wildcard case needs repair.

    Credentials stay disabled here: browsers reject
    ``Access-Control-Allow-Origin: *`` on credentialed requests, and the UIs
    authenticate with Authorization headers, not cookies.
    """
    if "*" not in origins:
        return

    app.user_middleware = [
        m for m in app.user_middleware if m.cls is not CORSMiddleware
    ]
    app.middleware_stack = None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["*"],
    )
