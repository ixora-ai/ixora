"""Who changes a Company record (``app.company_access.company_actor``) and
whether they may (``require_owner``)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agno.os.authz.provider import AuthorizationContext
from agno.run.authorization import RunAuthorization, authorization_scope

import app.company_access as access
from app.company_access import Actor, NotOwner, company_actor, require_owner
from auth.context import current_principal
from auth.principals import Principal

DEVUSER = Principal(uuid4(), "devuser", "member", False)
ADMIN = Principal(uuid4(), "admin", "admin", True)
STORED = {"devuser": DEVUSER, "admin": ADMIN}


@pytest.fixture(autouse=True)
def stored_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each person's stored role, as runtime.resolve.submitter reads it."""
    monkeypatch.setattr(access, "submitter", lambda name: STORED.get(name))


@contextmanager
def _as(principal: Principal | None) -> Iterator[None]:
    token = current_principal.set(principal)
    try:
        yield
    finally:
        current_principal.reset(token)


@contextmanager
def _authority(authority: Any) -> Iterator[None]:
    with _as(None), authorization_scope(lambda: authority):
        yield


def _saved(name: str, **flags: Any) -> RunAuthorization:
    return RunAuthorization(
        None,  # type: ignore[arg-type]
        AuthorizationContext(principal_id=name),
        enforce_tools=False,
        **flags,
    )


def test_the_request_principal_is_the_actor() -> None:
    with _as(DEVUSER):
        assert company_actor() == Actor(frozenset({"devuser"}), False)
    with _as(ADMIN):
        assert company_actor() == Actor(frozenset({"admin"}), True)


def test_a_service_account_owns_what_it_and_its_owner_created() -> None:
    """agno stamps what a service account creates with ``sa:<name>``; the
    account acts for its owner."""
    with _as(replace(DEVUSER, via="sa:ci-nightly")):
        assert company_actor() == Actor(frozenset({"devuser", "sa:ci-nightly"}), False)


def test_a_person_owns_what_their_service_account_created(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whatever credential the person uses; a revoked account's records are
    left to admins."""
    import auth.principals

    accounts = {"ci-nightly": SimpleNamespace(owner_name="devuser")}
    monkeypatch.setattr(
        auth.principals,
        "get_principal_service",
        lambda: SimpleNamespace(service_account_owner=accounts.get),
    )
    with _as(DEVUSER):
        require_owner("Task", "sa:ci-nightly")
        with pytest.raises(NotOwner):
            require_owner("Task", "sa:other-account")
    with _as(replace(DEVUSER, name="opsuser")), pytest.raises(NotOwner):
        require_owner("Task", "sa:ci-nightly")
    del accounts["ci-nightly"]  # revoked
    with _as(DEVUSER), pytest.raises(NotOwner):
        require_owner("Task", "sa:ci-nightly")


def test_the_scheduler_loopback_has_no_admin_reach() -> None:
    """A Routine fired by the scheduler runs as its owner, never as an admin,
    except when the automation tick starts an accepted Task: that start is
    the accepter's, with their stored role."""
    from agno.company.execution import _automatic_task

    loopback = replace(ADMIN, is_admin=False, via="__scheduler__")
    with _as(loopback):
        assert company_actor() == Actor(frozenset({"admin"}), False)
        token = _automatic_task.set({"id": "t1", "status": "ready", "updated_at": 1})
        try:
            assert company_actor() == Actor(frozenset({"admin"}), True)
        finally:
            _automatic_task.reset(token)


def test_out_of_a_request_agnos_authority_names_the_actor() -> None:
    from agno.company.execution import _ExecutorAuthorization
    from agno.company.routines import _RoutineAuthorization

    with _authority(None):
        assert company_actor() is None  # platform work
    # A queued run, or the tick acting on a Routine's auto-accept grant: the
    # submitter or grantor, with their stored role.
    with _authority(_saved("admin")):
        assert company_actor() == Actor(frozenset({"admin"}), True)
    with _authority(_saved("devuser")):
        assert company_actor() == Actor(frozenset({"devuser"}), False)
    with _authority(_saved("gone")):  # no longer active: no admin
        assert company_actor() == Actor(frozenset({"gone"}), False)
    # A schedule's, a Routine's or a Task's run: its principal, never an admin.
    for unattended in (
        _saved("admin", scheduled=True),
        _RoutineAuthorization(_saved("admin"), routine_id="r1", product_id="p1"),
        _ExecutorAuthorization(_saved("admin"), task_id="t1"),
    ):
        with _authority(unattended):
            assert company_actor() == Actor(frozenset({"admin"}), False)


def test_under_auth_none_everyone_is_the_local_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("IXORA_AUTH", "none")
    with _authority(_saved("devuser", scheduled=True)):
        assert company_actor() == Actor(frozenset({"local"}), True)


def test_require_owner() -> None:
    with _as(DEVUSER):
        require_owner("Task", "devuser")
        for owner in ("opsuser", None):  # a record with no owner is an admin's
            with pytest.raises(NotOwner) as refused:
                require_owner("Task", owner)
            assert (
                str(refused.value)
                == "Only this Task's owner or an admin may change it."
            )
            assert isinstance(refused.value, PermissionError)
            assert (refused.value.status_code, refused.value.error_id) == (
                403,
                "not_owner",
            )
        with pytest.raises(NotOwner, match="Only an admin may write the company wiki"):
            require_owner(None, None)
    with _as(ADMIN):
        require_owner("Task", "opsuser")
        require_owner(None, None)
    with _authority(None):
        require_owner("Task", "opsuser")  # platform work


class _Db:
    """Company records by id, owned by ``opsuser``; ``s1`` is a Source of
    Product ``p1``."""

    def get_product(self, record_id: str, include_deleted: bool = False) -> Any:
        return {"id": record_id, "user_id": "opsuser"}

    def get_source(self, record_id: str, include_deleted: bool = False) -> Any:
        return {"id": record_id, "product_id": "p1", "user_id": "devuser"}


def test_a_routine_run_writes_its_own_products_wiki() -> None:
    """Mini Agent's status page: a Routine's run writes its Product's wiki
    whoever owns the Product, and no other Product's."""
    from agno.company.routines import _RoutineAuthorization

    from app.company_access import _check_manager_call

    routine = _RoutineAuthorization(_saved("devuser"), routine_id="r1", product_id="p1")
    with _authority(routine):
        _check_manager_call(_Db(), "write_wiki", "p1")
        with pytest.raises(NotOwner):
            _check_manager_call(_Db(), "write_wiki", "p2")
        with pytest.raises(NotOwner):
            _check_manager_call(_Db(), "update", "p1")


def test_a_source_is_its_products_owners() -> None:
    from app.company_access import _check_manager_call

    with _as(DEVUSER), pytest.raises(NotOwner, match="this Product's owner"):
        _check_manager_call(_Db(), "delete_source", "s1")
    with _as(replace(DEVUSER, name="opsuser")):
        _check_manager_call(_Db(), "delete_source", "s1")
