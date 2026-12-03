"""One request-body limit for the whole API: 413 before the body is buffered.

FastAPI reads and parses a route's whole body before any dependency runs, the
login rate limit included, and uvicorn sets no limit. So
:class:`BodyLimitMiddleware` refuses a body larger than its route's allowance
(:data:`ALLOWANCES`, else :data:`DEFAULT_ALLOWANCE`): at once when the
``Content-Length`` says so, and otherwise as soon as the bytes ``receive``
delivers pass it, which covers a chunked body. It takes at most one chunk past
the allowance from the client. From there, reading the body raises in whatever
layer reads it, so no layer gets a cut body that looks complete, and whatever
the app answers is replaced by the refusal, ``413 request_too_large``.

:func:`install_body_limit` puts it just inside CORS, so the browser UI can read
the 413, and so outside agno's auth: a body is limited before anything reads
it, whether the caller is signed in or not.
"""

from __future__ import annotations

import logging
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from agno.os.middleware.jwt import AuthMiddleware
from app.errors import ApiError

logger = logging.getLogger(__name__)

KIB = 1024
MIB = 1024 * KIB
DEFAULT_ALLOWANCE = 1 * MIB
# (method, path) -> bytes. In a path, ``*`` is one segment and ``**`` one or
# more; the longest matching path wins. Paths are matched as the client sent
# them (this runs outside the routing middleware), with no trailing slash.
ALLOWANCES: dict[tuple[str, str], int] = {
    # A name, a password and a code.
    ("POST", "/auth/login"): 16 * KIB,
    # A bundle's files may hold 1 MiB of text (app.manifest.bundle) and the
    # skills store's 1 MiB (skills.store). JSON escaping grows printable text
    # by up to three times (non-ASCII written as \uXXXX), control characters
    # by six. F20 relies on this limit: its routes have no check of their own.
    ("POST", "/manifests:apply"): 4 * MIB,
    ("POST", "/manifests:diff"): 4 * MIB,
    ("PUT", "/agents/*/bindings"): 4 * MIB,
    ("POST", "/connections/**/explore"): 4 * MIB,
    ("POST", "/skills"): 4 * MIB,
    # Multipart uploads: run attachments and knowledge files, at the size a
    # member's knowledge URL may fetch (knowledge.guard._MAX_FILE_BYTES).
    ("POST", "/agents/*/runs"): 32 * MIB,
    ("POST", "/teams/*/runs"): 32 * MIB,
    ("POST", "/knowledge/content"): 32 * MIB,
}


def _pattern(path: str) -> re.Pattern[str]:
    parts = (re.escape(part) for part in path.split("/"))
    return re.compile(
        "/".join(
            "[^/]+(?:/[^/]+)*" if p == r"\*\*" else "[^/]+" if p == r"\*" else p
            for p in parts
        )
    )


_RULES = sorted(
    (
        (method, len(path), _pattern(path), size)
        for (method, path), size in ALLOWANCES.items()
    ),
    key=lambda rule: -rule[1],
)


def allowance(method: str, path: str) -> int:
    """The most bytes a ``method`` request to ``path`` may send."""
    path = path.rstrip("/") or "/"
    for rule_method, _, pattern, size in _RULES:
        if rule_method == method and pattern.fullmatch(path):
            return size
    return DEFAULT_ALLOWANCE


class _TooLarge(ApiError):
    def __init__(self, limit: int) -> None:
        super().__init__(
            413,
            "request_too_large",
            f"The request body is larger than this route accepts ({limit} bytes).",
        )


class BodyLimitMiddleware:
    """Refuses a request body larger than its route's :func:`allowance`."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        root = scope.get("root_path", "")
        if root and path.startswith(root):
            path = path[len(root) :]
        limit = allowance(scope["method"], path)
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            await _TooLarge(limit).response()(scope, receive, send)
            return

        received = 0
        cut = False  # the body passed the limit
        started = False

        async def limited() -> Message:
            nonlocal received, cut
            if not cut:
                message = await receive()
                if message["type"] != "http.request":
                    return message
                received += len(message.get("body", b""))
                if received <= limit:
                    return message
                cut = True
            # The reader fails here: a middleware that buffers the body stops
            # before calling the app, and a route never runs on part of it.
            raise _TooLarge(limit)

        async def watched(message: Message) -> None:
            nonlocal started
            if cut and not started:
                return  # the app's answer to the failed read; the 413 replaces it
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited, watched)
        except Exception as exc:
            if not cut:
                raise
            if not _refusal(exc):  # the app failed some other way after the cut
                _warn(
                    scope["method"], path, limit, f"the app raised {type(exc).__name__}"
                )
        if cut and started:
            _warn(scope["method"], path, limit, "the response had started")
        elif cut:
            await _TooLarge(limit).response()(scope, receive, send)


def _refusal(exc: BaseException) -> bool:
    """Whether ``exc`` is only the cut's own :class:`_TooLarge`."""
    if isinstance(exc, BaseExceptionGroup):
        return all(_refusal(inner) for inner in exc.exceptions)
    return isinstance(exc, _TooLarge)


def _warn(method: str, path: str, limit: int, what: str) -> None:
    # Never the body or a header; the path quoted, so it cannot break the line.
    logger.warning(
        "body limit: %s %r was cut at %d bytes and %s", method, path, limit, what
    )


def install_body_limit(app: FastAPI) -> None:
    """Put :class:`BodyLimitMiddleware` just inside CORS, after
    :func:`app.cors.restore_cors` has placed CORS. Stops the boot when there is
    no single CORS middleware or agno's auth is not inside it."""
    stack = app.user_middleware
    cors = [i for i, m in enumerate(stack) if m.cls is CORSMiddleware]
    auth = [
        i
        for i, m in enumerate(stack)
        if isinstance(m.cls, type) and issubclass(m.cls, AuthMiddleware)
    ]
    if len(cors) != 1 or any(i < cors[0] for i in auth):
        raise RuntimeError(
            "app.body_limit: expected one CORS middleware outside agno's auth; "
            f"found the middleware {[getattr(m.cls, '__name__', m.cls) for m in stack]}"
        )
    stack.insert(cors[0] + 1, Middleware(BodyLimitMiddleware))
    app.middleware_stack = None
