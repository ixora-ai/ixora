"""The interface between the server and MCP Toolbox for Databases.

- :func:`render` writes the Toolbox YAML for a v3 manifest's Toolbox sources
  and tools (:mod:`toolbox.render`).
- :func:`validate` loads that YAML with the secrets in a one-off
  ``toolbox invoke``, which connects every source, and lists the tools.
- :class:`Supervisor` (:func:`get_supervisor`) runs the Toolbox processes,
  one per :class:`ProcessKey`; :func:`call` runs one tool on a key's process
  without a model.
- :func:`prebuilt_catalog`, :func:`prebuilt_tool_names`,
  :func:`resolve_prebuilt` and :func:`source_type_known` answer questions about
  the prebuilt tools and the source types, for the manifest validator and the
  discovery routes.
- :func:`secret_value_ok` says whether a secret value can reach Toolbox
  unchanged.

Every error text that can carry Toolbox's output has the secret values masked.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

import httpx

from toolbox.render import (
    PrebuiltInvalid,
    SourceInvalid,
    documents,
    dump,
    prebuilt_catalog,
    prebuilt_tool_names,
    refs,
    render,
    resolve_prebuilt,
    session_read_only,
    source_type_known,
    sqlite_uri_refs,
    tool_list,
)
from toolbox.supervisor import (
    Lease,
    ProcessKey,
    Rendered,
    SourceAudit,
    Supervisor,
    ToolboxAtCapacity,
    ToolboxBusy,
    ToolboxError,
    ToolboxNotInstalled,
    ToolboxUnavailable,
    available,
    binary,
    child_env,
    concise,
    mask,
    set_loader,
    timeout_text,
)

__all__ = [
    "Lease",
    "PrebuiltInvalid",
    "ProcessKey",
    "Rendered",
    "SourceAudit",
    "SourceInvalid",
    "Supervisor",
    "ToolError",
    "ToolboxAtCapacity",
    "ToolboxBusy",
    "ToolboxError",
    "ToolboxNotInstalled",
    "ToolboxParseError",
    "ToolboxRejected",
    "ToolboxUnavailable",
    "available",
    "call",
    "get_supervisor",
    "prebuilt_catalog",
    "prebuilt_tool_names",
    "refs",
    "render",
    "resolve_prebuilt",
    "secret_value_ok",
    "session_read_only",
    "set_loader",
    "source_type_known",
    "validate",
]

VALIDATE_SECONDS = 60
# How long call_on waits for a free call slot of its process.
CALL_SLOT_SECONDS = 2


class ToolboxRejected(ToolboxError):
    """Toolbox refused the configuration: a bad field, an unreachable
    database or a refused login. ``detail`` is Toolbox's text, masked."""


class ToolboxParseError(ToolboxRejected):
    """Toolbox could not parse the configuration (a misspelt field, a value
    of the wrong kind), so it connected to no database."""


class ToolError(ToolboxError):
    """A tool call returned an error; ``detail`` is Toolbox's text."""


def secret_value_ok(value: str) -> str | None:
    """None when ``value`` reaches Toolbox unchanged, else why it cannot.

    The renderer writes each reference single-quoted and the value goes in
    with each ``'`` doubled. Tested against Toolbox 1.19: quotes, ``#``,
    ``: ``, braces, backslashes, ``$`` and ``${...}``, non-ASCII text and
    leading or trailing spaces survive; a tab and a line break do not, and
    Toolbox treats an empty value as missing.
    """
    if value == "":
        return "is empty"
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return "contains a control character (a tab or a line break)"
    return None


def validate(
    sources: dict[str, dict[str, Any]],
    tools: dict[str, dict[str, Any]],
    prebuilt: list[Any],
    env: dict[str, str],
) -> list[dict[str, str]]:
    """Load the Toolbox configuration as the child would, with the secrets.

    ``toolbox invoke`` initialises every source before it looks the tool up,
    so "tool not found" means the configuration loaded: every source
    initialised and every tool loaded. A type that connects only at its
    first call (an http source, couchbase) has not reached its server yet.
    Returns ``[{name, description}]`` of the Toolbox tools. Raises
    :class:`ToolboxRejected` with Toolbox's message (secrets masked), its
    :class:`ToolboxParseError` when Toolbox could not parse the configuration,
    :class:`PrebuiltInvalid` for a bad ``prebuilt`` entry, and
    :class:`ToolboxNotInstalled` without the binary.
    """
    docs = documents(sources, tools, prebuilt)
    for name in sqlite_uri_refs(sources):
        if any(c in env.get(name, "") for c in "%?#"):
            raise ToolboxRejected(
                f"{name} holds %, ? or #, which a read-only SQLite path cannot "
                "hold: SQLite would cut the path there and open it writable"
            )
    if not available():
        raise ToolboxNotInstalled("This image has no Toolbox binary")
    # The tool invoke looks up, named afresh for each run, so that no text a
    # source echoes in its error can read as the "not found" of a load that
    # worked.
    missing = f"__ixora_validate_{secrets.token_hex(8)}__"
    with tempfile.TemporaryDirectory(prefix="ixora-toolbox-") as scratch:
        path = Path(scratch) / "tools.yaml"
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(dump(docs))
        try:
            done = subprocess.run(
                [
                    binary(),
                    "invoke",
                    missing,
                    "--config",
                    str(path),
                    "--log-level",
                    "ERROR",
                ],
                capture_output=True,
                text=True,
                timeout=VALIDATE_SECONDS,
                env=child_env(env),
            )
        except subprocess.TimeoutExpired as exc:
            printed = exc.stderr or ""
            if isinstance(printed, bytes):
                printed = printed.decode("utf-8", "replace")
            raise ToolboxRejected(
                _scratch(
                    timeout_text(
                        "Toolbox did not load the configuration within "
                        f"{VALIDATE_SECONDS} seconds",
                        list(sources),
                        printed.splitlines(),
                        {**literals(sources), **env},
                    )
                )
            ) from None
    # The `Error:` line is the last one; a list of missing names continues it.
    starts = [m.end() for m in re.finditer(r"(?m)^Error: ", done.stderr)]
    error = done.stderr[starts[-1] :].strip() if starts else done.stderr.strip()
    if error != f'tool "{missing}" not found':
        masks = {**literals(sources), **env}
        # A parse error names this run's scratch file, whose random name no
        # document or database text can know, so text a source echoes (a
        # database name with a line break in it) cannot pass for one.
        parsed = error.startswith(f'unable to parse config file at "{path}":')
        raise (ToolboxParseError if parsed else ToolboxRejected)(
            _scratch(mask(concise(error), masks))
            or f"toolbox exited with {done.returncode}"
        )
    return tool_list(docs)


