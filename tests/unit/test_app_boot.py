"""The boot sequence (``app._boot.boot``) and that ``app.main`` runs it.

``tests/integration/test_boot_lock.py`` runs two boots at once against Postgres.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import app._boot as boot_module
from agents.config import SKILLS_DIR

APP_DIR = Path(boot_module.__file__).parent


def test_boot_runs_every_step_in_order_under_the_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Any] = []

    class Conn:
        def execute(self, statement: Any, params: dict[str, int]) -> None:
            calls.append((str(statement), params))

    class Engine:
        @contextmanager
        def begin(self):  # type: ignore[no-untyped-def]
            yield Conn()
            calls.append("commit")

    class Store:
        def seed_builtin(self, skills_dir: Path) -> int:
            calls.append(("seed", skills_dir))
            return 0

    monkeypatch.setattr(boot_module, "get_engine", Engine)
    monkeypatch.setattr(
        boot_module, "migrate_databases", lambda: calls.append("migrate")
    )
    monkeypatch.setattr(
        boot_module, "check_vault_on_boot", lambda: calls.append("vault")
    )
    monkeypatch.setattr(
        boot_module, "check_embedders", lambda: calls.append("embedders")
    )
    monkeypatch.setattr(
        boot_module, "warn_reserved_component_ids", lambda: calls.append("reserved")
    )
    monkeypatch.setattr(boot_module, "bootstrap_auth", lambda: calls.append("auth"))
    monkeypatch.setattr(
        boot_module, "warn_roles_without_built_ins", lambda: calls.append("roles")
    )
    monkeypatch.setattr(boot_module, "get_skills_store", Store)

    boot_module.boot()

    assert calls == [
        (
            "SELECT pg_advisory_xact_lock(:key)",
            {"key": boot_module.BOOT_LOCK_KEY},
        ),
        "migrate",
        "vault",
        "embedders",
        "reserved",
        "auth",
        "roles",
        ("seed", SKILLS_DIR),
        "commit",
    ]


@pytest.mark.parametrize(
    "env",
    [
        {"DB_PASS": "ai"},
        {"DATABASE_URL": "postgresql://ai:ai@db:5432/ai"},
    ],
)
def test_the_dev_database_password_is_refused_outside_dev(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(RuntimeError, match="old dev default"):
        boot_module.refuse_default_db_password()


@pytest.mark.parametrize(
    ("password", "runtime_env"), [("ai", "dev"), ("s3cret-pass", "prd"), ("", "prd")]
)
def test_other_passwords_and_dev_boot(
    monkeypatch: pytest.MonkeyPatch, password: str, runtime_env: str
) -> None:
    monkeypatch.setenv("DB_PASS", password)
    monkeypatch.setenv("RUNTIME_ENV", runtime_env)

    boot_module.refuse_default_db_password()


_OPENAI_WARNING = (
    "No openai model provider: knowledge search and learned knowledge need it "
    "for embeddings (IXORA_EMBEDDING_MODEL). Add it with: ixora models "
    "providers add openai"
)


def _stored(monkeypatch: pytest.MonkeyPatch, names: set[str]) -> None:
    import providers.service as service_mod

    rows = SimpleNamespace(snapshot=lambda: dict.fromkeys(names))
    monkeypatch.setattr(service_mod, "get_providers_service", lambda: rows)


def _knowledge(model: str) -> Any:
    from agents.base import get_embedder

    return SimpleNamespace(vector_db=SimpleNamespace(embedder=get_embedder(model)))


def test_the_openai_warning_is_logged_once_when_openai_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_provider_env: None,
) -> None:
    _stored(monkeypatch, {"anthropic"})
    kb = _knowledge("openai:text-embedding-3-small")

    boot_module.warn_without_embedder_provider([kb, kb])

    assert [r.getMessage() for r in caplog.records] == [_OPENAI_WARNING]


@pytest.mark.parametrize("where", ["environment", "stored"])
def test_no_openai_warning_when_a_provider_exists(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_provider_env: None,
    where: str,
) -> None:
    if where == "environment":
        monkeypatch.setenv("OPENAI_API_KEY", "sk-env")
        _stored(monkeypatch, set())
    else:
        _stored(monkeypatch, {"openai"})

    boot_module.warn_without_embedder_provider(
        [_knowledge("openai:text-embedding-3-small")]
    )

    assert _OPENAI_WARNING not in caplog.text


def test_an_ollama_embedder_needs_no_stored_provider(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    no_provider_env: None,
) -> None:
    _stored(monkeypatch, set())

    boot_module.warn_without_embedder_provider([_knowledge("ollama:nomic-embed-text")])

    assert caplog.records == []


class _Components:
    """agno's ``get_component``: an archived row only with ``include_deleted``."""

    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = rows

    def get_component(
        self, component_id: str, include_deleted: bool = False
    ) -> dict[str, Any] | None:
        row = self.rows.get(component_id)
        if row is None or (row.get("deleted_at") and not include_deleted):
            return None
        return row


