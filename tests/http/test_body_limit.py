"""The request-body limit (``app.body_limit``), through the app ``app.main``
builds: ``create_agent_os`` in token mode, then the steps ``app.main`` takes
after ``get_app()`` in the same order, in both CORS orders (an origin list
keeps CORS inside the explore hold; ``*`` moves it outermost).

An outermost test middleware counts the body bytes the app takes from the
client, so a test can tell a body refused before it was read from one read
and then refused.
"""

from __future__ import annotations

import ast
import asyncio
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import uvicorn
import yaml
from agno.agent import Agent
from agno.os import AgentOS
from agno.run.agent import RunOutput
from agno.run.base import RunStatus
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from starlette.middleware import Middleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

import skills.router as skills_router
from app.body_limit import (
    DEFAULT_ALLOWANCE,
    BodyLimitMiddleware,
    allowance,
    install_body_limit,
)
from app.cors import restore_cors
from auth.caller import CallerMiddleware
from auth.decisions import UnreachedRecorder
from auth.principals import Principal
from connections.explore import ExploreResponseHold
from knowledge.guard import KnowledgeUrlGuardMiddleware
from skills.store import MAX_TOTAL_BYTES
from tests.http.conftest import Callers
from tests.http.test_manifest_router import db, wiring  # noqa: F401 (fixtures)
from tests.http.test_skills_router import FakeStore

KIB = 1024
MIB = 1024 * KIB
UI_ORIGIN = "http://localhost:13000"  # the build fixture's CORS origin
AGENT = "orders"
MEMBER = Principal(uuid4(), "alice", "member", False, credential_id=str(uuid4()))
ORDERS = pytest.mark.parametrize(
    "origins", [[UI_ORIGIN], ["*"]], ids=["cors-inside-the-hold", "cors-outermost"]
)


class _Counted:
    """Outermost: counts the body bytes the app takes from the client."""

    def __init__(self, app: ASGIApp, counter: dict[str, int]) -> None:
        self.app = app
        self.counter = counter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def counted() -> Message:
            message = await receive()
            if message["type"] == "http.request":
                self.counter["read"] += len(message.get("body", b""))
            return message

        await self.app(scope, counted, send)


@pytest.fixture
def main_app(
    build: Callable[..., FastAPI], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[FastAPI, dict[str, int]]]:
    """``main_app(origins)``: ``build()`` with one code agent, finished as
    ``app.main`` finishes it (the knowledge URL guard just inside the caller
    middleware, the unreached recorder, the explore hold, ``restore_cors``,
    the body limit), plus the counter."""
    monkeypatch.setattr(
        AgentOS, "_get_service_account_verifier", lambda self: callers.verifier
    )

    def _main_app(origins: list[str]) -> tuple[FastAPI, dict[str, int]]:
        app = build(agents=[Agent(id=AGENT, name=AGENT)])
        stack = app.user_middleware
        caller = next(i for i, m in enumerate(stack) if m.cls is CallerMiddleware)
        stack.insert(caller + 1, Middleware(KnowledgeUrlGuardMiddleware))
        app.state.knowledge = []
        app.add_middleware(UnreachedRecorder)
        app.add_middleware(ExploreResponseHold)
        restore_cors(app, origins)
        install_body_limit(app)
        counter = {"read": 0}
        app.user_middleware.insert(0, Middleware(_Counted, counter=counter))
        app.middleware_stack = None
        return app, counter

    return _main_app


async def _drive(
    app: ASGIApp,
    method: str,
    path: str,
    chunks: list[bytes],
    headers: list[tuple[bytes, bytes]],
) -> tuple[int, dict[str, str], bytes]:
    """Send ``chunks`` as the body with no ``Content-Length``: a chunked
    upload, as the app sees it. Returns the response's status, headers and
    body."""
    pending = list(chunks)
    done = asyncio.Event()
    sent: list[Message] = []

    async def receive() -> Message:
        if pending:
            chunk = pending.pop(0)
            return {"type": "http.request", "body": chunk, "more_body": bool(pending)}
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            done.set()

    scope: dict[str, Any] = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
        "state": {},
    }
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(
        m.get("body", b"") for m in sent if m["type"] == "http.response.body"
    )
    return (
        start["status"],
        {k.decode().lower(): v.decode() for k, v in start["headers"]},
        body,
    )


