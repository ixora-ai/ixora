"""Reading a request body in ASGI middleware without taking it from the app."""

from __future__ import annotations

import json
from typing import Any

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


def json_object(body: bytes) -> dict[str, Any] | None:
    """``body`` as a JSON object, or ``None`` when it is not one (the app
    answers the malformed request itself)."""
    try:
        value = json.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
