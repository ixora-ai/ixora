"""IBM i team coordinators (Agno-backed).

Submodules are imported lazily so that ``importlib.util.find_spec``
on ``teams.*`` does not eagerly construct knowledge bases / Postgres
connections via ``teams.multi_system_security``. Consumers should
import the concrete team object directly:

    from teams.ibmi_team import ibmi_team
    from teams.multi_system_security import multi_system_security_team
"""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # Static-analysis-only re-exports.
    from teams.ibmi_team import ibmi_team as ibmi_team
    from teams.multi_system_security import (
        multi_system_security_team as multi_system_security_team,
    )

__all__ = ["ibmi_team", "multi_system_security_team"]


def __getattr__(name: str) -> Any:
    if name == "ibmi_team":
        from teams.ibmi_team import ibmi_team

        return ibmi_team
    if name == "multi_system_security_team":
        from teams.multi_system_security import multi_system_security_team

        return multi_system_security_team
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