def _chunks(body: bytes, size: int = 64 * KIB) -> list[bytes]:
    return [body[i : i + size] for i in range(0, len(body), size)]


def _login(size: int) -> bytes:
    """A login body of ``size`` bytes: valid JSON, a long name."""
    head, tail = b'{"name":"', b'","password":"x"}'
    return head + b"A" * (size - len(head) - len(tail)) + tail


def _text(size: int) -> str:
    """``size`` bytes of markdown-like text with quotes, backslashes and short
    lines, which JSON escaping grows by about 14 percent."""
    line = 'Run "WRKACTJOB" for \\QSYS jobs; say "done".\n'
    return (line * (size // len(line) + 1))[:size]


# --------------------------------------------------------------------------
# the finding: a body read whole before anything refuses it, signed in or not
# --------------------------------------------------------------------------


@ORDERS
def test_a_login_body_over_its_allowance_is_refused_before_it_is_read(
    main_app: Callable[..., Any], origins: list[str]
) -> None:
    app, counter = main_app(origins)

    response = TestClient(app).post(
        "/auth/login",
        content=_login(2 * MIB),
        headers={"Content-Type": "application/json", "Origin": UI_ORIGIN},
    )

    assert response.status_code == 413
    assert response.json() == {
        "detail": "The request body is larger than this route accepts (16384 bytes).",
        "error_id": "request_too_large",
    }
    assert response.headers["access-control-allow-origin"] == UI_ORIGIN
    assert counter["read"] == 0


@ORDERS
def test_a_chunked_login_body_is_cut_off_at_its_allowance(
    main_app: Callable[..., Any], origins: list[str]
) -> None:
    app, counter = main_app(origins)

    status, headers, payload = asyncio.run(
        _drive(
            app,
            "POST",
            "/auth/login",
            _chunks(_login(2 * MIB)),
            [
                (b"content-type", b"application/json"),
                (b"transfer-encoding", b"chunked"),
                (b"origin", UI_ORIGIN.encode()),
            ],
        )
    )

    assert status == 413
    assert json.loads(payload)["error_id"] == "request_too_large"
    assert headers["access-control-allow-origin"] == UI_ORIGIN
    # At most one chunk past the 16 KiB allowance was taken from the client.
    assert counter["read"] <= 16 * KIB + 64 * KIB


def test_the_limit_comes_before_sign_in(main_app: Callable[..., Any]) -> None:
    app, counter = main_app([UI_ORIGIN])

    response = TestClient(app).post(
        "/auth/users",
        content=b'{"name":"' + b"A" * (2 * MIB) + b'"}',
        headers={"Content-Type": "application/json"},
    )

    # Not 401: the limit sits outside agno's auth.
    assert response.status_code == 413
    assert counter["read"] == 0


def test_a_members_json_over_the_default_is_cut_off(
    main_app: Callable[..., Any], callers: Callers
) -> None:
    app, counter = main_app([UI_ORIGIN])
    body = json.dumps({"name": "x" * (2 * MIB)}).encode()
    auth = callers.headers(MEMBER)["Authorization"].encode()

    status, _, payload = asyncio.run(
        _drive(
            app,
            "POST",
            "/schedules",
            _chunks(body),
            [(b"content-type", b"application/json"), (b"authorization", auth)],
        )
    )

    assert status == 413
    assert json.loads(payload)["detail"].endswith(f"({DEFAULT_ALLOWANCE} bytes).")
    assert counter["read"] <= DEFAULT_ALLOWANCE + 64 * KIB


# --------------------------------------------------------------------------
# F20's routes: 4 MiB, from this limit alone (F20 has no check of its own)
# --------------------------------------------------------------------------

F20_ROUTES = pytest.mark.parametrize(
    ("method", "path", "key"),
    [
        ("POST", "/manifests:apply", "x"),
        ("POST", "/manifests:diff", "x"),
    ],
    ids=["apply", "diff"],
)


def _json_of(size: int, key: str) -> bytes:
    """A JSON object of exactly ``size`` bytes: one long string."""
    head, tail = f'{{"{key}": "'.encode(), b'"}'
    return head + b"a" * (size - len(head) - len(tail)) + tail


def _send(
    app: FastAPI,
    callers: Callers,
    method: str,
    path: str,
    body: bytes,
    chunked: bool,
) -> tuple[int, dict[str, Any]]:
    """``body`` as a member's request, with ``Content-Length`` or chunked."""
    if not chunked:
        response = TestClient(app).request(
            method,
            path,
            content=body,
            headers={"Content-Type": "application/json", **callers.headers(MEMBER)},
        )
        return response.status_code, response.json()
    auth = callers.headers(MEMBER)["Authorization"].encode()
    status, _, payload = asyncio.run(
        _drive(
            app,
            method,
            path,
            _chunks(body),
            [(b"content-type", b"application/json"), (b"authorization", auth)],
        )
    )
    return status, json.loads(payload)


@F20_ROUTES
@pytest.mark.parametrize("chunked", [False, True], ids=["content-length", "chunked"])
@pytest.mark.usefixtures("db", "wiring")
def test_a_request_of_4_mib_less_one_byte_reaches_its_route(
    main_app: Callable[..., Any],
    callers: Callers,
    method: str,
    path: str,
    key: str,
    chunked: bool,
) -> None:
    app, counter = main_app([UI_ORIGIN])
    body = _json_of(4 * MIB - 1, key)

    status, answer = _send(app, callers, method, path, body, chunked)

    # The route's own answer to a body it does not accept: read in full.
    assert status != 413, answer
    assert answer.get("error_id") != "request_too_large"
    assert counter["read"] == len(body)


@F20_ROUTES
@pytest.mark.parametrize("chunked", [False, True], ids=["content-length", "chunked"])
@pytest.mark.usefixtures("db", "wiring")
def test_a_request_over_4_mib_is_refused(
    main_app: Callable[..., Any],
    callers: Callers,
    method: str,
    path: str,
    key: str,
    chunked: bool,
) -> None:
    """F20's ``test_a_manifest_request_over_4_mib_is_refused`` and
    ``test_a_bind_request_over_4_mib_is_refused``, at the byte."""
    app, counter = main_app([UI_ORIGIN])

    status, answer = _send(
        app, callers, method, path, _json_of(4 * MIB + 1, key), chunked
    )

    assert (status, answer) == (
        413,
        {
            "detail": f"The request body is larger than this route accepts "
            f"({4 * MIB} bytes).",
            "error_id": "request_too_large",
        },
    )
    # Nothing read on a Content-Length; at most one chunk past 4 MiB otherwise.
    assert counter["read"] <= (4 * MIB + 64 * KIB if chunked else 0)


async def test_a_declared_length_over_4_mib_is_refused_before_the_body(
    main_app: Callable[..., Any], callers: Callers
) -> None:
    """Over a real socket: a client that announces 1 GiB and sends one byte
    is answered from the ``Content-Length`` alone."""
    app, counter = main_app([UI_ORIGIN])
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_config=None)
    )
    serving = asyncio.create_task(server.serve())
    writer: asyncio.StreamWriter | None = None
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        auth = callers.headers(MEMBER)["Authorization"]
        writer.write(
            b"POST /manifests:diff HTTP/1.1\r\nHost: api\r\n"
            b"Content-Type: application/json\r\n"
            + f"Authorization: {auth}\r\n".encode()
            + b"Content-Length: 1073741824\r\n\r\n{"
        )
        started = time.monotonic()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        answered_in = time.monotonic() - started
    finally:
        if writer is not None:
            writer.transport.abort()
        server.should_exit = True
        await serving
    assert head.startswith(b"HTTP/1.1 413")
    assert answered_in < 1
    assert counter["read"] == 0


