"""Role names and slugs, scope validation, the meet of two roles, and the
shipped templates (``auth.roles``)."""

from __future__ import annotations

import itertools
import random
import time
from collections.abc import Sequence

import pytest
from agno.os.scopes import LEGACY_RESOURCE_ALIASES, built_in_ids

from app.errors import ApiError
from auth.roles import (
    ADMIN_ONLY_SCOPES,
    MEMBER_V1,
    MEMBER_V2,
    MEMBER_V3,
    MEMBER_V4,
    MEMBER_V5,
    ROLE_NAME,
    TEMPLATES,
    Template,
    meet,
    missing,
    role_name,
    role_slug,
    validate_scopes,
)
from auth.scopes import ADMIN_SCOPE, holds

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


def test_a_built_in_component_is_met_only_by_its_own_scope() -> None:
    """What the service-account resync stores (``meet``) since agno 3.3: an
    account keeps a built-in component only when its role and its owner's
    both name it; ``agents:run`` on one side does not reach it."""
    member = TEMPLATES["member"].scopes
    assert set(MEMBER_V4) <= set(meet(member, member))
    assert meet(["agents:run", "teams:run"], member) == ["agents:run", "teams:run"]
    assert meet(["agents:miniagent:run"], ["agents:run"]) == []
    # A scope stored under agno 3.2's name is one permission with the new one.
    assert missing(member, ["products:read"]) == []


def test_missing() -> None:
    assert missing(MEMBER, ["agents:order-status:run", "connections:read"]) == []
    assert missing(MEMBER, ["vault:read", "agents:run"]) == ["vault:read"]
    assert missing([ADMIN_SCOPE], ["vault:write"]) == []
    assert missing([], ["agents:read"]) == ["agents:read"]


def _agnos_check(held: list[str], wanted: list[str]) -> list[str]:
    """``missing`` without its verbatim shortcut: agno's check for each scope."""
    return [s for s in wanted if not holds(held, s)]


# Every scope of one to four parts over these segments: the resource families,
# agno's legacy alias, the wildcard, an empty part, agno's placeholder id, and
# the parts of the admin scope.
_SEGMENTS = (
    "",
    "*",
    "x",
    "read",
    "run",
    "agents",
    "agent",
    "teams",
    "team",
    "workflows",
    "workflow",
    "sessions",
    "<resource-id>",
    *ADMIN_SCOPE.split(":"),
    *LEGACY_RESOURCE_ALIASES,
    *LEGACY_RESOURCE_ALIASES.values(),
)
_GENERATED = [
    ":".join(parts)
    for count in (1, 2, 3, 4)
    for parts in itertools.product(dict.fromkeys(_SEGMENTS), repeat=count)
]


def test_missing_agrees_with_agnos_check_for_every_generated_scope() -> None:
    """A scope held verbatim skips agno's check only where agno grants it to
    itself: malformed scopes (one part, four, an empty part) still go
    through agno, and one or four parts stay missing."""
    differ = [s for s in _GENERATED if missing([s], [s]) != _agnos_check([s], [s])]
    assert differ == []
    assert missing(["a:b:c:d"], ["a:b:c:d"]) == ["a:b:c:d"]


def test_missing_agrees_with_agnos_check_on_mixed_scope_sets() -> None:
    rng = random.Random(330)
    pool = [*_GENERATED, *TEMPLATES["member"].scopes, "agents:order-status:run"]
    for _ in range(2000):
        held = rng.sample(pool, rng.randint(0, 70))
        if rng.random() < 0.02:
            held.append(ADMIN_SCOPE)
        wanted = [
            *rng.sample(held, min(len(held), rng.randint(0, 10))),
            *rng.sample(pool, rng.randint(0, 10)),
        ]
        rng.shuffle(wanted)
        assert missing(held, wanted) == _agnos_check(held, wanted), (held, wanted)


