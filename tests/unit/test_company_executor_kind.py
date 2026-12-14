"""A stored component resolves only under its own kind (app/_company_executor_kind.py)."""

from typing import Any

import agno.company.execution as execution
import agno.company.routines as routines

import app._company_executor_kind  # noqa: F401  # installs the patch


class _Db:
    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = rows

    def get_component(self, component_id: str) -> dict[str, Any] | None:
        return self.rows.get(component_id)


class _Registry:
    """No code-defined components; every lookup falls through to the database."""

    def __init__(self, db: _Db) -> None:
        self.component_db = db

    def get_agent(self, _id: str) -> None:
        return None

    def get_team(self, _id: str) -> None:
        return None

    def get_workflow(self, _id: str) -> None:
        return None


def test_both_modules_use_the_patched_lookup() -> None:
    assert routines._registered_component is execution._registered_component
    assert getattr(execution._registered_component, "_ixora_kind_checked", False)


def test_a_stored_agent_is_not_a_team_or_a_workflow() -> None:
    registry = _Registry(_Db({"order-investigator": {"component_type": "agent"}}))
    find = execution._registered_component
    assert find(registry, "team", "order-investigator") is None
    assert find(registry, "workflow", "order-investigator") is None
