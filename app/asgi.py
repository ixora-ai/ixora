"""Reading a request body in ASGI middleware without taking it from the app."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import unquote_plus

from python_multipart.multipart import parse_options_header
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.types import Message, Receive, Scope


async def buffered(receive: Receive) -> tuple[bytes, Receive]:
    """Read the whole request body from ``receive``.

    Returns the body and a ``receive`` for the app behind the middleware: it
    replays the messages read here, then continues with the original (so the
    app still sees a client disconnect).
    """
    messages: list[Message] = []
    while True:
        message = await receive()
        messages.append(message)
        if message["type"] != "http.request" or not message.get("more_body"):
            break
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.request")

    async def replay() -> Message:
        return messages.pop(0) if messages else await receive()

    return body, replay


async def form_field(scope: Scope, body: bytes, name: str) -> str | None:
    """The text field ``name`` of a form ``body`` (urlencoded or multipart, as
    the request's content type says), or ``None`` when it has none or is not a
    form (the app answers the malformed request itself)."""

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    try:
        async with Request(scope, receive).form() as form:
            value = form.get(name)
    except Exception:  # noqa: BLE001 — any parse failure is the app's to answer
        return None
    return value if isinstance(value, str) else None


async def form_has_file(scope: Scope, body: bytes) -> bool:
    """Whether the multipart form ``body`` carries an uploaded file."""

    async def receive() -> Message:
        return {"type": "http.request", "body": body, "more_body": False}

    try:
        async with Request(scope, receive).form() as form:
            return any(not isinstance(value, str) for _, value in form.multi_items())
    except Exception:  # noqa: BLE001 — any parse failure is the app's to answer
        return False


def json_object(body: bytes) -> dict[str, Any] | None:
    """``body`` as a JSON object, or ``None`` when it is not one (the app
    answers the malformed request itself)."""
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _part_name(part: bytes) -> bytes | None:
    """The ``name`` of one multipart part, from its ``Content-Disposition``."""
    head = part.split(b"\r\n\r\n", 1)[0]
    for line in head.split(b"\r\n"):
        key, _, value = line.partition(b":")
        if key.strip().lower() == b"content-disposition":
            return parse_options_header(value)[1].get(b"name")
    return None


def without_form_field(
    scope: Scope, body: bytes, name: str | tuple[str, ...], replay: Receive
) -> tuple[Scope, Receive]:
    """The request with the form field ``name`` (or each of several names)
    removed from its ``body``.

    ``replay`` is :func:`buffered`'s. Returns a ``scope`` whose
    ``content-length`` (when it has one) matches the new body, and a
    ``receive`` that sends the new body, then what ``replay`` sends after the
    original body (a disconnect). A body that is not a form is sent as is.
    """
    names = {name} if isinstance(name, str) else set(name)
    content_type, options = parse_options_header(
        Headers(scope=scope).get("content-type")
    )
    if content_type == b"multipart/form-data" and b"boundary" in options:
        delimiter = b"--" + options[b"boundary"]
        head, *parts = body.split(delimiter)
        encoded = {n.encode() for n in names}
        kept = [part for part in parts if _part_name(part) not in encoded]
        body = delimiter.join([head, *kept])
    elif content_type == b"application/x-www-form-urlencoded":
        body = b"&".join(
            pair
            for pair in body.split(b"&")
            if unquote_plus(pair.split(b"=", 1)[0].decode("latin-1")) not in names
        )
    headers = [
        (key, str(len(body)).encode() if key == b"content-length" else value)
        for key, value in scope["headers"]
    ]
    sent = False

    async def receive() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        while (message := await replay())["type"] == "http.request":
            pass  # the original body
        return message

    return {**scope, "headers": headers}, receive