# --------------------------------------------------------------------------
# legitimate bodies at the real limits
# --------------------------------------------------------------------------


def test_a_skill_at_the_stores_cap_uploads(
    main_app: Callable[..., Any], callers: Callers, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(skills_router, "get_skills_store", lambda: FakeStore())
    app, counter = main_app([UI_ORIGIN])
    skill_md = "---\nname: big-runbook\ndescription: A long runbook.\n---\n"
    files = {
        "SKILL.md": skill_md + _text(MAX_TOTAL_BYTES // 4 - len(skill_md)),
        **{f"references/part-{n}.md": _text(MAX_TOTAL_BYTES // 4) for n in range(3)},
    }
    body = json.dumps({"files": files}).encode()
    assert sum(len(t.encode()) for t in files.values()) <= MAX_TOTAL_BYTES
    assert len(body) > DEFAULT_ALLOWANCE  # escaping grew it past the default

    response = TestClient(app).post(
        "/skills",
        content=body,
        headers={"Content-Type": "application/json", **callers.headers(MEMBER)},
    )

    assert response.status_code == 201, response.text
    assert counter["read"] == len(body)


def _tool_file(n: int, size: int) -> str:
    head = yaml.dump(
        {
            "tools": {
                f"rows_{n}": {
                    "type": "ibmi-sql",
                    "source": "system",
                    "description": "Rows of one table",
                    "statement": "SELECT * FROM APPLIB.T FETCH FIRST :limit ROWS ONLY",
                    "parameters": [{"name": "limit", "type": "integer", "default": 10}],
                }
            }
        },
        sort_keys=False,
    )
    head += "    metadata:\n      notes: |\n"
    line = '        Run "WRKACTJOB" for \\QSYS jobs; say "done".\n'
    return head + line * ((size - len(head)) // len(line))


@pytest.mark.usefixtures("db", "wiring")
def test_a_manifest_bundle_at_its_caps_is_diffed(
    main_app: Callable[..., Any], callers: Callers
) -> None:
    from app.manifest.bundle import MAX_BUNDLE_BYTES, MAX_FILE_BYTES

    app, counter = main_app([UI_ORIGIN])
    files = {
        "instructions.md": _text(MAX_FILE_BYTES - 64),
        **{f"tools/t{n}.yaml": _tool_file(n, MAX_FILE_BYTES - 64) for n in range(3)},
    }
    bundle = {
        "manifest": {
            "apiVersion": "ixora/v3",
            "kind": "Agent",
            "id": "big-agent",
            "name": "Big Agent",
            "instructions": {"file": "instructions.md"},
            "sources": {"system": {"type": "ibmi", "connection": "acmedev"}},
            "tool_files": [f"tools/t{n}.yaml" for n in range(3)],
        },
        "files": files,
    }
    body = json.dumps(bundle).encode()
    assert sum(len(t.encode()) for t in files.values()) <= MAX_BUNDLE_BYTES
    assert len(body) > DEFAULT_ALLOWANCE

    response = TestClient(app).post(
        "/manifests:diff",
        content=body,
        headers={"Content-Type": "application/json", **callers.headers(MEMBER)},
    )

    assert response.status_code == 200, response.text
    assert counter["read"] == len(body)


@pytest.fixture
def runs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The runs the agent starts (``Agent.arun`` replaced)."""
    import runtime.guard

    started: list[dict[str, Any]] = []

    async def arun(self: Agent, *args: Any, **kwargs: Any) -> RunOutput:
        started.append(kwargs)
        return RunOutput(run_id="r1", status=RunStatus.completed, content="ok")

    # ixora's slot-binding check reads Postgres; a code agent has no slots.
    monkeypatch.setattr(runtime.guard, "_conversion_refusal", lambda *a, **k: None)
    monkeypatch.setattr(Agent, "arun", arun)
    return started


def test_a_run_with_an_attachment_runs(
    main_app: Callable[..., Any], callers: Callers, runs: list[dict[str, Any]]
) -> None:
    app, counter = main_app([UI_ORIGIN])
    attachment = b"QSYS/QSYSARB 0012\n" * (5 * MIB // 18)

    response = TestClient(app).post(
        f"/agents/{AGENT}/runs",
        data={"message": "summarize this", "stream": "false"},
        files={"files": ("jobs.txt", attachment, "text/plain")},
        headers=callers.headers(MEMBER),
    )

    assert response.status_code == 200, response.text
    assert len(runs) == 1
    assert counter["read"] > len(attachment)


def test_a_chunked_run_over_its_allowance_never_reaches_the_agent(
    main_app: Callable[..., Any],
    callers: Callers,
    runs: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run guard rebuilds a form that names a ``model`` and sends it on as
    one complete message: a body cut at the limit must not get that far."""
    import runtime.guard

    monkeypatch.setattr(runtime.guard, "catalog_model", lambda model: object())
    app, counter = main_app([UI_ORIGIN])
    # Fields under Starlette's 1 MiB-per-field cap: cut between two of them,
    # the form is shorter but still valid.
    padding = "".join(f"&pad{n}=" + "A" * (MIB - 64) for n in range(33))
    body = f"message=hello&stream=false&model=openai:gpt-4.1-mini{padding}".encode()
    auth = callers.headers(MEMBER)["Authorization"].encode()

    status, _, payload = asyncio.run(
        _drive(
            app,
            "POST",
            f"/agents/{AGENT}/runs",
            _chunks(body),
            [
                (b"content-type", b"application/x-www-form-urlencoded"),
                (b"authorization", auth),
            ],
        )
    )

    assert status == 413, payload
    assert runs == []
    assert counter["read"] <= 32 * MIB + 64 * KIB


@pytest.mark.parametrize(
    ("size", "refused"), [(32 * MIB - 4 * KIB, False), (32 * MIB + KIB, True)]
)
def test_a_knowledge_upload_is_limited_at_its_allowance(
    main_app: Callable[..., Any], callers: Callers, size: int, refused: bool
) -> None:
    app, counter = main_app([UI_ORIGIN])

    response = TestClient(app).post(
        "/knowledge/content",
        data={"name": "notes"},
        files={"file": ("notes.txt", b"A" * size, "text/plain")},
        headers=callers.headers(MEMBER),
    )

    if refused:
        assert response.status_code == 413
        assert counter["read"] == 0
    else:
        # Read in full (the knowledge URL guard buffers it as well) and
        # answered by the route; this app serves no knowledge base.
        assert response.status_code != 413, response.text
        assert counter["read"] > size


# --------------------------------------------------------------------------
# allowances and placement
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("POST", "/auth/login", 16 * KIB),
        ("POST", "/auth/login/", 16 * KIB),  # the trailing slash is stripped later
        ("GET", "/auth/login", DEFAULT_ALLOWANCE),
        ("POST", "/manifests:apply", 4 * MIB),
        ("POST", "/manifests:diff", 4 * MIB),
        ("POST", "/connections/alice/dev/explore", 4 * MIB),
        ("POST", "/skills", 4 * MIB),
        ("POST", "/agents/orders/runs", 32 * MIB),
        ("POST", "/teams/crew/runs", 32 * MIB),
        ("POST", "/knowledge/content", 32 * MIB),
        ("POST", "/agents/orders/runs/r1/continue", DEFAULT_ALLOWANCE),
        ("POST", "/workflows/flow/runs", DEFAULT_ALLOWANCE),
        ("PUT", "/agents/orders/bindings", DEFAULT_ALLOWANCE),
        ("PATCH", "/auth/users/alice", DEFAULT_ALLOWANCE),
    ],
)
def test_allowances(method: str, path: str, expected: int) -> None:
    assert allowance(method, path) == expected


async def _never() -> Message:
    raise AssertionError("the body was read")


def test_a_root_path_is_left_out_of_the_match() -> None:
    sent: list[Message] = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        raise AssertionError("refused on Content-Length before the app")

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/auth/login",
        "root_path": "/api",
        "headers": [(b"content-length", str(32 * KIB).encode())],
    }
    asyncio.run(BodyLimitMiddleware(app)(scope, _never, send))

    assert sent[0]["status"] == 413


async def _through_the_limit(inner: ASGIApp, path: str, size: int) -> list[Message]:
    """``size`` bytes of ``B`` sent chunked to ``inner`` behind the limit."""
    pending = _chunks(b"B" * size)
    sent: list[Message] = []

    async def receive() -> Message:
        if pending:
            chunk = pending.pop(0)
            return {"type": "http.request", "body": chunk, "more_body": bool(pending)}
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": path, "headers": []}
    await BodyLimitMiddleware(inner)(scope, receive, send)
    return sent


async def _read_all(receive: Receive) -> None:
    while (await receive()).get("more_body"):
        pass


def test_a_cut_after_the_response_started_is_logged(caplog) -> None:
    async def streams_first(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await _read_all(receive)

    with caplog.at_level("WARNING", logger="app.body_limit"):
        sent = asyncio.run(_through_the_limit(streams_first, "/auth/login", 2 * MIB))

    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]
    assert [r.getMessage() for r in caplog.records] == [
        "body limit: POST '/auth/login' was cut at 16384 bytes and the "
        "response had started"
    ]


def test_an_app_failing_otherwise_after_a_cut_is_logged(caplog) -> None:
    async def fails_its_own_way(scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await _read_all(receive)
        except Exception:
            raise RuntimeError("B" * 64) from None

    with caplog.at_level("WARNING", logger="app.body_limit"):
        sent = asyncio.run(_through_the_limit(fails_its_own_way, "/x\ny", 2 * MIB))

    assert sent[0]["status"] == 413
    # The path is quoted (no line break), and nothing of the body is logged.
    assert [r.getMessage() for r in caplog.records] == [
        f"body limit: POST '/x\\ny' was cut at {DEFAULT_ALLOWANCE} bytes and "
        "the app raised RuntimeError"
    ]


def test_the_cut_alone_is_not_logged(caplog) -> None:
    async def reads(scope: Scope, receive: Receive, send: Send) -> None:
        await _read_all(receive)

    with caplog.at_level("WARNING", logger="app.body_limit"):
        sent = asyncio.run(_through_the_limit(reads, "/auth/login", 2 * MIB))

    assert sent[0]["status"] == 413
    assert caplog.records == []


@ORDERS
def test_the_limit_sits_just_inside_cors(
    main_app: Callable[..., Any], origins: list[str]
) -> None:
    app, _ = main_app(origins)
    names = [m.cls.__name__ for m in app.user_middleware]

    cors = names.index(CORSMiddleware.__name__)
    assert names[cors + 1] == BodyLimitMiddleware.__name__
    assert cors + 1 < names.index("_AppAuthMiddleware")


def test_the_boot_stops_without_cors_outside_agnos_auth() -> None:
    from agno.os.middleware.jwt import AuthMiddleware

    app = FastAPI()
    with pytest.raises(RuntimeError, match="one CORS middleware outside agno's auth"):
        install_body_limit(app)

    app.add_middleware(CORSMiddleware, allow_origins=[UI_ORIGIN])
    app.add_middleware(AuthMiddleware)  # outermost: outside CORS
    with pytest.raises(RuntimeError, match="one CORS middleware outside agno's auth"):
        install_body_limit(app)


def test_app_main_installs_the_limit_after_cors_is_placed() -> None:
    source = Path(__file__).resolve().parents[2] / "app" / "main.py"
    calls = [
        node.func.id
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert calls.index("install_body_limit") > calls.index("restore_cors")