def _reserved_warning(kind: str, state: str) -> str:
    return (
        f"Stored {kind} 'superagent' ({state}) uses an id agno reserves for its "
        "built-in managers: agno no longer loads, runs or lists it, and refuses "
        "to enable its managers while the row exists, archived or not. "
        "Re-create it under another id and move its sessions, then remove the "
        "row for good (DELETE /components/superagent only archives it): "
        'python -c "from db import get_postgres_db; '
        "get_postgres_db().delete_component('superagent', hard_delete=True)\" "
        "in the API container."
    )


@pytest.mark.parametrize(
    ("row", "state"),
    [
        ({"component_type": "team", "deleted_at": None}, "live"),
        ({"component_type": "team", "deleted_at": 1_700_000_000}, "archived"),
    ],
    ids=["live", "archived"],
)
def test_a_stored_component_under_a_reserved_id_is_named(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    row: dict[str, Any],
    state: str,
) -> None:
    """agno's own collision check reads archived rows too."""
    db = _Components({"superagent": row})
    monkeypatch.setattr(boot_module, "get_postgres_db", lambda: db)

    boot_module.warn_reserved_component_ids()

    assert [r.getMessage() for r in caplog.records] == [
        _reserved_warning("team", state)
    ]


def test_no_reserved_id_warning_without_such_a_component(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db = _Components({"orders": {"component_type": "agent", "deleted_at": None}})
    monkeypatch.setattr(boot_module, "get_postgres_db", lambda: db)

    boot_module.warn_reserved_component_ids()

    assert caplog.records == []


def test_a_role_that_lost_agnos_built_in_components_is_named(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A type-wide scope no longer reaches a built-in component (agno 3.3):
    the boot names each role that held one and lacks the component's own."""
    roles = {
        "admin": ["agent_os:admin"],
        "ops": ["agents:run", "teams:read", "teams:run", "teams:superagent:run"],
        "reader": ["sessions:read"],
        "scheduler": ["agents:run", "agents:miniagent:run"],
        "whole": [
            "agents:run",
            "agents:miniagent:run",
            "agents:platform-builder:run",
        ],
    }
    monkeypatch.setattr(boot_module, "role_meta", lambda: dict.fromkeys(roles, {}))
    monkeypatch.setattr(boot_module, "role_scopes", lambda name: roles[name])

    boot_module.warn_roles_without_built_ins()

    assert [r.getMessage() for r in caplog.records] == [
        "Role ops reads or runs every agent or team but not agno's built-in "
        "ones (Ixora Assistant, Platform Builder, Mini Agent): since agno 3.3 "
        "each needs its own scope. To give them back: ixora roles edit ops "
        "--add agents:miniagent:run --add agents:platform-builder:run "
        "--add teams:superagent:read"
    ]


def _module_calls(source: Path) -> list[str]:
    """Names of the functions called by the module's top-level statements, in
    order (``for`` bodies included)."""
    names: list[str] = []
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef | ast.If):
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                names.append(child.func.id)
    return names


@pytest.mark.parametrize("entry_point", ["main.py"])
def test_each_entry_point_boots_before_its_first_agent_os(entry_point: str) -> None:
    calls = _module_calls(APP_DIR / entry_point)

    assert calls.count("boot") == 1
    assert calls.index("boot") < calls.index("create_agent_os")


def _method_calls(source: Path) -> list[tuple[str, str | None]]:
    """``(method, first argument's name)`` of each ``x.method(...)`` call in the
    module's top-level statements, in order (``for`` bodies included)."""
    calls: list[tuple[str, str | None]] = []
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef | ast.If):
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
                first = child.args[0] if child.args else None
                calls.append(
                    (child.func.attr, first.id if isinstance(first, ast.Name) else None)
                )
    return calls


