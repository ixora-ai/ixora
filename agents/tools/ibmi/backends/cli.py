"""CLI execution backend — shells out to the bundled ``ibmi`` binary.

Used only by Agent-Builder agents (the registry's CLI-mode singleton). Built
agents are single-system-scoped and dynamic, so they need no persistent MCP
connection; the CLI reads tool YAML fresh per call from ``~/.ibmi`` creds and
the per-agent tools dir. The toolkit's preflight/scope/HITL prologue runs
*before* dispatch, so this backend only assembles argv, runs the subprocess off
the event loop, and normalizes stdout into the shared :class:`Envelope`.

The ``(server_tool, params)`` triple is MCP-shaped, so this backend maps it back
to ``ibmi`` argv keyed on ``label`` (the toolkit method, 1:1 with a CLI
subcommand and its read-only posture). ``run_tool`` always carries
``--read-only`` — declared-write tools are already blocked by the toolkit gate,
and an undeclared-hint tool must not be able to write via the un-confirmed
``run_tool`` path.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import yaml

from agents.config import (
    IBMI_CLI,
    IBMI_CLI_TIMEOUT,
    IBMI_TOOLS_RAMDIR,
    PROJECT_TOOLS_DIR,
)
from auth.context import MCP_AUTH_MODE, mcp_ibmi_credentials

from ..envelope import (
    ENVELOPE_MISSING_OK,
    ENVELOPE_PARSE_FAILURE,
    RUNTIME_CLI_NOT_FOUND,
    RUNTIME_CLI_TIMEOUT,
    RUNTIME_EXIT_CODE,
    Envelope,
    Source,
    _error_envelope,
    elapsed_ms_since,
)
from .base import IBMiBackend

# MCP-server-only env vars leak into the ``ibmi`` CLI from the shared ``.env``
# and crash startup when the CLI tries to read key paths only the server has.
# Stripping them forces the CLI to fall back to ``~/.ibmi/config.yaml``.
_IBMI_MCP_SERVER_ENV_VARS = frozenset(
    {
        "IBMI_HTTP_AUTH_ENABLED",
        "IBMI_AUTH_PRIVATE_KEY_PATH",
        "IBMI_AUTH_PUBLIC_KEY_PATH",
        "IBMI_AUTH_KEY_ID",
        "IBMI_AUTH_ALLOW_HTTP",
        "IBMI_AUTH_TOKEN_EXPIRY_SECONDS",
        "IBMI_AUTH_MAX_CONCURRENT_SESSIONS",
        "MCP_AUTH_MODE",
    }
)


def _scrub_child_env() -> dict[str, str]:
    """Copy of ``os.environ`` with MCP-server-only vars removed."""
    return {k: v for k, v in os.environ.items() if k not in _IBMI_MCP_SERVER_ENV_VARS}


def _child_env() -> dict[str, str]:
    """Build the subprocess env, routing to the per-request connection.

    In ibmi auth mode, when the middleware has set ``mcp_ibmi_credentials`` for
    the selected connection, inject them as ``DB2i_*`` so the bundled ``ibmi``
    CLI targets that system. ``MCP_AUTH_MODE`` stays scrubbed and ``--system`` is
    omitted by the caller, so the CLI resolver falls through to this legacy-env
    tier instead of a baked default. Outside ibmi mode (or when no connection is
    selected) this is just the scrubbed parent env, preserving the static path.

    Concurrency-safe: each dispatch builds its own env from the per-task
    contextvar; the shared backend singleton holds no per-request state.
    """
    env = _scrub_child_env()
    creds = mcp_ibmi_credentials.get() if MCP_AUTH_MODE == "ibmi" else None
    if creds is not None:
        # The CLI resolver prefers IBMI_SYSTEM (and a mounted ~/.ibmi default)
        # over the legacy DB2i_* tier — drop IBMI_SYSTEM so the injected creds
        # win. (The ~/.ibmi mount is omitted by the ibmi-mode compose-gen.)
        env.pop("IBMI_SYSTEM", None)
        # v1 targets port 8076 (the CLI's legacy-env path hardcodes it); a
        # routed connection on another port needs the upstream DB2_PORT patch.
        env |= {
            "DB2i_HOST": creds["host"],
            "DB2i_USER": creds["user"],
            "DB2i_PASS": creds["password"],
        }
    return env


class CLIBackend(IBMiBackend):
    """Dispatch by shelling out to the bundled ``ibmi`` CLI."""

    def __init__(self, *, system: str | None = None) -> None:
        self._system = system

    def _build_argv(
        self, server_tool: str, params: dict[str, Any], label: str
    ) -> tuple[str, ...] | None:
        """Map the MCP-shaped call onto ``ibmi`` argv, keyed on ``label``.

        Returns ``None`` for a label outside the fixed toolkit surface (a
        programming error the caller turns into a runtime envelope).
        """
        if label == "run_tool":
            # --read-only is the floor for the un-confirmed run_tool path; the
            # toolkit already blocked declared-write tools before dispatch.
            argv = ["tool", server_tool, "--read-only"]
            for key, value in params.items():
                argv.extend([f"--{key.replace('_', '-')}", str(value)])
            return tuple(argv)
        if label == "run_cl":
            return ("sql", params["sql"], "--no-read-only")
        if label in ("run_sql", "discover_services"):
            return ("sql", params["sql"], "--read-only")
        if label == "validate_sql":
            return ("validate", params["sql_statement"])
        if label == "list_schemas":
            argv = ["schemas"]
            if params.get("filter"):
                argv.extend(["--filter", str(params["filter"])])
            return tuple(argv)
        if label == "list_tables":
            return ("tables", params["schema_name"])
        if label == "list_columns":
            return ("columns", params["schema_name"], params["table_name"])
        if label == "describe":
            library = params.get("object_library")
            name = params["object_name"]
            qualified = f"{library}.{name}" if library else name
            return ("describe", qualified, "--type", params["object_type"])
        return None

    def _resolve_tools_path(self, run_context: Any) -> str | None:
        """``--tools`` for ``run_tool``: repo tools + the agent's custom YAML.

        Always includes ``PROJECT_TOOLS_DIR`` (curated repo YAML). A built agent's
        custom tools live in ``config.dependencies.ibmi_tools`` (a YAML string);
        we materialize that to a RAM-backed, content-addressed path just-in-time
        so the ``ibmi`` CLI (which reads tools only from a filesystem path) can
        pick them up — without persisting anything to durable disk. Pre-migration
        agents instead carry ``ibmi_tools_dir`` (a real path), still honored.
        """
        candidates: list[str] = []
        if PROJECT_TOOLS_DIR.is_dir():
            candidates.append(str(PROJECT_TOOLS_DIR))
        deps = getattr(run_context, "dependencies", None) if run_context else None
        if isinstance(deps, dict):
            yaml_str = deps.get("ibmi_tools")
            tools_dir = deps.get("ibmi_tools_dir")
            if isinstance(yaml_str, str) and yaml_str:
                candidates.append(str(_materialize_tools_yaml(yaml_str)))
            elif isinstance(tools_dir, str) and tools_dir:
                candidates.append(tools_dir)
        return ",".join(candidates) if candidates else None

    async def dispatch(
        self,
        server_tool: str,
        params: dict[str, Any],
        *,
        label: str,
        run_context: Any,
    ) -> Envelope:
        """Run the ``ibmi`` subprocess off the event loop and parse its output."""
        argv = self._build_argv(server_tool, params, label)
        if argv is None:
            return _error_envelope(
                label,
                RUNTIME_EXIT_CODE,
                f"CLI backend cannot map tool '{label}' (server_tool={server_tool})",
                source=Source.RUNTIME,
            )

        cmd: list[str] = [IBMI_CLI, *argv, "--format", "json"]
        child_env = _child_env()
        # When a per-request connection is routed (ibmi mode), DB2i_* in the
        # child env selects the system — do NOT also pass --system, which would
        # win over the env tier and silently defeat the routing.
        routed = MCP_AUTH_MODE == "ibmi" and mcp_ibmi_credentials.get() is not None
        if self._system and not routed:
            cmd.extend(["--system", self._system])
        if label == "run_tool":
            tools_path = self._resolve_tools_path(run_context)
            if tools_path:
                cmd.extend(["--tools", tools_path])

        start = time.monotonic()
        try:
            result = await asyncio.to_thread(
                subprocess.run,
                cmd,
                capture_output=True,
                text=True,
                timeout=IBMI_CLI_TIMEOUT,
                shell=False,  # explicit: never spawn a shell
                env=child_env,
            )
        except FileNotFoundError:
            return _error_envelope(
                label,
                RUNTIME_CLI_NOT_FOUND,
                f"CLI binary not found: {IBMI_CLI}",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        except subprocess.TimeoutExpired:
            return _error_envelope(
                label,
                RUNTIME_CLI_TIMEOUT,
                f"Command timed out after {IBMI_CLI_TIMEOUT}s",
                source=Source.RUNTIME,
                elapsed_ms=elapsed_ms_since(start),
            )
        return _parse_cli_envelope(
            result.stdout,
            result.stderr,
            result.returncode,
            label,
            elapsed_ms_since(start),
        )


def _materialize_tools_yaml(yaml_str: str) -> Path:
    """Write a DB-stored tool YAML to a RAM-backed, content-addressed dir.

    Returns the directory to hand the ``ibmi`` CLI via ``--tools``. The content
    hash makes materialization idempotent and race-free across concurrent runs of
    the same agent. The default ``sources`` block (with ``${DB2i_*}`` env
    placeholders, expanded by the CLI at exec time) is injected here, not in the
    stored config — so credential-shaped strings never touch the DB row.
    """
    # Imported here, not at module scope: ibmi_studio_shared serializes a
    # CLI-backed IBMiToolkit to build its tool dicts, so a top-level import
    # would close an import cycle back through this package.
    from agents.tools.ibmi_studio_shared import _inject_sources

    digest = hashlib.sha256(yaml_str.encode()).hexdigest()[:16]
    cache_dir = IBMI_TOOLS_RAMDIR / digest
    tool_file = cache_dir / "tools.yaml"
    if not tool_file.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        data = yaml.safe_load(yaml_str) or {}
        if isinstance(data, dict):
            _inject_sources(data)
        tool_file.write_text(yaml.dump(data, default_flow_style=False, sort_keys=False))
    return cache_dir


def _parse_cli_envelope(
    stdout: str,
    stderr: str,
    returncode: int,
    label: str,
    elapsed_ms: float,
) -> Envelope:
    """Parse CLI stdout into an Envelope, trusting its own ``ok`` field.

    The CLI emits an envelope on both success and failure — trust stdout when it
    carries one; synthesize a runtime/envelope error only when the CLI produced
    nothing parseable.
    """
    stripped = stdout.strip()

    if not stripped:
        if returncode == 0:
            return Envelope(
                {
                    "ok": True,
                    "command": label,
                    "data": None,
                    "meta": {"rows": 0},
                    "ixora": {
                        "tool": label,
                        "elapsed_ms": round(elapsed_ms, 2),
                        "source": Source.CLI,
                    },
                }
            )
        return _error_envelope(
            label,
            RUNTIME_EXIT_CODE,
            stderr.strip() or f"CLI exited with code {returncode} and no output",
            source=Source.RUNTIME,
            elapsed_ms=elapsed_ms,
            details={"exit_code": returncode},
        )

    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        return _error_envelope(
            label,
            ENVELOPE_PARSE_FAILURE,
            "CLI output was not valid JSON",
            source=Source.RUNTIME,
            elapsed_ms=elapsed_ms,
            details={"stdout": stripped[:500], "stderr": stderr.strip()[:500]},
        )

    if not isinstance(parsed, dict):
        return _error_envelope(
            label,
            ENVELOPE_PARSE_FAILURE,
            "CLI output was not a JSON object",
            source=Source.RUNTIME,
            elapsed_ms=elapsed_ms,
            details={"stdout": stripped[:500]},
        )

    if "ok" not in parsed:
        return _error_envelope(
            label,
            ENVELOPE_MISSING_OK,
            "CLI envelope missing 'ok' field",
            source=Source.RUNTIME,
            elapsed_ms=elapsed_ms,
            details={"stdout": stripped[:500]},
        )

    # Stamp Ixora provenance without disturbing the CLI-native fields.
    parsed["ixora"] = {
        "tool": label,
        "elapsed_ms": round(elapsed_ms, 2),
        "source": Source.CLI,
    }
    return Envelope(parsed)