def literals(sources: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The credentials the Toolbox sources write as literal text
    (:func:`app.manifest.v3.credential_values`), keyed for :func:`mask`:
    Toolbox can echo them in an error as it echoes a vault value."""
    from app.manifest.v3 import credential_values

    found = [
        value
        for doc in sources.values()
        if isinstance(doc, dict) and doc.get("type") != "ibmi"
        for value in credential_values(doc)
    ]
    return {f"literal{i}": v for i, v in enumerate(dict.fromkeys(found))}


# The scratch file validate writes, as Toolbox quotes it in a parse error.
_SCRATCH_PATH = re.compile(r'"?[^\s"]*ixora-toolbox-[^\s"/]*/tools\.yaml"?')


def _scratch(text: str) -> str:
    """``text`` with validate's scratch path as ``the source document``."""
    return _SCRATCH_PATH.sub("the source document", text)


_supervisor: Supervisor | None = None
_supervisor_lock = threading.Lock()


def get_supervisor() -> Supervisor:
    """The process's supervisor, under ``<DATA_DIR>/toolbox``."""
    global _supervisor
    with _supervisor_lock:
        if _supervisor is None:
            _supervisor = Supervisor()
        return _supervisor


def _rows(content: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each text item is a JSON row; a text that is not JSON is ``{"text"}``."""
    rows: list[dict[str, Any]] = []
    for item in content or []:
        if item.get("type") != "text":
            continue
        try:
            row = json.loads(item["text"])
        except ValueError:
            rows.append({"text": item["text"]})
            continue
        if isinstance(row, list):
            rows += [r if isinstance(r, dict) else {"value": r} for r in row]
        else:
            rows.append(row if isinstance(row, dict) else {"value": row})
    return rows


def call(
    key: ProcessKey,
    tool: str,
    params: dict[str, Any],
    *,
    actor: Any = None,
    supervisor: Supervisor | None = None,
) -> list[dict[str, Any]]:
    """Run one Toolbox tool on ``key``'s process without a model; returns
    its rows. The call holds a lease and counts in flight for its length.

    Raises :class:`ToolboxUnavailable` (or :class:`ToolboxAtCapacity`) when
    no process can serve it, :class:`ToolboxBusy` (a
    :class:`ToolboxAtCapacity`) when every call slot of the process stayed
    taken for the call timeout, and :class:`ToolError` with Toolbox's text when
    the tool, or Toolbox, refuses the call.
    """
    supervisor = supervisor or get_supervisor()
    lease = supervisor.lease(key, actor=actor)
    try:
        return call_on(supervisor, lease, tool, params)
    finally:
        lease.release()


def input_schema(supervisor: Supervisor, lease: Lease, tool: str) -> Any:
    """The input schema the process lists for ``tool`` (MCP ``tools/list``),
    or None when it cannot say. It takes a call slot as :func:`call_on`
    does."""
    proc = supervisor.begin_call(lease, wait=CALL_SLOT_SECONDS)
    try:
        response = httpx.post(
            proc.url,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
            timeout=10,
            trust_env=False,  # loopback: never through a proxy
        )
        response.raise_for_status()
        listed = (response.json().get("result") or {}).get("tools") or []
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    finally:
        supervisor.end_call(proc)
    return next(
        (
            t.get("inputSchema")
            for t in listed
            if isinstance(t, dict) and t.get("name") == tool
        ),
        None,
    )


def call_on(
    supervisor: Supervisor, lease: Lease, tool: str, params: dict[str, Any]
) -> list[dict[str, Any]]:
    """:func:`call` on a lease the caller holds. It waits for a call slot
    for :data:`CALL_SLOT_SECONDS` at most: it holds a worker thread while it
    waits, and :class:`ToolboxBusy` tells the caller to try again."""
    proc = supervisor.begin_call(lease, wait=CALL_SLOT_SECONDS)
    secrets = proc.masks
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": params},
    }
    try:
        response = httpx.post(
            proc.url,
            json=body,
            headers={"Accept": "application/json, text/event-stream"},
            timeout=60,
            trust_env=False,  # loopback: never through a proxy
        )
        response.raise_for_status()
        answer = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolboxUnavailable(
            mask(f"Toolbox did not answer: {exc}", secrets)
        ) from exc
    finally:
        supervisor.end_call(proc)
    if "error" in answer:
        error = answer["error"]
        message = error.get("message", error) if isinstance(error, dict) else error
        raise ToolError(mask(str(message), secrets))
    result = answer.get("result") or {}
    content = result.get("content") or []
    if result.get("isError"):
        text = "\n".join(str(i.get("text", "")) for i in content)
        raise ToolError(mask(text, secrets))
    return _rows(content)
