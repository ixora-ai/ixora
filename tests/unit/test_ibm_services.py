"""The IBM service authority map: well-formed data the static checks can act on."""

from __future__ import annotations

import re

import pytest

from app.manifest.ibm_services import IBM_SERVICES, ServiceAuthority, service_authority
from connections.signon import SPECIAL_AUTHORITIES

_FUNCTION_ID = re.compile(r"QIBM_[A-Z0-9_]+")
_OBJECT = re.compile(r"[A-Z$#@][A-Z0-9$#@_]{0,9}/[A-Z$#@][A-Z0-9$#@_]{0,9}")
_TYPE = re.compile(r"\*[A-Z]+")
_KEY = re.compile(r"(QSYS2|SYSTOOLS)\.[A-Z_]+\*?")

ENTRIES = sorted(IBM_SERVICES.items())


def _is_key(value: str) -> bool:
    return bool(
        value in SPECIAL_AUTHORITIES
        or _FUNCTION_ID.fullmatch(value)
        or _OBJECT.fullmatch(value)
        or _TYPE.fullmatch(value)
    )


@pytest.mark.parametrize(("name", "entry"), ENTRIES)
def test_each_entry_is_well_formed(name: str, entry: ServiceAuthority) -> None:
    assert _KEY.fullmatch(name)
    assert entry.doc.startswith("https://www.ibm.com/docs/en/i/")
    suggests = [
        *entry.special_authorities,
        *entry.function_usage,
        *(obj for obj, _, _ in entry.objects),
    ]
    # One suggestion at most, and a reason exactly when there is one.
    assert len(suggests) <= 1
    assert (entry.why is not None) == bool(suggests)
    assert set(entry.special_authorities) <= set(SPECIAL_AUTHORITIES)
    assert all(_FUNCTION_ID.fullmatch(f) for f in entry.function_usage)
    for obj, object_type, authority in entry.objects:
        assert _OBJECT.fullmatch(obj) and _TYPE.fullmatch(object_type)
        assert _TYPE.fullmatch(authority)
    assert all(_is_key(key) for key in (*entry.accepts, *entry.note_omitted_by))
    assert not entry.accepts or suggests
    assert entry.note is None or entry.note.endswith(".")


def test_the_map_names_forty_services() -> None:
    assert len(IBM_SERVICES) == 40
    assert "QSYS2.QCMDEXC" not in IBM_SERVICES  # CL is declared only


def test_lookup_is_exact_else_the_longest_prefix() -> None:
    audit = IBM_SERVICES["SYSTOOLS.AUDIT_JOURNAL_*"]
    assert service_authority("SYSTOOLS", "AUDIT_JOURNAL_PW") is audit
    assert (
        service_authority("QSYS2", "JOBLOG_INFO") is IBM_SERVICES["QSYS2.JOBLOG_INFO"]
    )
    assert service_authority("QSYS2", "DELIMIT_NAME") is None
    assert service_authority("SYSTOOLS", "AUDIT_JOURNAL") is None
