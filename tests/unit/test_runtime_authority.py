"""``check_requires``: one finding per requirement, with the line that grants it."""

from __future__ import annotations

from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

import runtime.authority as authority_mod
from mapepire import MapepireQueryError
from runtime.authority import Finding, allobj_note, check_requires

TARGET = SimpleNamespace(name="ohinspect@acmedev", user="OHINSPECT")


class _IBMi:
    """Answers the check statements the way the IBM i would for one profile."""

    def __init__(self, answers: dict[str, Any], routines: list[dict[str, Any]]) -> None:
        self.answers = answers
        self.routines = routines
        # (schema, name) in either form → its QSYS2.SYSTABLES row
        self.tables: dict[tuple[str, str], dict[str, str]] = {}
        self.statements: list[tuple[str, list[Any]]] = []

    async def query(
        self, target: Any, sql: str, params: Sequence[Any] = ()
    ) -> list[dict[str, Any]]:
        assert target is TARGET
        self.statements.append((sql, list(params)))
        if "SYSROUTINES" in sql:
            return self.routines
        if sql == authority_mod.SYSTEM_TABLE_NAMES:
            row = self.tables.get((params[0], params[1]))
            return [row] if row else []
        answer = self.answers[params[0]]
        if isinstance(answer, Exception):
            raise answer
        return [{"RC": answer}]


@pytest.fixture
def ibmi(monkeypatch: pytest.MonkeyPatch) -> _IBMi:
    fake = _IBMi(
        answers={
            "CHKOBJ OBJ(QSYS/ORDLIB) OBJTYPE(*LIB) AUT(*EXECUTE)": 1,
            "CHKOBJ OBJ(ORDLIB/ORDHDR) OBJTYPE(*FILE) AUT(*USE)": 1,
            "CHKOBJ OBJ(ORDLIB/ORDDTL) OBJTYPE(*FILE) AUT(*USE)": -1,
            "CHKOBJ OBJ(ORDLIB/RELEA00001) OBJTYPE(*PGM) AUT(*OBJOPR *EXECUTE)": -1,
            "CHKOBJ OBJ(ORDLIB/UTILS) OBJTYPE(*SRVPGM) AUT(*OBJOPR *EXECUTE)": 1,
            "*JOBCTL": 1,
            "*AUDIT": 0,
            "QIBM_DB_SQLADM": 0,
            "QIBM_NOPE": MapepireQueryError("SQL0443 FUNCTION_USAGE IS NOT VALID"),
        },
        routines=[{"EXTERNAL_NAME": "ORDLIB/RELEA00001"}],
    )
    service = SimpleNamespace(query=fake.query)
    monkeypatch.setattr(authority_mod, "get_connections_service", lambda: service)
    return fake


async def test_objects_are_checked_with_chkobj_as_the_profile(ibmi: _IBMi) -> None:
    findings = await check_requires(
        TARGET,
        "inspect",
        {
            "objects": [
                {"object": "ORDLIB", "type": "*LIB", "authority": "*EXECUTE"},
                {"object": "ordlib/ordhdr", "type": "*file", "authority": "*USE"},
                {"object": "ORDLIB/ORDDTL", "type": "*FILE"},  # *USE by default
            ]
        },
    )
    assert findings == [
        Finding("inspect", "object", "ORDLIB (*LIB)", "*EXECUTE", "ok", None),
        Finding("inspect", "object", "ORDLIB/ORDHDR (*FILE)", "*USE", "ok", None),
        Finding(
            "inspect",
            "object",
            "ORDLIB/ORDDTL (*FILE)",
            "*USE",
            "missing",
            "GRTOBJAUT OBJ(ORDLIB/ORDDTL) OBJTYPE(*FILE) USER(OHINSPECT) AUT(*USE)",
        ),
    ]
    # The CL command is a bind value, never SQL text.
    sql, params = ibmi.statements[0]
    assert "?" in sql and "ORDLIB" not in sql
    assert params == ["CHKOBJ OBJ(QSYS/ORDLIB) OBJTYPE(*LIB) AUT(*EXECUTE)"]


@pytest.mark.parametrize(
    "entry",
    [
        {"object": "ORDHDR", "type": "*FILE"},  # unqualified
        {"object": "ORDLIB/ORD HDR) AUT(*ALL", "type": "*FILE"},  # not a name
        {"object": "ORDLIB/ORDHDR", "type": "FILE"},
        {"object": "ORDLIB/ORDHDR", "type": "*FILE", "authority": "*USE) X("},
    ],
)
async def test_objects_that_are_not_system_names_are_unknown(
    ibmi: _IBMi, entry: dict[str, str]
) -> None:
    [finding] = await check_requires(TARGET, "inspect", {"objects": [entry]})
    assert (finding.status, finding.fix) == ("unknown", None)
    # At most a name lookup, its values bound: nothing reaches CL.
    assert all(sql == authority_mod.SYSTEM_TABLE_NAMES for sql, _ in ibmi.statements)


