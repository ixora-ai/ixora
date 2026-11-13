"""Role names and slugs, scope validation, the meet of two roles, and the
shipped templates (``auth.roles``)."""

from __future__ import annotations

import pytest

from app.errors import ApiError
from auth.roles import (
    ADMIN_ONLY_SCOPES,
    MEMBER_V1,
    MEMBER_V2,
    MEMBER_V3,
    ROLE_NAME,
    TEMPLATES,
    Template,
    meet,
    missing,
    role_name,
    role_slug,
    validate_scopes,
)
from auth.scopes import ADMIN_SCOPE

MEMBER = list(MEMBER_V1)


def test_slugs_and_names() -> None:
    assert role_slug("member") == "role:member"
    assert role_name("role:member") == "member"
    assert role_name("role:ops-team") == "ops-team"
    assert role_name("member") is None  # not ixora's
    assert role_name(None) is None


@pytest.mark.parametrize("name", ["ops", "a", "ops_team", "ops-2", "x" * 32])
def test_valid_role_names(name: str) -> None:
    assert ROLE_NAME.fullmatch(name)


@pytest.mark.parametrize("name", ["", "Ops", "2ops", "-ops", "ops:x", "o ps", "x" * 33])
def test_invalid_role_names(name: str) -> None:
    assert not ROLE_NAME.fullmatch(name)


# --------------------------------------------------------------------------
# validate_scopes
# --------------------------------------------------------------------------


def _refusal(scopes: list[str]) -> tuple[int, str, str]:
    with pytest.raises(ApiError) as exc:
        validate_scopes(scopes)
    return exc.value.status_code, exc.value.error_id, str(exc.value.detail)


def test_catalog_cells_and_per_resource_scopes_are_valid() -> None:
    assert validate_scopes(
        [
            "connections:read",
            "agents:read",
            "agents:order-status:run",
            "teams:triage:read",
            "workflows:nightly:run",
            "connections:read",  # deduplicated
        ]
    ) == [
        "agents:order-status:run",
        "agents:read",
        "connections:read",
        "teams:triage:read",
        "workflows:nightly:run",
    ]


def test_a_wildcard_id_is_the_two_part_scope() -> None:
    assert validate_scopes(["agents:*:run", "agents:run"]) == ["agents:run"]


def test_the_member_template_is_a_valid_role() -> None:
    assert validate_scopes(MEMBER) == sorted(MEMBER)


@pytest.mark.parametrize(
    "scope",
    [
        "nonsense",
        "agents:fly",  # not an action of agents
        "registry:write",  # no route requires it
        "connections:prod:read",  # one connection is not a resource agno knows
        "agents::run",
        "agents:a b:run",
        "agents:order-status:fly",
        "*:read",
        "agents:x:y:run",
    ],
)
def test_unknown_scopes_are_refused(scope: str) -> None:
    status, error_id, detail = _refusal(["agents:read", scope])

    assert (status, error_id) == (400, "invalid_scope")
    assert detail == (
        f"Unknown scope(s): {scope}. List the scopes with `ixora roles scopes`."
    )


@pytest.mark.parametrize("scope", ADMIN_ONLY_SCOPES)
def test_admin_only_scopes_are_reserved(scope: str) -> None:
    status, error_id, detail = _refusal(["agents:read", scope])

    assert (status, error_id) == (400, "scope_reserved")
    assert detail.startswith(f"{scope} belong to the admin role only:")


def test_a_role_needs_a_scope() -> None:
    assert _refusal([]) == (400, "invalid_scope", "A role needs at least one scope.")


def test_admin_only_scopes_are_admin_equivalent() -> None:
    assert set(ADMIN_ONLY_SCOPES) == {
        ADMIN_SCOPE,
        "users:write",
        "users:delete",
        "config:write",
        "vault:write",
        "vault:delete",
    }
    assert not set(ADMIN_ONLY_SCOPES) & set(MEMBER)


# --------------------------------------------------------------------------
# meet and missing
# --------------------------------------------------------------------------


def test_admin_meets_member_as_member() -> None:
    assert meet([ADMIN_SCOPE], MEMBER) == sorted(MEMBER)
    assert meet(MEMBER, [ADMIN_SCOPE]) == sorted(MEMBER)
    assert meet([ADMIN_SCOPE], [ADMIN_SCOPE]) == [ADMIN_SCOPE]


def test_a_wildcard_meets_a_narrow_scope_as_the_narrow_one() -> None:
    assert meet(["agents:run"], ["agents:order-status:run"]) == [
        "agents:order-status:run"
    ]
    assert meet(["agents:*:run"], ["agents:order-status:run"]) == [
        "agents:order-status:run"
    ]
    assert meet(["agents:order-status:run"], ["agents:other:run"]) == []
    assert meet(["agents:run", "vault:read"], ["agents:read", "agents:run"]) == [
        "agents:run"
    ]


def test_missing() -> None:
    assert missing(MEMBER, ["agents:order-status:run", "connections:read"]) == []
    assert missing(MEMBER, ["vault:read", "agents:run"]) == ["vault:read"]
    assert missing([ADMIN_SCOPE], ["vault:write"]) == []
    assert missing([], ["agents:read"]) == ["agents:read"]


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------


def test_the_shipped_templates() -> None:
    admin, member = TEMPLATES["admin"], TEMPLATES["member"]

    assert (admin.version, admin.scopes, admin.locked, admin.default) == (
        1,
        [ADMIN_SCOPE],
        True,
        False,
    )
    assert (member.version, member.locked, member.default) == (3, False, True)
    assert member.scopes == sorted({*MEMBER, *MEMBER_V2, *MEMBER_V3})
    assert len(member.scopes) == 65


def test_members_write_the_company_records_that_have_an_owner() -> None:
    """Template version 3: a member reads every Company resource and writes
    and archives Products, Projects, Tasks, Routines and Sources, whose owner
    app.company_access checks, and writes the wiki of the Products they own.
    The company details and the decision log have no owner: they stay
    read-only."""
    company = ("company", "products", "sources", "routines", "projects", "tasks")
    company += ("wiki", "decisions")
    member = TEMPLATES["member"].scopes
    owned = ("products", "projects", "tasks", "routines", "sources")

    assert all(f"{resource}:read" in member for resource in company)
    assert all(
        f"{resource}:{action}" in member
        for resource in owned
        for action in ("write", "delete")
    )
    assert "wiki:write" in member and "wiki:delete" not in member
    assert not any(
        scope.partition(":")[0] in ("company", "decisions")
        and not scope.endswith(":read")
        for scope in member
    )
    assert set(MEMBER_V3).isdisjoint({*MEMBER_V1, *MEMBER_V2})


def test_a_template_version_counts_its_additions() -> None:
    template = Template("ops", "", (("agents:read",), ("agents:run", "agents:read")))

    assert template.version == 2
    assert template.scopes == ["agents:read", "agents:run"]
