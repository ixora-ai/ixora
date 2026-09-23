"""Reading a request body in middleware and replaying it to the app."""

from __future__ import annotations

import pytest
from starlette.types import Message, Scope

from app.asgi import buffered, form_field, json_object


async def test_the_body_is_read_whole_and_replayed_then_receive_continues() -> None:
    sent: list[Message] = [
        {"type": "http.request", "body": b'{"endpoint": ', "more_body": True},
        {"type": "http.request", "body": b'"/agents/x/runs"}', "more_body": False},
        {"type": "http.disconnect"},
    ]
    queue = list(sent)

    async def receive() -> Message:
        return queue.pop(0)

    body, replay = await buffered(receive)

    assert body == b'{"endpoint": "/agents/x/runs"}'
    assert [await replay() for _ in range(3)] == sent


async def test_a_disconnect_before_the_end_is_replayed_too() -> None:
    sent: list[Message] = [
        {"type": "http.request", "body": b"{", "more_body": True},
        {"type": "http.disconnect"},
    ]
    queue = list(sent)

    async def receive() -> Message:
        return queue.pop(0)

    body, replay = await buffered(receive)

    assert body == b"{"
    assert [await replay(), await replay()] == sent


def test_json_object() -> None:
    assert json_object(b'{"a": 1}') == {"a": 1}
    assert json_object(b"[1]") is None
    assert json_object(b"{not json") is None
    assert json_object(b"") is None


def _scope(content_type: str) -> Scope:
    return {
        "type": "http",
        "method": "POST",
        "path": "/agents/x/runs",
        "headers": [(b"content-type", content_type.encode())],
    }


MULTIPART = (
    b"--b\r\n"
    b'Content-Disposition: form-data; name="message"\r\n\r\nhi\r\n'
    b"--b\r\n"
    b'Content-Disposition: form-data; name="version"\r\n\r\n1\r\n'
    b"--b\r\n"
    b'Content-Disposition: form-data; name="files"; filename="a.txt"\r\n'
    b"Content-Type: text/plain\r\n\r\nx\r\n"
    b"--b--\r\n"
)


@pytest.mark.parametrize(
    ("content_type", "body", "name", "value"),
    [
        ("application/x-www-form-urlencoded", b"message=hi&version=2", "version", "2"),
        ("application/x-www-form-urlencoded", b"message=hi", "version", None),
        ("multipart/form-data; boundary=b", MULTIPART, "version", "1"),
        ("multipart/form-data; boundary=b", MULTIPART, "files", None),  # a file
        ("multipart/form-data; boundary=b", b"--b\r\nnot a part", "version", None),
        ("application/json", b'{"version": 1}', "version", None),  # not a form
    ],
)
async def test_form_field(
    content_type: str, body: bytes, name: str, value: str | None
) -> None:
    assert await form_field(_scope(content_type), body, name) == value