@pytest.mark.parametrize("entry_point", ["main.py"])
def test_each_entry_point_records_unreached_decisions_outside_agnos_auth(
    entry_point: str,
) -> None:
    """The recorder is added after ``get_app()``, so it sits outside the
    middleware agno adds there (its auth included): it sees the 401 and 403
    agno answers itself for service accounts and the scheduler."""
    calls = _method_calls(APP_DIR / entry_point)

    assert calls.count(("add_middleware", "UnreachedRecorder")) == 1
    assert calls.index(("get_app", None)) < calls.index(
        ("add_middleware", "UnreachedRecorder")
    )


def _call_names(source: Path) -> list[str]:
    """Names of the functions and methods (``f(...)`` and ``x.f(...)`` alike)
    called by the module's top-level statements, in source order (``for``
    bodies included)."""
    calls: list[tuple[int, int, str]] = []
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef | ast.If):
            continue
        for child in ast.walk(node):
            if not isinstance(child, ast.Call):
                continue
            if isinstance(child.func, ast.Name):
                calls.append((child.lineno, child.col_offset, child.func.id))
            elif isinstance(child.func, ast.Attribute):
                calls.append((child.lineno, child.col_offset, child.func.attr))
    return [name for *_, name in sorted(calls)]


@pytest.mark.parametrize("entry_point", ["main.py"])
def test_each_entry_point_ungates_the_disabled_paths_after_get_app(
    entry_point: str,
) -> None:
    """``ungate_filesystem_paths`` edits the scope map that ``get_app()`` puts on
    app state for its ``AuthMiddleware``, so a member gets ``filesystem_disabled`` on /filesystem instead of
    agno's plain 403. The tests/http fixtures call it themselves, so only this
    test fails when an entry point drops the call."""
    calls = _call_names(APP_DIR / entry_point)

    assert calls.count("ungate_filesystem_paths") == 1
    assert calls.index("get_app") < calls.index("ungate_filesystem_paths")


def test_the_boot_checks_the_scheduler_account_after_agnos_startup() -> None:
    """``app.main`` replaces the app's lifespan with ``_lifespan``, which awaits
    ``check_scheduler_account`` inside agno's lifespan, after agno created the
    scheduler's account and before the app serves."""
    tree = ast.parse((APP_DIR / "main.py").read_text())
    assigned = [
        (ast.unparse(target), ast.unparse(node.value))
        for node in tree.body
        if isinstance(node, ast.Assign)
        for target in node.targets
    ]
    assert ("_agno_lifespan", "app.router.lifespan_context") in assigned
    assert ("app.router.lifespan_context", "_lifespan") in assigned
    assert assigned.index(("app", "agent_os.get_app()")) < assigned.index(
        ("_agno_lifespan", "app.router.lifespan_context")
    )

    [lifespan] = [
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "_lifespan"
    ]
    [inside] = lifespan.body
    assert isinstance(inside, ast.AsyncWith)
    assert ast.unparse(inside.items[0].context_expr) == "_agno_lifespan(started)"
    assert [ast.unparse(statement) for statement in inside.body] == [
        "await check_scheduler_account(agent_os)",
        "_settle_memory()",
        "yield state",
    ]