def test_a_role_checked_against_itself_asks_agno_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service-account check on every request: the role's scopes against
    the account's, usually the same list. agno's check alone costs about 2 ms
    here (65 scopes parsed again for each of 65)."""
    import auth.roles

    member = list(TEMPLATES["member"].scopes)
    asked: list[str] = []

    def counting_holds(held: Sequence[str], scope: str) -> bool:
        asked.append(scope)
        return holds(held, scope)

    monkeypatch.setattr(auth.roles, "holds", counting_holds)
    assert missing(member, member) == []
    assert asked == []
    assert missing(member, [*member, "vault:read"]) == ["vault:read"]
    assert asked == ["vault:read"]

    monkeypatch.undo()
    start = time.perf_counter()
    for _ in range(200):
        missing(member, member)
    # agno's check took about 0.4 s for these 200 calls.
    assert time.perf_counter() - start < 0.05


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
    assert (member.version, member.locked, member.default) == (5, False, True)
    assert member.scopes == sorted(
        {*MEMBER, *MEMBER_V2, *MEMBER_V3, *MEMBER_V4, *MEMBER_V5}
    )
    assert len(member.scopes) == 73


def test_members_reach_agnos_built_in_components_by_name() -> None:
    """Template version 4: since agno 3.3 ``agents:run`` stops at a built-in
    component, so the member role names each one. The ids come from agno;
    this pins the scopes they give, so an agno change to its built-ins fails
    here instead of changing a shipped template version."""
    assert sorted(MEMBER_V4) == [
        "agents:miniagent:read",
        "agents:miniagent:run",
        "agents:platform-builder:read",
        "agents:platform-builder:run",
        "teams:superagent:read",
        "teams:superagent:run",
    ]
    for kind in ("agents", "teams"):
        assert {s.split(":")[1] for s in MEMBER_V4 if s.startswith(kind)} == (
            built_in_ids(kind)
        )
    assert validate_scopes(MEMBER_V4) == sorted(MEMBER_V4)
    earlier = sorted({*MEMBER, *MEMBER_V2, *MEMBER_V3})
    assert missing(earlier, list(MEMBER_V4)) == list(MEMBER_V4)
    assert missing(TEMPLATES["member"].scopes, list(MEMBER_V4)) == []


def test_a_built_in_component_is_added_only_while_its_type_is_held() -> None:
    """The upgrade to template version 4 keeps what a member role reached on
    agno 3.2, and no more: a role an admin took ``teams:run`` (or
    ``agents:read``) from does not get that action on a built-in component."""
    member = TEMPLATES["member"]
    earlier = sorted({*MEMBER, *MEMBER_V2, *MEMBER_V3})
    assert member.additions(3, earlier) == sorted({*MEMBER_V4, *MEMBER_V5})
    assert member.additions(1, list(MEMBER)) == sorted(
        {*MEMBER_V2, *MEMBER_V3, *MEMBER_V4, *MEMBER_V5}
    )
    assert member.additions(5, earlier) == []

    no_team_runs = [s for s in earlier if s != "teams:run"]
    assert member.additions(3, no_team_runs) == sorted(
        {*MEMBER_V5, *(s for s in MEMBER_V4 if s != "teams:superagent:run")}
    )
    no_agents = [s for s in earlier if not s.startswith("agents:")]
    assert member.additions(3, no_agents) == sorted(
        {*MEMBER_V5, "teams:superagent:read", "teams:superagent:run"}
    )
    # A scope that names no component is added whatever the role holds.
    assert member.additions(2, ["agents:read"]) == sorted(
        {
            *MEMBER_V3,
            *MEMBER_V5,
            "agents:miniagent:read",
            "agents:platform-builder:read",
        }
    )


def test_members_write_the_company_records_that_have_an_owner() -> None:
    """Template version 3: a member reads every Company resource and writes
    and archives Goals, Projects, Tasks, Routines and Sources, whose owner
    app.company_access checks, and writes the wiki of the Goals they own.
    The company details and the decision log have no owner: they stay
    read-only."""
    company = ("company", "goals", "sources", "routines", "projects", "tasks")
    company += ("wiki", "decisions")
    member = TEMPLATES["member"].scopes
    owned = ("goals", "projects", "tasks", "routines", "sources")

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


def test_members_read_the_registry_and_nothing_admin_level() -> None:
    """Template version 5: Studio's builder lists the registry, and a member
    refreshes metrics. The agents, teams and workflows writes and deletes,
    and every admin-level scope, stay out of the member role."""
    member = TEMPLATES["member"].scopes

    assert sorted(MEMBER_V5) == ["metrics:write", "registry:read"]
    assert validate_scopes(MEMBER_V5) == sorted(MEMBER_V5)
    assert missing(member, list(MEMBER_V5)) == []
    admin_level = [
        "agents:write",
        "teams:write",
        "teams:delete",
        "workflows:write",
        "workflows:delete",
        "approvals:delete",
        "company:write",
        "decisions:write",
        "users:read",
        "vault:read",
        *ADMIN_ONLY_SCOPES,
    ]
    assert missing(member, admin_level) == admin_level


def test_a_template_version_counts_its_additions() -> None:
    template = Template("ops", "", (("agents:read",), ("agents:run", "agents:read")))

    assert template.version == 2
    assert template.scopes == ["agents:read", "agents:run"]