def _table(schema: str, name: str, system_schema: str, system_name: str) -> dict:
    return {
        "TABLE_SCHEMA": schema,
        "TABLE_NAME": name,
        "SYSTEM_TABLE_SCHEMA": system_schema,
        "SYSTEM_TABLE_NAME": system_name,
    }


async def test_a_file_named_by_its_sql_name_is_checked_under_its_system_name(
    ibmi: _IBMi,
) -> None:
    ibmi.tables[("QSYS2", "SYSDISKSTAT")] = _table(
        "QSYS2", "SYSDISKSTAT", "QSYS2", "SYSDISKS  "
    )
    ibmi.answers["CHKOBJ OBJ(QSYS2/SYSDISKS) OBJTYPE(*FILE) AUT(*USE)"] = -1
    [finding] = await check_requires(
        TARGET,
        "inspect",
        {"objects": [{"object": "QSYS2/SYSDISKSTAT", "type": "*FILE"}]},
    )
    assert finding == Finding(
        "inspect",
        "object",
        "QSYS2/SYSDISKSTAT (*FILE)",
        "*USE",
        "missing",
        "GRTOBJAUT OBJ(QSYS2/SYSDISKS) OBJTYPE(*FILE) USER(OHINSPECT) AUT(*USE)",
    )
    assert ibmi.statements[0] == (
        authority_mod.SYSTEM_TABLE_NAMES,
        ["QSYS2", "SYSDISKSTAT", "QSYS2", "SYSDISKSTAT"],
    )


async def test_a_system_name_the_catalog_returns_must_be_a_system_name(
    ibmi: _IBMi,
) -> None:
    ibmi.tables[("ORDLIB", "ORDER_HEADERS")] = _table(
        "ORDLIB", "ORDER_HEADERS", "ORDLIB", "X) AUT(*ALL"
    )
    [finding] = await check_requires(
        TARGET,
        "inspect",
        {"objects": [{"object": "ORDLIB/ORDER_HEADERS", "type": "*FILE"}]},
    )
    assert finding.status == "unknown"
    assert len(ibmi.statements) == 1  # the lookup; no CHKOBJ


async def test_special_authorities_and_function_usage(ibmi: _IBMi) -> None:
    findings = await check_requires(
        TARGET,
        "ops",
        {
            "special_authorities": ["*JOBCTL", "*audit", "ALLOBJ"],
            "function_usage": ["QIBM_DB_SQLADM", "QIBM_NOPE"],
        },
    )
    assert [(f.kind, f.target, f.status) for f in findings] == [
        ("special_authority", "*JOBCTL", "ok"),
        ("special_authority", "*AUDIT", "missing"),
        ("special_authority", "ALLOBJ", "unknown"),
        ("function_usage", "QIBM_DB_SQLADM", "missing"),
        ("function_usage", "QIBM_NOPE", "unknown"),  # the check itself failed
    ]
    assert findings[1].fix is not None
    assert findings[1].fix.startswith("CHGUSRPRF USRPRF(OHINSPECT) SPCAUT(*AUDIT)")
    assert findings[3].fix == (
        "CHGFCNUSG FCNID(QIBM_DB_SQLADM) USER(OHINSPECT) USAGE(*ALLOWED)"
    )
    assert findings[4].fix == (
        "CHGFCNUSG FCNID(QIBM_NOPE) USER(OHINSPECT) USAGE(*ALLOWED)"
    )


async def test_execute_on_a_procedure_checks_its_program(ibmi: _IBMi) -> None:
    [finding] = await check_requires(
        TARGET,
        "release",
        {
            "sql_privileges": [
                {"privilege": "execute", "on": "PROCEDURE ORDLIB.RELEASE_HOLD"}
            ]
        },
    )
    assert finding == Finding(
        "release",
        "sql_privilege",
        "PROCEDURE ORDLIB.RELEASE_HOLD",
        "EXECUTE",
        "missing",
        "GRANT EXECUTE ON PROCEDURE ORDLIB.RELEASE_HOLD TO OHINSPECT",
    )
    assert ibmi.statements[0][1] == ["ORDLIB", "RELEASE_HOLD", "PROCEDURE"]


async def test_a_function_entry_is_checked_on_its_service_program(ibmi: _IBMi) -> None:
    ibmi.routines = [{"EXTERNAL_NAME": "ORDLIB/UTILS(CREDIT_OK)"}]
    [finding] = await check_requires(
        TARGET,
        "inspect",
        {
            "sql_privileges": [
                {"privilege": "EXECUTE", "on": "function ordlib.credit_ok"}
            ]
        },
    )
    assert (finding.status, finding.fix) == ("ok", None)


