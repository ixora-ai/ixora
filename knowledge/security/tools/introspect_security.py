"""Introspect Security Tool — provides pre-built SQL recipes for security config inspection.

Returns a dictionary of SQL queries the security agent can execute via
validate_and_run_sql to gather baseline security configuration data.
"""

from __future__ import annotations

import json

from agno.tools.function import Function


def create_introspect_security_tool() -> Function:
    """Create a tool that returns security inspection SQL recipes."""

    def introspect_security(category: str = "all") -> str:
        """Get pre-built SQL recipes for IBM i security configuration inspection.

        Use this tool for baseline configuration snapshots (system values,
        password policy, audit settings, authority summaries). For targeted
        vulnerability detection (file permissions, impersonation, trigger
        attacks), use the security_all toolset tools instead. Call early in
        an assessment to establish the security baseline, then switch to
        targeted tools for deep dives into specific findings.

        Args:
            category: One of 'security_level', 'password', 'audit', 'authority',
                'wrapped_procedures', or 'all'.

        Returns:
            JSON object with SQL queries and descriptions.
        """
        recipes: dict[str, dict[str, str]] = {
            "security_level": {
                "description": "Current system security level and related values",
                "sql": (
                    "SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE "
                    "FROM QSYS2.SYSTEM_VALUE_INFO "
                    "WHERE SYSTEM_VALUE_NAME IN ('QSECURITY', 'QCRTAUT', 'QPWDLVL', "
                    "'QLMTDEVSSN', 'QLMTSECOFR', 'QINACTITV', 'QMAXSIGN') "
                    "ORDER BY SYSTEM_VALUE_NAME"
                ),
            },
            "password": {
                "description": "Password policy system values",
                "sql": (
                    "SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE "
                    "FROM QSYS2.SYSTEM_VALUE_INFO "
                    "WHERE SYSTEM_VALUE_NAME LIKE 'QPWD%' "
                    "ORDER BY SYSTEM_VALUE_NAME"
                ),
            },
            "audit": {
                "description": "Audit configuration system values",
                "sql": (
                    "SELECT SYSTEM_VALUE_NAME, CURRENT_NUMERIC_VALUE, CURRENT_CHARACTER_VALUE "
                    "FROM QSYS2.SYSTEM_VALUE_INFO "
                    "WHERE SYSTEM_VALUE_NAME IN ('QAUDCTL', 'QAUDLVL', 'QAUDLVL2', "
                    "'QAUDENDACN', 'QAUDFRCLVL', 'QCRTOBJAUD') "
                    "ORDER BY SYSTEM_VALUE_NAME"
                ),
            },
            "authority": {
                "description": "Users with special authorities summary",
                "sql": (
                    "SELECT SPECIAL_AUTHORITY, COUNT(*) AS USER_COUNT "
                    "FROM QSYS2.USER_INFO, "
                    "TABLE(SYSTOOLS.SPLIT(SPECIAL_AUTHORITIES, ' ')) "
                    "AS T(ORDINAL_POSITION, SPECIAL_AUTHORITY) "
                    "WHERE STATUS = '*ENABLED' AND SPECIAL_AUTHORITY <> '' "
                    "GROUP BY SPECIAL_AUTHORITY "
                    "ORDER BY USER_COUNT DESC"
                ),
            },
            "wrapped_procedures": {
                "description": "SQL PL procedures with obfuscated (wrapped) source code",
                "sql": (
                    "SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE, "
                    "  ROUTINE_CREATED, ROUTINE_DEFINER "
                    "FROM QSYS2.SYSROUTINES "
                    "WHERE ROUTINE_BODY = 'SQL' "
                    "  AND (ROUTINE_DEFINITION LIKE '%WRAPPED%' "
                    "    OR ROUTINE_DEFINITION LIKE 'QSQ%') "
                    "  AND ROUTINE_SCHEMA NOT LIKE 'Q%' "
                    "  AND ROUTINE_SCHEMA NOT LIKE 'SYS%' "
                    "FETCH FIRST 100 ROWS ONLY"
                ),
            },
        }

        category = category.strip().lower()
        if category == "all":
            result = recipes
        elif category in recipes:
            result = {category: recipes[category]}
        else:
            return json.dumps(
                {
                    "error": f"Unknown category '{category}'. Choose from: {', '.join(sorted(recipes.keys()))}, all"
                }
            )

        return json.dumps(result, indent=2)

    return Function.from_callable(introspect_security)
