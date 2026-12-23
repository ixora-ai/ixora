"""Factory helpers for creating AgentOS instances from deployment config."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sys
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from agno.os import AgentOS, Authorization, QueueConfig
from agno.os.config import MCPConfig
from agno.os.settings import AgnoAPISettings
from agno.registry._reserved import _listed
from agno.utils.log import (
    log_warning,
    set_log_level_to_debug,
    set_log_level_to_error,
    set_log_level_to_info,
    set_log_level_to_warning,
)
from fastapi import FastAPI
from starlette.middleware.gzip import GZipMiddleware

from app.packs import Deployment, PackConfigError, load_deployment
from config import settings
from db import get_postgres_db
from registry import create_registry
from runtime.agents import register_code_components
from runtime.models import get_model_wiring, poll_default_model, sync_default_model
from vault import redact

logger = logging.getLogger(__name__)

# Sent to MCP clients in the initialize response: the only usage guidance a
# client model gets in-protocol.
MCP_INSTRUCTIONS = (
    "Ixora runs AI agents and teams that work on databases, IBM i included. "
    "Call get_agentos_config first: it lists the agents, teams and workflows you can run, with their ids. "
    "run_agent and run_team start a run in the background and wait about 20 seconds for it. "
    "A result with status RUNNING has a run_id: call get_run until the run ends. "
    "Leave background out, also when you need the answer now: "
    "background=false is only for a person who asks for a synchronous run. "
    "A run goes on when its call times out or disconnects: do not start it again. "
    "Read it with get_run, find it with get_session_runs, or stop it with cancel_run. "
    "A run that returns PAUSED waits for a decision on a tool call: ask the person, "
    "then send its requirements with the answers to continue_run. "
    "Each tool runs on the connection its source names."
)


# ---------------------------------------------------------------------------
# Context-provider lifespan — owns asetup/aclose for ContextBackend instances
# ---------------------------------------------------------------------------
#
# Driven by agents.utils.context.context_registry. A module that builds a
# context provider registers its backend with `context_registry.register()`
# (today the only registrant is the web-search backend in
# agents/utils/web_context.py); this lifespan iterates the registry once at
# startup and once at shutdown.


@asynccontextmanager
async def _context_provider_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Bring up and tear down every backend in the context registry.

    Concurrent ``asetup``/``aclose`` with ``return_exceptions=True`` so a
    single stuck backend never blocks the others. Backends own their own
    error logging; this layer only enforces the gather semantics.

    Also runs the poller that applies a default model another process stored,
    in token mode the daily prune of agno's decision trail
    (:func:`auth.audit.prune_decisions`), and, with ``IXORA_LOOPBACK_PORT`` set,
    the plain-HTTP loopback listener (:mod:`app.loopback`).
    """
    from agents.utils.context import context_registry
    from app.loopback import loopback_listener
    from auth.audit import prune_decisions_daily
    from db.engine import get_engine
    from mapepire import close_all_pools, start_sweeper

    backends = context_registry.backends()
    await context_registry.asetup_all()
    logger.info("context providers ready: %d", len(backends))
    # One process-wide sweeper closes idle IBM i jobs; shutdown drains every
    # pool (one per stored connection) the in-process Mapepire backend opened.
    sweeper = start_sweeper()
    default_poller = asyncio.create_task(poll_default_model())
    # Only token mode has a decision trail to prune.
    pruner = (
        asyncio.create_task(prune_decisions_daily(get_engine()))
        if settings.auth.mode == "token"
        else None
    )
    # Each Toolbox child reads its agent's config and secrets from the sources.
    from sources.service import load as load_sources
    from toolbox.service import get_supervisor, set_loader

    set_loader(load_sources)
    await asyncio.to_thread(get_supervisor().remove_files)
    try:
        async with loopback_listener(app):
            yield
    finally:
        default_poller.cancel()
        if pruner is not None:
            pruner.cancel()
        sweeper.cancel()
        closed = await close_all_pools()
        if closed:
            logger.info("mapepire: closed %d pool(s) on shutdown", closed)
        await asyncio.to_thread(get_supervisor().stop_all)
        await context_registry.aclose_all()