@pytest.mark.parametrize(
    ("entry", "routines"),
    [
        ({"privilege": "SELECT", "on": "TABLE ORDLIB.ORDHDR"}, []),
        ({"privilege": "EXECUTE", "on": "PROCEDURE ORDLIB.GONE"}, []),
        (
            {"privilege": "EXECUTE", "on": "PROCEDURE ORDLIB.JAVA"},
            [{"EXTERNAL_NAME": "jar:x"}],
        ),
    ],
)
async def test_privileges_that_cannot_be_checked_are_unknown(
    ibmi: _IBMi, entry: dict[str, str], routines: list[dict[str, Any]]
) -> None:
    ibmi.routines = routines
    [finding] = await check_requires(TARGET, "release", {"sql_privileges": [entry]})
    assert finding.status == "unknown"


async def test_no_requirements_no_findings(ibmi: _IBMi) -> None:
    assert await check_requires(TARGET, "inspect", {}) == []


def test_findings_checked_as_allobj_carry_a_note() -> None:
    """CHKOBJ passes every object for *ALLOBJ, so its findings prove nothing."""
    developer = SimpleNamespace(
        user="ASHEDIVY",
        name="ashedivy@common1",
        special_authorities=["*ALLOBJ", "*JOBCTL"],
    )
    assert allobj_note("inspect", developer) == (  # type: ignore[arg-type]
        "profile 'inspect' was checked as ASHEDIVY (ashedivy@common1), which has "
        "*ALLOBJ: every object check passes, so these findings say nothing about "
        "least privilege. Check it under a profile without *ALLOBJ."
    )
    service = SimpleNamespace(
        user="MWJOBS", name="mwjobs@common1", special_authorities=["*JOBCTL"]
    )
    assert allobj_note("jobs", service) is None  # type: ignore[arg-type]


def test_a_person_has_two_check_places_shared_with_their_accounts() -> None:
    """F20 (B1): a person's diffs, applies and binds run their checks two at
    a time; a service account acting for them is them (one principal id)."""
    from uuid import uuid4

    from auth.principals import Principal

    adam_id = uuid4()
    adam = Principal(adam_id, "adam", "member", False)
    adams_account = Principal(adam_id, "adam", "member", False, via="sa:adam-bot")
    bea = Principal(uuid4(), "bea", "member", False)

    first = authority_mod.take_check_place(adam)
    second = authority_mod.take_check_place(adams_account)
    assert first is not None and second is not None
    assert authority_mod.take_check_place(adam) is None
    beas = authority_mod.take_check_place(bea)
    assert beas is not None
    first()
    first()  # a second release gives nothing back twice
    third = authority_mod.take_check_place(adam)
    assert third is not None
    assert authority_mod.take_check_place(adams_account) is None
    for release in (second, third, beas):
        release()
    assert not authority_mod._checking


def test_a_place_comes_back_once_the_response_has_been_read() -> None:
    """Served by ExploreResponseHold, a run's place goes on the request's list,
    which runs once the response has been read; otherwise it comes back now."""
    from uuid import uuid4

    from auth.principals import Principal
    from connections.explore import _RELEASES, give_back_after_response

    adam = Principal(uuid4(), "adam", "member", False)
    release = authority_mod.take_check_place(adam)
    assert release is not None
    releases: list[Any] = []
    give_back_after_response({_RELEASES: releases}, release)
    assert authority_mod._checking[adam.id] == 1
    for given in releases:
        given()
    assert not authority_mod._checking
    release = authority_mod.take_check_place(adam)
    assert release is not None
    give_back_after_response(None, release)  # an in-process caller
    assert not authority_mod._checking


async def test_one_run_checks_at_most_the_cap_of_requirements(
    ibmi: _IBMi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each requirement keeps a finding (about 340 bytes): one run checks at
    most MAX_CHECKED, in slot and list order, and says so."""
    monkeypatch.setattr(authority_mod, "MAX_CHECKED", 3)
    requires = {
        "inspect": {"special_authorities": ["*JOBCTL", "*AUDIT"]},
        "release": {
            "special_authorities": ["*JOBCTL"],
            "function_usage": ["QIBM_DB_SQLADM"],
        },
    }
    targets = {"inspect": TARGET, "release": TARGET}

    findings = await authority_mod.check_slots(targets, requires)

    assert [(f.slot, f.target) for f in findings] == [
        ("inspect", "*JOBCTL"),
        ("inspect", "*AUDIT"),
        ("release", "*JOBCTL"),
    ]
    assert authority_mod.too_many_requirements(targets, requires) == (
        "not checked: the profiles declare more than 3 requirements; the first 3 "
        "were checked"
    )
    del requires["release"]["function_usage"]
    assert authority_mod.too_many_requirements(targets, requires) is None
