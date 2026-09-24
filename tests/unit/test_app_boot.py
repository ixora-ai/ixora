"""The boot sequence (``app._boot.boot``) and that both entry points run it.

``tests/integration/test_boot_lock.py`` runs two boots at once against Postgres.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
from pathlib import Path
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
    monkeypatch.setattr(boot_module, "bootstrap_auth", lambda: calls.append("auth"))
    monkeypatch.setattr(boot_module, "get_skills_store", Store)

    boot_module.boot()

    assert calls == [
        (
            "SELECT pg_advisory_xact_lock(:key)",
            {"key": boot_module.BOOT_LOCK_KEY},
        ),
        "migrate",
        "vault",
        "auth",
        ("seed", SKILLS_DIR),
        "commit",
    ]


def _module_calls(source: Path) -> list[str]:
    """Names of the functions called by the module's top-level statements, in
    order (``for`` bodies included: ``app.multi_main`` builds its instances in
    one)."""
    names: list[str] = []
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef | ast.If):
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
                names.append(child.func.id)
    return names


@pytest.mark.parametrize("entry_point", ["main.py", "multi_main.py"])
def test_each_entry_point_boots_before_its_first_agent_os(entry_point: str) -> None:
    calls = _module_calls(APP_DIR / entry_point)

    assert calls.count("boot") == 1
    assert calls.index("boot") < calls.index("create_agent_os")