# ---------------------------------------------------------------------------
# Log-level configuration (from LOG_LEVEL env var, default INFO)
# ---------------------------------------------------------------------------


_AGNO_LEVEL_SETTERS: dict[str, Callable[..., Any]] = {
    "DEBUG": set_log_level_to_debug,
    "INFO": set_log_level_to_info,
    "WARNING": set_log_level_to_warning,
    "WARN": set_log_level_to_warning,
    "ERROR": set_log_level_to_error,
}

# ixora's own log lines that nothing else prints: uvicorn configures only its
# loggers, and the root logger has no handler, so INFO records are dropped.
# They include ``ibmi.explore`` (every explore request, refusals included),
# ``ibmi.invoke`` (every IBM i tool call), the Mapepire jobs each pool opens
# and closes, ``auth``'s sign-ins, user changes and refusals, and the
# approval-mode audit: ``approval.bypass`` and ``approval.bypass.call`` from
# ``app._approval_mode``, the setting changes from ``runtime.approvals``, the
# ``tool.call`` line of every tool call that runs on a connection
# (``runtime.audit``), and the Toolbox processes started and stopped.
_IXORA_LOGGERS = (
    "connections",
    "agents.tools.ibmi",
    "mapepire",
    "auth",
    "app._approval_mode",
    "runtime.approvals",
    "runtime.audit",
    "toolbox",
    "sources",
    "interfaces",
)
# A LogRecord's own attributes; any other attribute came from ``extra=``.
_RECORD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
}


class _ExtraFormatter(logging.Formatter):
    """``LEVEL logger: message``, then each ``extra`` field as ``key=value``.

    The log-record factory (:mod:`vault.redact`) masks the message, but the
    ``extra`` fields are set on the record after it: they are masked here,
    where they are printed.
    """

    def format(self, record: logging.LogRecord) -> str:
        extra = "".join(
            f" {key}={redact.redact(repr(value))}"
            for key, value in vars(record).items()
            if key not in _RECORD_ATTRIBUTES
        )
        return super().format(record) + extra


_IXORA_HANDLER = logging.StreamHandler()
_IXORA_HANDLER.setFormatter(_ExtraFormatter("%(levelname)s %(name)s: %(message)s"))


class _McpScopeDenial(logging.Filter):
    """One WARNING line, not an ERROR traceback, for an MCP tool call agno's
    scope gate refuses.

    fastmcp logs each exception a tool raises at ERROR with its traceback
    (about 40 lines). agno's gate (``_require_tool_scopes``, for its own tools
    and ixora's async ones) refuses with a bare ``Exception`` whose message is
    its ``Insufficient permissions`` detail; only that record changes, to
    ``Error calling tool '<name>': <detail>``. Every other tool error keeps
    its level and traceback.
    """

    _DETAIL = re.compile(r"Insufficient permissions(\. Required scope\(s\): .+)?")

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if type(exc) is Exception and self._DETAIL.fullmatch(str(exc)):
            record.msg, record.args = f"{record.getMessage()}: {exc}", ()
            record.levelno, record.levelname = logging.WARNING, "WARNING"
            record.exc_info, record.exc_text = None, None
        return True


# fastmcp's server logger: it logs the tool errors.
_MCP_LOGGER = "fastmcp.server.server"
_MCP_SCOPE_DENIAL = _McpScopeDenial()

# Uncaught exceptions go through logging, so the record factory masks them;
# Python's default hooks write them to stderr directly.
_UNCAUGHT = logging.getLogger("uncaught")


def _sys_excepthook(exc_type: type[BaseException], exc: BaseException, tb: Any) -> None:
    _UNCAUGHT.critical("uncaught exception", exc_info=(exc_type, exc, tb))


def _threading_excepthook(args: threading.ExceptHookArgs) -> None:
    thread = args.thread.name if args.thread is not None else "?"
    _UNCAUGHT.error("uncaught exception in thread %s", thread, exc_info=args.exc_value)


def _unraisablehook(unraisable: Any) -> None:
    _UNCAUGHT.error(
        "%s: %r",
        unraisable.err_msg or "Exception ignored in",
        unraisable.object,
        exc_info=unraisable.exc_value,
    )


