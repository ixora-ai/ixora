"""Sign on to an IBM i as a connection's user and read who that is.

One Mapepire job, one statement: the system name, the user, the release, the
group profile, and which of the eight special authorities the user holds
effectively (its own or through a group). Verified on IBM i 7.4.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Literal, get_args

from mapepire import (
    DaemonServer,
    MapepireConnection,
    MapepireProtocolError,
    MapepireTimeoutError,
)
from mapepire.connection import RESULT_ALLOWANCE_BYTES

# Seconds a whole sign-on (socket, ``connect``, the statement) may take, well
# under the CLI's 60 s request timeout. Each step has its own deadline, but a
# daemon that answers each one just in time would otherwise hold the request's
# worker thread for their sum.
SIGN_ON_TIMEOUT = 30.0

# The special authorities sign-on reports, and the ones a manifest may require.
SpecialAuthority = Literal[
    "*ALLOBJ",
    "*SECADM",
    "*JOBCTL",
    "*SPLCTL",
    "*SAVSYS",
    "*SERVICE",
    "*AUDIT",
    "*IOSYSCFG",
]
SPECIAL_AUTHORITIES: tuple[str, ...] = get_args(SpecialAuthority)

# The system name is the one set by CHGNETA (SYSTEM_STATUS_INFO_BASIC.HOST_NAME,
# no authority needed), not CURRENT SERVER, which is the *LOCAL relational
# database name and can differ. USER_INFO_BASIC lists only the profiles the user
# may see; a user that cannot see its own profile gets NULL, not an error.
SIGN_ON_SQL = """
SELECT (SELECT S.HOST_NAME FROM QSYS2.SYSTEM_STATUS_INFO_BASIC S) AS SYSTEM_NAME,
       CURRENT USER AS USER_NAME,
       E.OS_VERSION CONCAT '.' CONCAT E.OS_RELEASE AS RELEASE,
       (SELECT U.GROUP_PROFILE_NAME
          FROM QSYS2.USER_INFO_BASIC U
         WHERE U.AUTHORIZATION_NAME = CURRENT USER) AS GROUP_PROFILE,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*ALLOBJ') AS ALLOBJ,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*SECADM') AS SECADM,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*JOBCTL') AS JOBCTL,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*SPLCTL') AS SPLCTL,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*SAVSYS') AS SAVSYS,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*SERVICE') AS SERVICE,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*AUDIT') AS AUDIT,
       QSYS2.SQL_CHECK_SPECIAL_AUTHORITY('*IOSYSCFG') AS IOSYSCFG
  FROM SYSIBMADM.ENV_SYS_INFO E
"""


@dataclass(frozen=True)
class SignOn:
    """What the IBM i reports about the signed-on user."""

    system_name: str
    user: str
    release: str | None
    special_authorities: list[str]
    group_profile: str | None


# The longest value each column of the sign-on row has on IBM i (7.4,
# QSYS2.SYSCOLUMNS2): HOST_NAME is VARCHAR(255), a profile name at most 10,
# and OS_VERSION and OS_RELEASE are VARCHAR(256) each. A connection stores
# these values, so a longer one comes from no real daemon and is refused.
SIGN_ON_LIMITS = {
    "SYSTEM_NAME": 255,
    "USER_NAME": 10,
    "GROUP_PROFILE": 10,
    "RELEASE": 256 + 1 + 256,
}


def parse_sign_on(row: dict[str, Any]) -> SignOn:
    """Read the one row :data:`SIGN_ON_SQL` returns.

    Raises ``ValueError`` for a field that is not a value, or is longer than
    :data:`SIGN_ON_LIMITS` allows.
    """
    for column, limit in SIGN_ON_LIMITS.items():
        value = row.get(column)
        if value is None:
            continue
        if not isinstance(value, str | int | float) or len(str(value).strip()) > limit:
            raise ValueError(f"{column} is not a value of at most {limit} characters")
    group = (row.get("GROUP_PROFILE") or "").strip()
    return SignOn(
        system_name=str(row["SYSTEM_NAME"]).strip(),
        user=str(row["USER_NAME"]).strip(),
        release=(row.get("RELEASE") or "").strip() or None,
        special_authorities=[
            name for name in SPECIAL_AUTHORITIES if row.get(name[1:]) == 1
        ],
        group_profile=None if group in ("", "*NONE") else group,
    )


async def sign_on(
    server: DaemonServer, jdbc_options: dict[str, str], address: str
) -> SignOn:
    """Open one job as ``server.user`` with ``jdbc_options`` and read who it is,
    at ``address``: where the certificate was read, so that a name looked up
    again cannot send the sign-on elsewhere.

    Raises the :mod:`mapepire` errors as they come: a certificate that does not
    match the pin, credentials the daemon rejects, a daemon that cannot be
    reached, a statement the release cannot run, a sign-on that takes
    longer than :data:`SIGN_ON_TIMEOUT` (:class:`~mapepire.MapepireTimeoutError`),
    or a reply that is not the statement's row
    (:class:`~mapepire.MapepireProtocolError`).
    """
    conn = MapepireConnection(
        server,
        jdbc_options=jdbc_options,
        addresses=[address],
        lookup_as=None,
    )
    try:
        async with asyncio.timeout(SIGN_ON_TIMEOUT):
            await conn.connect()
            # One short row: no share of the result budget.
            result = await conn.query_all(
                SIGN_ON_SQL, max_rows=1, max_result_bytes=RESULT_ALLOWANCE_BYTES
            )
    except TimeoutError:
        raise MapepireTimeoutError(
            f"sign-on to {server.host}:{server.port} took longer than "
            f"{SIGN_ON_TIMEOUT:g}s"
        ) from None
    finally:
        await conn.close()  # outside the deadline, so it is never cut short
    try:
        return parse_sign_on(result.data[0])
    except (IndexError, KeyError, AttributeError, TypeError, ValueError):
        # A real daemon always returns the one row, within IBM i's limits; a
        # member's may not.
        raise MapepireProtocolError(
            f"Mapepire at {server.host}:{server.port} broke the protocol (a "
            "sign-on reply without the sign-on row); the job is closed"
        ) from None