def configure_logging(level: str | None = None) -> None:
    """Set Agno, third-party, and ixora log levels, print ixora's own lines,
    and mask secrets in every record (:mod:`vault.redact`), uncaught
    exceptions included.

    Args:
        level: Log level name (DEBUG/INFO/WARNING/ERROR).
               Defaults to the LOG_LEVEL env var, then INFO.
    """
    redact.install()
    sys.excepthook = _sys_excepthook
    threading.excepthook = _threading_excepthook
    sys.unraisablehook = _unraisablehook
    lvl = (level if level is not None else settings.runtime.log_level).upper()
    set_agno_level = _AGNO_LEVEL_SETTERS.get(lvl, set_log_level_to_info)

    for source in (None, "team", "workflow"):
        set_agno_level(source_type=source)

    py_level = getattr(logging, lvl if lvl != "WARN" else "WARNING", logging.INFO)
    for name in ("uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(py_level)
    # At DEBUG, websockets logs each handshake's headers: the Mapepire
    # upgrade's carry ``Authorization: Basic <user:password>``.
    logging.getLogger("websockets").setLevel(max(py_level, logging.WARNING))
    # agno's role engine logs every authorization decision at INFO, with the
    # user's name: one line per request.
    logging.getLogger("agno.authz.engine").setLevel(max(py_level, logging.WARNING))
    for name in _IXORA_LOGGERS:
        ixora_logger = logging.getLogger(name)
        ixora_logger.setLevel(py_level)
        ixora_logger.addHandler(_IXORA_HANDLER)  # once: addHandler skips a repeat
    logging.getLogger(_MCP_LOGGER).addFilter(_MCP_SCOPE_DENIAL)  # once, as above


# Apply on import so logging is configured before agents load
configure_logging()


def register_env_secrets() -> None:
    """Mask the secrets the environment holds: every provider key variable
    (built-in, custom and ``IXORA_ENDPOINTS``) and the integration keys, which
    are the instance's own (a long one masks stored data too), and the database
    password, in the logs only: no run carries it, so masking it in stored data
    would only let a member test guesses. The vault registers its own values as
    it uses them."""
    from providers import kinds

    names = {
        *(name for names in kinds.KEY_VARIABLES.values() for name in names),
        *(p.key_variable for p in kinds.custom_providers().values()),
        *(e.api_key_var for e in settings.models.endpoints.values() if e.api_key_var),
    }
    values = [os.environ.get(name, "") for name in names]
    for secret in (settings.tools.slack_token, settings.tools.parallel_api_key):
        if secret is not None:
            values.append(secret.get_secret_value())
    for value in values:
        if value.strip():
            redact.register(value.strip(), instance=True)
    if settings.database.password.strip():
        redact.register(settings.database.password.strip())


def ixora_base_app() -> FastAPI:
    """A FastAPI app with ixora's own routes and error handlers, to pass to
    :func:`create_agent_os` as ``base_app``.

    AgentOS merges its routes in after these and, on an exact method and path
    match, drops ixora's route for its own (agno's default
    ``on_route_conflict="preserve_agentos"``): a route that must replace one of
    agno's is spliced in after ``get_app()`` instead (``app.models_router``).
    ixora's routes sit beside ``/agents`` under whatever prefix the app is
    mounted at: a client uses one base URL for both. AgentOS installs its error-body handlers only on an app
    it built itself, so they are installed here, with gzip for every response.
    """
    from app.agents_builder_router import agents_builder_router
    from app.errors import install_error_handlers
    from app.manifest import manifest_router
    from app.mcp_tools.router import mcp_tools_router
    from auth.roles_router import roles_router
    from auth.router import auth_router
    from auth.sa_router import service_accounts_router
    from connections.router import connections_router
    from filesystems.router import file_stores_router
    from interfaces import interfaces_router
    from knowledge.router import knowledge_bases_router
    from learning.router import learnings_router
    from providers.router import providers_router
    from runtime.router import runtime_router
    from skills import skills_router
    from toolbox.router import toolbox_router
    from toolkits import toolkits_router
    from vault.router import vault_router

    base_app = FastAPI(title="Ixora", version=settings.runtime.version)
    install_error_handlers(base_app)
    # Added first, so innermost: listings such as GET /agents shrink about 5x.
    # Starlette never compresses text/event-stream, so run streams stay unbuffered.
    base_app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
    for router in (
        auth_router,
        roles_router,
        service_accounts_router,
        vault_router,
        connections_router,
        providers_router,
        runtime_router,
        manifest_router,
        skills_router,
        toolkits_router,
        toolbox_router,
        file_stores_router,
        interfaces_router,
        mcp_tools_router,
        knowledge_bases_router,
        learnings_router,
        agents_builder_router,
    ):
        base_app.include_router(router)
    return base_app


def authorization() -> Authorization:
    """agno's authorization object in token mode: HS256 keys derived from the
    vault keyring, ixora's audience, agno's own admin scope, ixora's public
    routes, and managed roles in agno's role store on the main database
    (:mod:`auth.roles`).

    agno decides a request from the token's scopes OR the caller's role
    (``trust_token_scopes``): an admin's token carries ``agent_os:admin``,
    which agno's admin detection needs, and every other token carries none, so
    the role decides. Declaring a role before ``AgentOS(...)`` turns the role
    plane on and mounts agno's ``/authz`` API; the declaration writes nothing
    once the role exists (the boot creates the shipped roles).

    ``audit`` turns agno's audit trail on, both halves: the change trail of
    role and assignment changes, and the decision trail of each request
    (:mod:`auth.audit`, :mod:`auth.decisions`). It also has AgentOS serve
    ``GET /authz/audit`` and ``GET /authz/decisions``, which ixora's route
    policy leaves to admins.

    ``scheduler_service_account`` is the account agno's scheduler sends its
    requests as (:func:`auth.service_accounts.scheduler_account`). agno
    creates its row at startup, once, and refuses startup when its role is
    missing; the boot creates that role first, from the ``scheduler``
    template. With ``IXORA_SCHEDULER`` off the row is still created and
    nothing uses it."""
    from auth import issuer
    from auth.audit import audit_sink
    from auth.roles import role_slug
    from auth.scopes import ADMIN_SCOPE, PUBLIC_PATHS
    from auth.service_accounts import scheduler_account

    authz = Authorization(
        db=get_postgres_db(),
        verification_keys=issuer.signing_keys(),
        algorithm=issuer.ALGORITHM,
        verify_audience=True,
        audience=issuer.audience(),
        admin_scope=ADMIN_SCOPE,
        excluded_route_paths=list(PUBLIC_PATHS),
        trust_token_scopes=True,
        audit=audit_sink(),
        scheduler_service_account=scheduler_account(),
    )
    authz.define_role(role_slug("admin"), [ADMIN_SCOPE], name="admin")
    return authz


def ungate_filesystem_paths(app: FastAPI) -> None:
    """In token mode, have agno's ``AuthMiddleware`` ask no scope on its file
    browser (:data:`auth.scopes.AGNO_SCOPE_OVERRIDES`), whose
    ``filesystem:read`` only admins hold, so the caller middleware's
    ``agents:read`` decides, while agno still authenticates the request.

    Call it on the app ``AgentOS.get_app()`` returns: agno's
    ``Authorization`` takes no scope mappings, and its middleware reads the
    map from ``app.state.scope_mappings`` when the middleware stack is built,
    on the first request."""
    from auth.scopes import AGNO_SCOPE_OVERRIDES

    if settings.auth.mode != "token":
        return
    app.state.scope_mappings.update(AGNO_SCOPE_OVERRIDES)


# How long a finished span may wait for the thread that stores it.
_SPAN_DELAY_MS = 200


def store_spans_in_batches() -> None:
    """Have a background thread store trace spans. AgentOS on its own stores
    each one as it ends, on the event loop, with two writes a span. agno keeps
    the tracing that is set up first, so this runs before ``AgentOS(...)``;
    what is still waiting when the process stops is stored then."""
    from agno.tracing import setup_tracing

    setup_tracing(
        get_postgres_db(),
        batch_processing=True,
        max_queue_size=16384,
        schedule_delay_millis=_SPAN_DELAY_MS,
    )


def create_agent_os(
    *,
    name: str,
    deployment_config_path: str | Path | None,
    app_config_path: str | Path | None = None,
    tracing: bool = True,
    mcp_server: bool = True,
    a2a_interface: bool = False,
    scheduler: bool = False,
    scheduler_base_url: str | None = None,
    company: bool = False,
    durable_queue: bool = False,
    base_app: FastAPI | None = None,
) -> tuple[AgentOS, Deployment]:
    """Create an AgentOS instance for one logical deployment group.

    Args:
        company: Company OS and Ixora Assistant (:mod:`app.company`), and the
                 Company tools on every pack agent
                 (:func:`app.company_tools.add_company_tools`). Routines
                 fire only with ``scheduler``, and Tasks run only with
                 ``durable_queue``.
        durable_queue: agno's durable run queue on the main database, with
                 its default timeout and attempts: a background run becomes
                 a row of ``ai.agno_jobs`` that this process's worker runs.
                 Jobs carry the instance id (``IXORA_SYSTEM_ID``), so when
                 several instance ids share one database, each worker
                 claims only its own instance's jobs.
        base_app: Optional pre-built FastAPI app. When provided, AgentOS merges
                  its routes and middleware into this app instead of creating a new one.
                  Used to add ixora's routes and middleware (the caller middleware
                  and the guards) inside agno's.
    """
    register_env_secrets()
    try:
        deployment = load_deployment(deployment_config_path)
    except PackConfigError as exc:
        raise RuntimeError(
            f"Failed to load deployment config at '{deployment_config_path}': {exc}"
        ) from exc

    logger.info(
        "Creating AgentOS instance '%s' | deployment=%s | packs=%s | "
        "agents=%d teams=%d workflows=%d knowledge=%d",
        name,
        deployment.source_path or "all-packs",
        ",".join(deployment.selected_packs) or "none",
        len(deployment.agents),
        len(deployment.teams),
        len(deployment.workflows),
        len(deployment.knowledge),
    )

    # Runtime wiring for the code-defined agents: their persisted model
    # overrides, and the default model an admin stored.
    register_code_components(deployment.agents, deployment.teams, deployment.workflows)
    get_model_wiring().apply_overrides()
    # The built-in ``web`` toolkit: its backend must be in the context registry
    # before the lifespan sets the registry up, whichever packs are deployed.
    from agents.utils.web_context import web_context_provider

    web_context_provider()
    sync_default_model(fresh=True)

    config_path = (
        str(Path(app_config_path))
        if app_config_path
        else str(Path(__file__).parent / "config/app.yaml")
    )

    # MCP server: /mcp serves 9 tools: agno's 8 (``default_tools=True``), with
    # Ixora's run_agent and run_team in place of agno's, and get_run
    # (app.mcp_runs), and the agents and teams published as tools
    # (app.mcp_tools). Mount, auth and lifespan are agno's. The server name is
    # set here, not on AgentOS, whose name is its os_id; it differs per
    # instance so clients can tell servers apart.
    mcp_config: MCPConfig | bool = False
    if mcp_server:
        from app.mcp_runs import install as install_run_tools

        install_run_tools()
        mcp_config = MCPConfig(
            name="ixora" if name == "AgentOS" else f"ixora-{name}",
            instructions=MCP_INSTRUCTIONS,
            default_tools=True,
            # A client that supports MCP Tasks gets an agent's background run
            # as a task, and one that can ask its user is asked to approve a
            # paused call, with the whole of its arguments.
            enable_tasks=True,
            elicit_on_pause=True,
        )

    if tracing:
        store_spans_in_batches()
    kwargs: dict[str, object] = {
        "name": name,
        "version": settings.runtime.version,
        "tracing": tracing,
        "db": get_postgres_db(),
        "registry": create_registry(),
        "agents": deployment.agents,
        "teams": deployment.teams,
        "workflows": deployment.workflows,
        "knowledge": deployment.knowledge,
        "config": config_path,
        "mcp": mcp_config,
        "a2a_interface": a2a_interface,
        # Start the agno cron scheduler poller (only the single-instance
        # app.main entrypoint opts in). scheduler_base_url is an internal
        # loopback to this server's own API — see config/runtime.py.
        "scheduler": scheduler,
        "scheduler_base_url": scheduler_base_url,
        "queue": (
            QueueConfig(durable=True, deployment_id=settings.system.system_id or None)
            if durable_queue
            else None
        ),
        # Owns asetup/aclose for every ContextBackend registered on
        # context_registry (see _context_provider_lifespan).
        # Combined with AgentOS's other lifespans by agno's
        # _combine_app_lifespans helper.
        "lifespan": _context_provider_lifespan,
    }
    if base_app is not None:
        kwargs["base_app"] = base_app
    if company:
        from app.company import company_options
        from app.company_tools import add_company_tools

        kwargs.update(company_options())
        # The packs' top-level agents only: team members, team leaders and
        # the agents agno builds get none.
        add_company_tools(deployment.agents)
        off = [
            flag
            for flag, on in (
                ("IXORA_SCHEDULER", scheduler),
                ("IXORA_DURABLE_QUEUE", durable_queue),
            )
            if not on
        ]
        if off:
            # agno's logger, as the boot lines around it: app.factory has no
            # handler (see _IXORA_LOGGERS), so its warning would print bare.
            log_warning(
                f"Company is on with {' and '.join(off)} off: Routines fire "
                "only with IXORA_SCHEDULER, and Tasks run only with "
                "IXORA_DURABLE_QUEUE."
            )

    # Token mode: agno's AuthMiddleware verifies the access JWTs ixora issues
    # (and service-account tokens), enforces agno's route scopes against the
    # token's scopes or the caller's role, and isolates each user's data;
    # ixora's CallerMiddleware, inside it, does the rest
    # (auth.caller). OS_SECURITY_KEY never applies. ``user_isolation`` is what
    # makes agno's ownership gates (``get_scoped_user_id``) scope a caller's
    # data and refuse another's; without it they return early for everyone.
    # None mode has no sign-in and one local admin, so it sets neither.
    if settings.auth.mode == "token":
        kwargs["authorization"] = authorization()
        kwargs["user_isolation"] = True
    kwargs["settings"] = AgnoAPISettings(os_security_key=None)

    agent_os = AgentOS(**kwargs)  # type: ignore[arg-type]
    # A manifest agent's run check is a pre-hook: it must block the run.
    from runtime.audit import install as install_trace_fields
    from runtime.audit import trace_continues
    from runtime.override import check_hooks_blocking

    check_hooks_blocking(agent_os)
    # Each Toolbox call asks its toolkit for a session on the run's process.
    from toolbox.runtime import check_per_call_session

    check_per_call_session()
    # A team manifest pins its members through agno's link rows.
    from app.manifest.team import check_member_links

    check_member_links()
    # GET /traces/{id} shows the ixora.* fields of each tool call, and a
    # continued run has a root span as a run does.
    install_trace_fields()
    trace_continues()
    # Every file agno writes (stores, Company files) is masked like a session.
    from filesystems.masking import install as install_file_masking

    install_file_masking()
    if company:
        from app.company import wire_company

        wire_company(agent_os)
    if base_app is not None:
        from app.mcp_tools.router import AGENT_OS
        from runtime.router import AGENT_REGISTRY, CODE_AGENT_IDS

        # What this instance's GET /agents lists first, for /agents:runtime:
        # agno's listing, which leaves out Mini Agent (served for Company only).
        setattr(
            base_app.state,
            CODE_AGENT_IDS,
            [aid for a in _listed(agent_os.agents) if (aid := getattr(a, "id", None))],
        )
        # What /agents/{id}/inspect rebuilds a stored agent with.
        setattr(base_app.state, AGENT_REGISTRY, agent_os.registry)
        # Whose MCP server /mcp-tools reads the built-in tools of.
        setattr(base_app.state, AGENT_OS, agent_os)
    return agent_os, deployment
